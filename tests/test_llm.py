from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from litellm.exceptions import BadRequestError, RateLimitError, ServiceUnavailableError
from pydantic import BaseModel

import litellm

from src.config import AppConfig, Budgets, RoleConfig
from src.llm import ModelClient
from src.schemas import ContentBrief
from src.trace import TraceLedger


REPO_ROOT = Path(__file__).resolve().parents[1]

TRACE_KEYS = {
    "timestamp",
    "run_id",
    "step",
    "role",
    "model",
    "reasoning_effort",
    "input_tokens",
    "cached_tokens",
    "thinking_tokens",
    "output_tokens",
    "usd_cost",
    "latency_ms",
    "ok",
    "error",
}


class SmokeSchema(BaseModel):
    reply: str


def _budgets() -> Budgets:
    return Budgets(
        max_rounds=3,
        max_usd_per_run=0.25,
        max_call_seconds=45,
        max_run_seconds=180,
        max_input_tokens_per_run=60000,
        max_output_tokens_per_run=12000,
    )


def _role(model: str = "gemini/test-primary", fallback: str = "groq/test-fallback") -> RoleConfig:
    return RoleConfig(
        model=model,
        fallback_model=fallback,
        reasoning_effort="minimal",
        temperature=0.1,
        max_tokens=100,
    )


def _config(tmp_path: Path, role: RoleConfig | None = None) -> AppConfig:
    role_cfg = role or _role()
    return AppConfig(
        budgets=_budgets(),
        roles={"curator": role_cfg},
        profile="sample",
        profile_dir=tmp_path,
        config_path=tmp_path / "config.yaml",
    )


def _fake_response(
    content: str,
    *,
    prompt_tokens: int = 10,
    completion_tokens: int = 5,
    cached_tokens: int = 2,
    reasoning_tokens: int = 1,
) -> SimpleNamespace:
    usage = SimpleNamespace(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        prompt_tokens_details=SimpleNamespace(cached_tokens=cached_tokens),
        completion_tokens_details=SimpleNamespace(reasoning_tokens=reasoning_tokens),
    )
    message = SimpleNamespace(content=content)
    choice = SimpleNamespace(message=message)
    return SimpleNamespace(choices=[choice], usage=usage)


def _make_client(
    tmp_path: Path,
    *,
    completion_fn: Any,
    cost_fn: Any | None = None,
    sleep: Any | None = None,
    config: AppConfig | None = None,
) -> ModelClient:
    ledger_path = tmp_path / "runs" / "test_run" / "trace.jsonl"
    ledger = TraceLedger(ledger_path)
    sleeps: list[float] = []

    def _sleep(seconds: float) -> None:
        sleeps.append(seconds)

    client = ModelClient(
        config or _config(tmp_path),
        run_id="test_run",
        ledger=ledger,
        sleep=sleep or _sleep,
        completion_fn=completion_fn,
        cost_fn=cost_fn or (lambda **kwargs: 0.0123),
    )
    client._test_sleeps = sleeps  # type: ignore[attr-defined]
    client._test_ledger_path = ledger_path  # type: ignore[attr-defined]
    return client


def test_rejects_tools_and_response_format_together(tmp_path: Path) -> None:
    calls: list[dict[str, Any]] = []

    def completion_fn(**kwargs: Any) -> Any:
        calls.append(kwargs)
        return _fake_response("hi")

    client = _make_client(tmp_path, completion_fn=completion_fn)
    with pytest.raises(ValueError, match="tools"):
        client.complete(
            "curator",
            [{"role": "user", "content": "hi"}],
            tools=[{"type": "function"}],
            response_format=SmokeSchema,
        )
    assert calls == []


def test_unknown_role_raises(tmp_path: Path) -> None:
    client = _make_client(tmp_path, completion_fn=lambda **kwargs: _fake_response("x"))
    with pytest.raises(ValueError, match="role"):
        client.complete("nope", [{"role": "user", "content": "hi"}])


def test_complete_happy_path_writes_trace_jsonl(tmp_path: Path) -> None:
    def completion_fn(**kwargs: Any) -> Any:
        assert kwargs["model"] == "gemini/test-primary"
        assert kwargs["reasoning_effort"] == "minimal"
        assert kwargs["timeout"] == 45
        return _fake_response("pong", prompt_tokens=11, completion_tokens=3, cached_tokens=4, reasoning_tokens=2)

    client = _make_client(tmp_path, completion_fn=completion_fn)
    result = client.complete(
        "curator",
        [{"role": "user", "content": "Reply with exactly: pong"}],
        step="smoke",
    )

    assert result.content == "pong"
    assert result.model == "gemini/test-primary"
    assert result.role == "curator"
    assert result.input_tokens == 11
    assert result.output_tokens == 3
    assert result.cached_tokens == 4
    assert result.thinking_tokens == 2
    assert result.usd_cost == pytest.approx(0.0123)

    path: Path = client._test_ledger_path  # type: ignore[attr-defined]
    lines = path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert TRACE_KEYS.issubset(record.keys())
    assert record["ok"] is True
    assert record["run_id"] == "test_run"
    assert record["step"] == "smoke"
    assert record["role"] == "curator"
    assert record["model"] == "gemini/test-primary"
    assert record["error"] is None


def test_retries_on_429_then_succeeds(tmp_path: Path) -> None:
    calls: list[str] = []

    def completion_fn(**kwargs: Any) -> Any:
        calls.append(kwargs["model"])
        if len(calls) == 1:
            raise RateLimitError("slow down", llm_provider="gemini", model=kwargs["model"])
        return _fake_response("ok")

    client = _make_client(tmp_path, completion_fn=completion_fn)
    result = client.complete("curator", [{"role": "user", "content": "hi"}])
    assert result.content == "ok"
    assert len(calls) >= 2
    sleeps: list[float] = client._test_sleeps  # type: ignore[attr-defined]
    assert len(sleeps) >= 1
    assert sleeps[0] >= 1.0


