from __future__ import annotations

import random
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import litellm
from litellm.exceptions import BadRequestError, RateLimitError, ServiceUnavailableError
from pydantic import BaseModel, ValidationError

from src.config import AppConfig, RoleConfig
from src.trace import TraceLedger, TraceRecord

# Pydantic model_validate_json() is the sole schema validator so fields with
# default / default_factory (e.g. ContentBrief.allowed_moment_ids) are not
# falsely required by LiteLLM's post-call JSONSchemaValidationError hook.
litellm.enable_json_schema_validation = False
litellm.drop_params = True  # provider portability: drop unsupported kwargs (e.g. reasoning_effort on Groq)
litellm.suppress_debug_info = True  # silence "Give Feedback / Get Help" banners

_RETRYABLE = (RateLimitError, ServiceUnavailableError)
_MAX_ATTEMPTS_PER_MODEL = 3


def _is_json_validate_failed(exc: BaseException) -> bool:
    """Groq returns 400 json_validate_failed when reasoning burns max_tokens."""
    return isinstance(exc, BadRequestError) and "json_validate_failed" in str(exc).lower()


def _is_retryable(exc: BaseException) -> bool:
    return isinstance(exc, _RETRYABLE) or _is_json_validate_failed(exc)


def _exc_status(exc: BaseException) -> str:
    for attr in ("status_code", "code", "llm_provider"):
        value = getattr(exc, attr, None)
        if value is not None and value != "":
            return str(value)
    if _is_json_validate_failed(exc):
        return "json_validate_failed"
    return "-"


def _warn_retryable(model: str, exc: BaseException, attempt: int) -> None:
    print(
        f"warning: retryable LLM error model={model} "
        f"exc={type(exc).__name__} status={_exc_status(exc)} "
        f"attempt={attempt + 1}/{_MAX_ATTEMPTS_PER_MODEL}",
        file=sys.stderr,
    )


def _backoff_delay(attempt: int, *, rate_limit: bool = False) -> float:
    # Rate limits: 2s, 4s, 8s; other retryables: 1s, 2s, 4s (+ small jitter).
    base = 2 ** (attempt + 1) if rate_limit else 2**attempt
    return base + random.uniform(0, 0.25)


@dataclass(frozen=True)
class ModelResponse:
    content: str
    model: str
    role: str
    input_tokens: int
    output_tokens: int
    cached_tokens: int
    thinking_tokens: int
    usd_cost: float
    latency_ms: int
    parsed: BaseModel | None = None


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _usage_field(usage: Any, name: str, default: int = 0) -> int:
    if usage is None:
        return default
    value = getattr(usage, name, None)
    if value is None and isinstance(usage, dict):
        value = usage.get(name)
    return int(value) if value is not None else default


def _nested_usage(usage: Any, parent: str, child: str) -> int:
    if usage is None:
        return 0
    details = getattr(usage, parent, None)
    if details is None and isinstance(usage, dict):
        details = usage.get(parent)
    if details is None:
        return 0
    value = getattr(details, child, None)
    if value is None and isinstance(details, dict):
        value = details.get(child)
    return int(value) if value is not None else 0


def _extract_content(response: Any) -> str:
    content = response.choices[0].message.content
    return content if isinstance(content, str) else ""


def _reasoning_effort_for_model(model: str, effort: str) -> str:
    """Normalize effort for providers that reject Gemini's 'minimal'."""
    provider = model.split("/", 1)[0]
    if effort == "minimal" and provider != "gemini":
        return "low"
    return effort


