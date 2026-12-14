from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from litellm.exceptions import (
    BadRequestError,
    PaymentRequiredError,
    RateLimitError,
    ServiceUnavailableError,
)
from pydantic import BaseModel

import litellm

from src.config import AppConfig, Budgets, ModelPricing, RoleConfig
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
    "cost_source",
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


def _config(
    tmp_path: Path,
    role: RoleConfig | None = None,
    *,
    pricing_overrides: dict[str, ModelPricing] | None = None,
) -> AppConfig:
    role_cfg = role or _role()
    return AppConfig(
        budgets=_budgets(),
        roles={"curator": role_cfg},
        profile="sample",
        profile_dir=tmp_path,
        config_path=tmp_path / "config.yaml",
        pricing_overrides=pricing_overrides or {},
    )


def _config_with_pricing(
    tmp_path: Path,
    *,
    model: str,
    overrides: dict[str, dict[str, float]],
) -> AppConfig:
    pricing = {name: ModelPricing.model_validate(rates) for name, rates in overrides.items()}
    return _config(tmp_path, role=_role(model=model), pricing_overrides=pricing)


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
    cost_per_token_fn: Any | None = None,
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
        # Default: no cost_per_token data, so tests never depend on litellm's price map.
        cost_per_token_fn=cost_per_token_fn or (lambda **kwargs: (0.0, 0.0)),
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


def test_suppress_debug_info_enabled() -> None:
    assert litellm.suppress_debug_info is True