def test_falls_back_to_fallback_model(tmp_path: Path) -> None:
    primary = "gemini/test-primary"
    fallback = "groq/test-fallback"
    calls: list[str] = []

    def completion_fn(**kwargs: Any) -> Any:
        model = kwargs["model"]
        calls.append(model)
        if model == primary:
            raise ServiceUnavailableError("down", llm_provider="gemini", model=model)
        return _fake_response("recovered")

    cfg = _config(tmp_path, role=_role(model=primary, fallback=fallback))
    client = _make_client(tmp_path, completion_fn=completion_fn, config=cfg)
    result = client.complete("curator", [{"role": "user", "content": "hi"}])
    assert result.content == "recovered"
    assert calls[:3] == [primary, primary, primary]
    assert fallback in calls
    assert calls[3] == fallback


def test_json_validate_failed_retries_then_falls_back(tmp_path: Path) -> None:
    """Groq json_validate_failed (empty generation) must not crash the run."""
    primary = "groq/openai/gpt-oss-120b"
    fallback = "groq/openai/gpt-oss-20b"
    calls: list[str] = []

    def completion_fn(**kwargs: Any) -> Any:
        model = kwargs["model"]
        calls.append(model)
        if model == primary:
            raise BadRequestError(
                message=(
                    'Error code: 400 - {"error":{"message":"Failed to validate JSON. '
                    'Please adjust your prompt. See \'failed_generation\' for more details.",'
                    '"type":"invalid_request_error","code":"json_validate_failed",'
                    '"failed_generation":""}}'
                ),
                model=model,
                llm_provider="groq",
            )
        return _fake_response('{"reply": "recovered"}')

    cfg = _config(tmp_path, role=_role(model=primary, fallback=fallback))
    client = _make_client(tmp_path, completion_fn=completion_fn, config=cfg)
    result = client.complete(
        "curator",
        [{"role": "user", "content": "judge"}],
        response_format=SmokeSchema,
        step="gate_tier2",
    )

    assert result.parsed is not None
    assert isinstance(result.parsed, SmokeSchema)
    assert result.parsed.reply == "recovered"
    assert result.model == fallback
    assert primary in calls
    assert fallback in calls
    assert calls.count(primary) >= 1
    assert calls[-1] == fallback


def test_structured_output_retries_once_on_validation_error(tmp_path: Path) -> None:
    calls: list[str] = []

    def completion_fn(**kwargs: Any) -> Any:
        calls.append(kwargs["messages"][-1]["content"])
        if len(calls) == 1:
            return _fake_response('{"reply": 123}')  # invalid: reply must be str
        return _fake_response('{"reply": "pong"}')

    client = _make_client(tmp_path, completion_fn=completion_fn)
    result = client.complete(
        "curator",
        [{"role": "user", "content": "give json"}],
        response_format=SmokeSchema,
    )
    assert len(calls) == 2
    assert result.parsed is not None
    assert isinstance(result.parsed, SmokeSchema)
    assert result.parsed.reply == "pong"


def test_content_brief_omitted_defaults_parse_via_model_client(tmp_path: Path) -> None:
    """Pydantic owns validation; LiteLLM must not require fields that have defaults."""
    assert litellm.enable_json_schema_validation is False

    # Omits allowed_moment_ids (brief) and injection_flagged (source)
    payload = {
        "topic": "zone 2 walks",
        "format_type": "walking_reel",
        "angle": "keep it simple",
        "target_word_min": 80,
        "target_word_max": 140,
        "sources": [
            {
                "id": "S1",
                "url": "https://example.com",
                "title": "Easy walks",
                "verified_facts": ["walks help"],
                "raw_excerpt": "easy aerobic walks",
            }
        ],
    }

    def completion_fn(**kwargs: Any) -> Any:
        assert kwargs.get("response_format") is ContentBrief
        return _fake_response(json.dumps(payload))

    client = _make_client(tmp_path, completion_fn=completion_fn)
    result = client.complete(
        "curator",
        [{"role": "user", "content": "curate"}],
        response_format=ContentBrief,
        step="curate",
    )

    assert isinstance(result.parsed, ContentBrief)
    assert result.parsed.allowed_moment_ids == []
    assert len(result.parsed.sources) == 1
    assert result.parsed.sources[0].injection_flagged is False


def test_maps_minimal_reasoning_effort_to_low_for_non_gemini(tmp_path: Path) -> None:
    captured: list[str] = []

    def completion_fn(**kwargs: Any) -> Any:
        captured.append(kwargs["reasoning_effort"])
        return _fake_response("ok")

    cfg = _config(
        tmp_path,
        role=_role(model="groq/openai/gpt-oss-20b", fallback="gemini/gemini-3.1-flash-lite"),
    )
    client = _make_client(tmp_path, completion_fn=completion_fn, config=cfg)
    client.complete("curator", [{"role": "user", "content": "hi"}])
    assert captured == ["low"]


def test_litellm_not_imported_outside_llm() -> None:
    src_dir = REPO_ROOT / "src"
    offenders: list[str] = []
    for path in sorted(src_dir.glob("*.py")):
        if path.name == "llm.py":
            continue
        text = path.read_text(encoding="utf-8")
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            if "import litellm" in stripped or stripped.startswith("from litellm"):
                offenders.append(f"{path.name}: {stripped}")
    assert offenders == []