class ModelClient:
    def __init__(
        self,
        config: AppConfig,
        *,
        run_id: str,
        ledger: TraceLedger,
        sleep: Callable[[float], None] = time.sleep,
        completion_fn: Callable[..., Any] | None = None,
        cost_fn: Callable[..., float] | None = None,
    ) -> None:
        self._config = config
        self._run_id = run_id
        self._ledger = ledger
        self._sleep = sleep
        self._completion_fn = completion_fn or litellm.completion
        self._cost_fn = cost_fn or litellm.completion_cost

    def complete(
        self,
        role: str,
        messages: list[dict[str, Any]],
        *,
        response_format: type[BaseModel] | None = None,
        tools: list[dict[str, Any]] | None = None,
        step: str = "complete",
    ) -> ModelResponse:
        if tools is not None and response_format is not None:
            raise ValueError("cannot pass tools and response_format in the same completion call")
        if role not in self._config.roles:
            raise ValueError(f"unknown role: {role}")

        role_cfg = self._config.roles[role]
        working_messages = [dict(m) for m in messages]
        parse_retries = 0

        while True:
            raw, model_used, latency_ms = self._call_with_retries(
                role=role,
                role_cfg=role_cfg,
                messages=working_messages,
                response_format=response_format,
                tools=tools,
                step=step,
            )
            content = _extract_content(raw)
            usage = getattr(raw, "usage", None)
            input_tokens = _usage_field(usage, "prompt_tokens")
            output_tokens = _usage_field(usage, "completion_tokens")
            cached_tokens = _nested_usage(usage, "prompt_tokens_details", "cached_tokens")
            thinking_tokens = _nested_usage(usage, "completion_tokens_details", "reasoning_tokens")
            usd_cost = self._safe_cost(
                raw,
                model=model_used,
                prompt_tokens=input_tokens,
                completion_tokens=output_tokens,
            )

            parsed: BaseModel | None = None
            if response_format is not None:
                try:
                    parsed = response_format.model_validate_json(content)
                except (ValidationError, ValueError) as exc:
                    if parse_retries >= 1:
                        self._log_trace(
                            step=step,
                            role=role,
                            model=model_used,
                            reasoning_effort=role_cfg.reasoning_effort,
                            input_tokens=input_tokens,
                            cached_tokens=cached_tokens,
                            thinking_tokens=thinking_tokens,
                            output_tokens=output_tokens,
                            usd_cost=usd_cost,
                            latency_ms=latency_ms,
                            ok=False,
                            error=str(exc),
                        )
                        raise
                    parse_retries += 1
                    working_messages = [
                        *working_messages,
                        {"role": "assistant", "content": content},
                        {
                            "role": "user",
                            "content": (
                                "Your previous response failed Pydantic validation. "
                                f"Fix the JSON to match the schema. Error: {exc}"
                            ),
                        },
                    ]
                    continue

            self._log_trace(
                step=step,
                role=role,
                model=model_used,
                reasoning_effort=role_cfg.reasoning_effort,
                input_tokens=input_tokens,
                cached_tokens=cached_tokens,
                thinking_tokens=thinking_tokens,
                output_tokens=output_tokens,
                usd_cost=usd_cost,
                latency_ms=latency_ms,
                ok=True,
                error=None,
            )
            return ModelResponse(
                content=content,
                model=model_used,
                role=role,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cached_tokens=cached_tokens,
                thinking_tokens=thinking_tokens,
                usd_cost=usd_cost,
                latency_ms=latency_ms,
                parsed=parsed,
            )

    def _call_with_retries(
        self,
        *,
        role: str,
        role_cfg: RoleConfig,
        messages: list[dict[str, Any]],
        response_format: type[BaseModel] | None,
        tools: list[dict[str, Any]] | None,
        step: str,
    ) -> tuple[Any, str, int]:
        models = [role_cfg.model, role_cfg.fallback_model]
        last_error: Exception | None = None

        for model_index, model in enumerate(models):
            for attempt in range(_MAX_ATTEMPTS_PER_MODEL):
                started = time.perf_counter()
                try:
                    response = self._invoke(
                        model=model,
                        role_cfg=role_cfg,
                        messages=messages,
                        response_format=response_format,
                        tools=tools,
                    )
                    latency_ms = int((time.perf_counter() - started) * 1000)
                    return response, model, latency_ms
                except Exception as exc:
                    latency_ms = int((time.perf_counter() - started) * 1000)
                    if not _is_retryable(exc):
                        self._log_trace(
                            step=step,
                            role=role,
                            model=model,
                            reasoning_effort=role_cfg.reasoning_effort,
                            input_tokens=0,
                            cached_tokens=0,
                            thinking_tokens=0,
                            output_tokens=0,
                            usd_cost=0.0,
                            latency_ms=latency_ms,
                            ok=False,
                            error=str(exc),
                        )
                        raise

                    last_error = exc
                    is_last_attempt = (
                        model_index == len(models) - 1
                        and attempt == _MAX_ATTEMPTS_PER_MODEL - 1
                    )
                    _warn_retryable(model, exc, attempt)
                    if is_last_attempt:
                        self._log_trace(
                            step=step,
                            role=role,
                            model=model,
                            reasoning_effort=role_cfg.reasoning_effort,
                            input_tokens=0,
                            cached_tokens=0,
                            thinking_tokens=0,
                            output_tokens=0,
                            usd_cost=0.0,
                            latency_ms=latency_ms,
                            ok=False,
                            error=str(exc),
                        )
                        raise
                    rate_limit = isinstance(exc, RateLimitError)
                    if attempt < _MAX_ATTEMPTS_PER_MODEL - 1 or rate_limit:
                        self._sleep(_backoff_delay(attempt, rate_limit=rate_limit))
                    # else: exhausted this model; fall through to next model

        assert last_error is not None
        raise last_error

    def _invoke(
        self,
        *,
        model: str,
        role_cfg: RoleConfig,
        messages: list[dict[str, Any]],
        response_format: type[BaseModel] | None,
        tools: list[dict[str, Any]] | None,
    ) -> Any:
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": role_cfg.temperature,
            "max_tokens": role_cfg.max_tokens,
            "reasoning_effort": _reasoning_effort_for_model(model, role_cfg.reasoning_effort),
            "timeout": self._config.budgets.max_call_seconds,
        }
        if tools is not None:
            kwargs["tools"] = tools
        if response_format is not None:
            kwargs["response_format"] = response_format
        return self._completion_fn(**kwargs)

    def _safe_cost(
        self,
        response: Any,
        *,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
    ) -> float:
        try:
            cost = float(self._cost_fn(completion_response=response))
        except Exception:
            cost = 0.0
        if cost > 0.0:
            return cost
        rates = self._config.pricing_overrides.get(model)
        if rates is None:
            return 0.0
        return (
            prompt_tokens * rates.input_per_1m + completion_tokens * rates.output_per_1m
        ) / 1_000_000

    def _log_trace(
        self,
        *,
        step: str,
        role: str,
        model: str,
        reasoning_effort: str,
        input_tokens: int,
        cached_tokens: int,
        thinking_tokens: int,
        output_tokens: int,
        usd_cost: float,
        latency_ms: int,
        ok: bool,
        error: str | None,
    ) -> None:
        self._ledger.append(
            TraceRecord(
                timestamp=_utc_now_iso(),
                run_id=self._run_id,
                step=step,
                role=role,
                model=model,
                reasoning_effort=reasoning_effort,
                input_tokens=input_tokens,
                cached_tokens=cached_tokens,
                thinking_tokens=thinking_tokens,
                output_tokens=output_tokens,
                usd_cost=usd_cost,
                latency_ms=latency_ms,
                ok=ok,
                error=error,
            )
        )