def test_retries_on_429_then_succeeds(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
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
    assert sleeps[0] >= 2.0  # rate-limit backoff starts at ~2s
    err = capsys.readouterr().err
    assert "RateLimitError" in err
    assert "gemini/test-primary" in err
    assert "attempt=1" in err


def test_json_validate_failed_warns_before_fallback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    primary = "groq/openai/gpt-oss-120b"
    fallback = "groq/openai/gpt-oss-20b"

    def completion_fn(**kwargs: Any) -> Any:
        model = kwargs["model"]
        if model == primary:
            raise BadRequestError(
                message='{"error":{"code":"json_validate_failed","failed_generation":""}}',
                model=model,
                llm_provider="groq",
            )
        return _fake_response('{"reply": "ok"}')

    cfg = _config(tmp_path, role=_role(model=primary, fallback=fallback))
    client = _make_client(tmp_path, completion_fn=completion_fn, config=cfg)
    result = client.complete(
        "curator",
        [{"role": "user", "content": "judge"}],
        response_format=SmokeSchema,
    )
    assert result.parsed is not None
    err = capsys.readouterr().err
    assert "BadRequestError" in err or "json_validate" in err.lower()
    assert primary in err
    assert "attempt=" in err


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


def test_payment_required_falls_back_without_retrying_primary(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    primary = "gemini/gemini-3.1-flash-lite"
    fallback = "groq/openai/gpt-oss-20b"
    calls: list[str] = []

    def completion_fn(**kwargs: Any) -> Any:
        model = kwargs["model"]
        calls.append(model)
        if model == primary:
            raise PaymentRequiredError(
                "prepayment credits are depleted",
                llm_provider="gemini",
                model=model,
            )
        return _fake_response("recovered")

    cfg = _config(tmp_path, role=_role(model=primary, fallback=fallback))
    client = _make_client(tmp_path, completion_fn=completion_fn, config=cfg)
    result = client.complete("curator", [{"role": "user", "content": "hi"}])

    assert result.content == "recovered"
    assert result.model == fallback
    assert calls == [primary, fallback]  # a 402 must not burn retries
    assert client._test_sleeps == []  # type: ignore[attr-defined]
    err = capsys.readouterr().err
    assert "payment required" in err
    assert fallback in err
    ledger = client._test_ledger_path  # type: ignore[attr-defined]
    records = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()]
    assert [(record["model"], record["ok"]) for record in records] == [
        (primary, False),
        (fallback, True),
    ]


def test_payment_required_on_fallback_still_raises(tmp_path: Path) -> None:
    calls: list[str] = []

    def completion_fn(**kwargs: Any) -> Any:
        calls.append(kwargs["model"])
        raise PaymentRequiredError(
            "credits depleted", llm_provider="test", model=kwargs["model"]
        )

    client = _make_client(tmp_path, completion_fn=completion_fn)
    with pytest.raises(PaymentRequiredError):
        client.complete("curator", [{"role": "user", "content": "hi"}])
    assert calls == ["gemini/test-primary", "groq/test-fallback"]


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


def test_litellm_stripped_json_schema_error_retries_then_recovers(tmp_path: Path) -> None:
    """Live 2026-12-14: LiteLLM dropped Groq's code, leaving only the message."""
    calls: list[str] = []

    def completion_fn(**kwargs: Any) -> Any:
        calls.append(kwargs["model"])
        if len(calls) == 1:
            raise BadRequestError(
                message=(
                    "GroqException - Generated JSON does not match the expected "
                    "schema. Please adjust your prompt. See 'failed_generation' "
                    "for more details. Error: jsonschema: '' does not validate "
                    "with /required: missing properties: 'summary'"
                ),
                model=kwargs["model"],
                llm_provider="groq",
            )
        return _fake_response('{"reply": "recovered"}')

    client = _make_client(tmp_path, completion_fn=completion_fn)
    result = client.complete(
        "curator",
        [{"role": "user", "content": "judge"}],
        response_format=SmokeSchema,
    )
    assert result.parsed is not None
    assert calls == ["gemini/test-primary", "gemini/test-primary"]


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


def _last_record(client: ModelClient) -> dict[str, Any]:
    path: Path = client._test_ledger_path  # type: ignore[attr-defined]
    return json.loads(path.read_text(encoding="utf-8").strip().splitlines()[-1])


def test_safe_cost_uses_pricing_overrides_when_litellm_returns_zero(tmp_path: Path) -> None:
    """Groq models often return completion_cost=0.0; override must compute USD."""
    overrides = {
        "groq/openai/gpt-oss-120b": {"input_per_1m": 0.15, "output_per_1m": 0.60},
    }
    cfg = _config_with_pricing(
        tmp_path, model="groq/openai/gpt-oss-120b", overrides=overrides
    )

    def completion_fn(**kwargs: Any) -> Any:
        return _fake_response("ok", prompt_tokens=1_000_000, completion_tokens=500_000)

    client = _make_client(
        tmp_path,
        completion_fn=completion_fn,
        cost_fn=lambda **kwargs: 0.0,
        config=cfg,
    )
    result = client.complete("curator", [{"role": "user", "content": "hi"}])
    # (1e6 * 0.15 + 5e5 * 0.60) / 1e6 = 0.15 + 0.30 = 0.45
    assert result.usd_cost == pytest.approx(0.45)
    record = _last_record(client)
    assert record["usd_cost"] == pytest.approx(0.45)
    assert record["cost_source"] == "override"


def test_safe_cost_uses_pricing_overrides_when_litellm_raises(tmp_path: Path) -> None:
    overrides = {
        "groq/openai/gpt-oss-20b": {"input_per_1m": 0.075, "output_per_1m": 0.30},
    }
    cfg = _config_with_pricing(
        tmp_path, model="groq/openai/gpt-oss-20b", overrides=overrides
    )

    def completion_fn(**kwargs: Any) -> Any:
        return _fake_response("ok", prompt_tokens=2_000_000, completion_tokens=1_000_000)

    def cost_fn(**kwargs: Any) -> float:
        raise Exception("No price for model")

    client = _make_client(tmp_path, completion_fn=completion_fn, cost_fn=cost_fn, config=cfg)
    result = client.complete("curator", [{"role": "user", "content": "hi"}])
    # (2e6 * 0.075 + 1e6 * 0.30) / 1e6 = 0.15 + 0.30 = 0.45
    assert result.usd_cost == pytest.approx(0.45)
    assert _last_record(client)["cost_source"] == "override"


def test_safe_cost_prefers_nonzero_litellm_over_overrides(tmp_path: Path) -> None:
    overrides = {
        "groq/openai/gpt-oss-120b": {"input_per_1m": 0.15, "output_per_1m": 0.60},
    }
    cfg = _config_with_pricing(
        tmp_path, model="groq/openai/gpt-oss-120b", overrides=overrides
    )
    client = _make_client(
        tmp_path,
        completion_fn=lambda **kwargs: _fake_response(
            "ok", prompt_tokens=100, completion_tokens=50
        ),
        cost_fn=lambda **kwargs: 0.0123,
        config=cfg,
    )
    result = client.complete("curator", [{"role": "user", "content": "hi"}])
    assert result.usd_cost == pytest.approx(0.0123)
    assert _last_record(client)["cost_source"] == "litellm"


def test_safe_cost_passes_model_to_cost_fn(tmp_path: Path) -> None:
    seen: list[dict[str, Any]] = []

    def cost_fn(**kwargs: Any) -> float:
        seen.append(kwargs)
        return 0.01

    client = _make_client(
        tmp_path,
        completion_fn=lambda **kwargs: _fake_response("ok"),
        cost_fn=cost_fn,
    )
    client.complete("curator", [{"role": "user", "content": "hi"}])
    assert len(seen) == 1
    assert seen[0]["model"] == "gemini/test-primary"
    assert "completion_response" in seen[0]


def test_safe_cost_falls_back_to_cost_per_token_when_litellm_zero(tmp_path: Path) -> None:
    calls: list[dict[str, Any]] = []

    def cpt(**kwargs: Any) -> tuple[float, float]:
        calls.append(kwargs)
        return (0.002, 0.003)

    client = _make_client(
        tmp_path,
        completion_fn=lambda **kwargs: _fake_response(
            "ok", prompt_tokens=100, completion_tokens=50
        ),
        cost_fn=lambda **kwargs: 0.0,
        cost_per_token_fn=cpt,
    )
    result = client.complete("curator", [{"role": "user", "content": "hi"}])
    assert result.usd_cost == pytest.approx(0.005)
    assert calls == [
        {"model": "gemini/test-primary", "prompt_tokens": 100, "completion_tokens": 50}
    ]
    assert _last_record(client)["cost_source"] == "cost_per_token"


def test_safe_cost_falls_back_to_cost_per_token_when_litellm_raises(tmp_path: Path) -> None:
    def cost_fn(**kwargs: Any) -> float:
        raise Exception("boom")

    client = _make_client(
        tmp_path,
        completion_fn=lambda **kwargs: _fake_response("ok"),
        cost_fn=cost_fn,
        cost_per_token_fn=lambda **kwargs: (0.001, 0.0),
    )
    result = client.complete("curator", [{"role": "user", "content": "hi"}])
    assert result.usd_cost == pytest.approx(0.001)
    assert _last_record(client)["cost_source"] == "cost_per_token"


def test_safe_cost_cost_per_token_beats_override(tmp_path: Path) -> None:
    overrides = {
        "gemini/test-primary": {"input_per_1m": 100.0, "output_per_1m": 100.0},
    }
    cfg = _config_with_pricing(tmp_path, model="gemini/test-primary", overrides=overrides)
    client = _make_client(
        tmp_path,
        completion_fn=lambda **kwargs: _fake_response("ok"),
        cost_fn=lambda **kwargs: 0.0,
        cost_per_token_fn=lambda **kwargs: (0.004, 0.0),
        config=cfg,
    )
    result = client.complete("curator", [{"role": "user", "content": "hi"}])
    assert result.usd_cost == pytest.approx(0.004)
    assert _last_record(client)["cost_source"] == "cost_per_token"


def test_safe_cost_falls_through_when_cost_per_token_raises(tmp_path: Path) -> None:
    overrides = {
        "gemini/test-primary": {"input_per_1m": 1.0, "output_per_1m": 2.0},
    }
    cfg = _config_with_pricing(tmp_path, model="gemini/test-primary", overrides=overrides)

    def cpt(**kwargs: Any) -> tuple[float, float]:
        raise Exception("not mapped")

    client = _make_client(
        tmp_path,
        completion_fn=lambda **kwargs: _fake_response(
            "ok", prompt_tokens=1_000_000, completion_tokens=1_000_000
        ),
        cost_fn=lambda **kwargs: 0.0,
        cost_per_token_fn=cpt,
        config=cfg,
    )
    result = client.complete("curator", [{"role": "user", "content": "hi"}])
    assert result.usd_cost == pytest.approx(3.0)
    assert _last_record(client)["cost_source"] == "override"


def test_safe_cost_warns_and_returns_zero_when_unresolved(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = _config_with_pricing(tmp_path, model="groq/openai/gpt-oss-120b", overrides={})
    client = _make_client(
        tmp_path,
        completion_fn=lambda **kwargs: _fake_response(
            "ok", prompt_tokens=10, completion_tokens=5
        ),
        cost_fn=lambda **kwargs: 0.0,
        config=cfg,
    )
    result = client.complete("curator", [{"role": "user", "content": "hi"}])
    assert result.usd_cost == 0.0
    err = capsys.readouterr().err
    assert "warning: unresolved cost" in err
    assert "groq/openai/gpt-oss-120b" in err
    assert "tokens=15" in err
    assert _last_record(client)["cost_source"] == "unknown"


def test_safe_cost_zero_tokens_zero_cost_does_not_warn(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    client = _make_client(
        tmp_path,
        completion_fn=lambda **kwargs: _fake_response(
            "ok", prompt_tokens=0, completion_tokens=0
        ),
        cost_fn=lambda **kwargs: 0.0,
    )
    result = client.complete("curator", [{"role": "user", "content": "hi"}])
    assert result.usd_cost == 0.0
    assert "unresolved cost" not in capsys.readouterr().err
    assert _last_record(client)["cost_source"] is None


def test_failed_call_trace_has_error_cost_source(tmp_path: Path) -> None:
    def completion_fn(**kwargs: Any) -> Any:
        raise ValueError("boom")

    client = _make_client(tmp_path, completion_fn=completion_fn)
    with pytest.raises(ValueError):
        client.complete("curator", [{"role": "user", "content": "hi"}])
    record = _last_record(client)
    assert record["ok"] is False
    assert record["cost_source"] == "error"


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


def test_model_has_litellm_price_catalog_probe() -> None:
    from src.llm import model_has_litellm_price

    assert model_has_litellm_price("gemini/gemini-3.5-flash-lite") is True
    assert model_has_litellm_price("mystery/unpriced-model") is False
