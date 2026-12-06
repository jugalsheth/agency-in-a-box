"""Cross-run telemetry aggregation (Phase 5a)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from typer.testing import CliRunner

from src.cli import app
from src.schemas import BudgetState, RunState
from src.trace import TraceRecord

WHEN = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)


def _state(
    runs: Path,
    run_id: str,
    *,
    status: str,
    profile: str = "sample",
    usd: float = 0.0,
    reason: str | None = None,
) -> None:
    state = RunState(
        run_id=run_id,
        profile=profile,
        status=status,  # type: ignore[arg-type]
        created_at=WHEN,
        updated_at=WHEN,
        raw_prompt="brief",
        budget=BudgetState(usd_spent=usd),
        termination_reason=reason,
    )
    run_dir = runs / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "state.json").write_text(state.model_dump_json(), encoding="utf-8")


def _trace(
    runs: Path,
    run_id: str,
    *,
    costs: list[float],
    ok: bool = True,
    cost_source: str | None = None,
) -> None:
    path = runs / run_id / "trace.jsonl"
    lines: list[str] = []
    for i, cost in enumerate(costs):
        rec = TraceRecord(
            timestamp=WHEN.isoformat(),
            run_id=run_id,
            step=f"step_{i}",
            role="drafter",
            model="test/model",
            reasoning_effort="low",
            input_tokens=10,
            cached_tokens=0,
            thinking_tokens=0,
            output_tokens=5,
            usd_cost=cost,
            latency_ms=100,
            ok=ok,
            error=None if ok else "boom",
            cost_source=cost_source,  # type: ignore[arg-type]
        )
        lines.append(rec.model_dump_json())
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_empty_runs_dir(tmp_path: Path) -> None:
    from src.telemetry import summarize_telemetry

    summary = summarize_telemetry(tmp_path / "missing")
    assert summary.runs_scanned == 0
    assert summary.status_counts == []
    assert summary.total_budget_usd == 0.0
    assert summary.total_trace_usd == 0.0
    assert summary.silent_cost_zero_runs == 0
    assert summary.undercounted_cost_calls == 0
    assert summary.undercounted_cost_run_ids == []
    assert summary.terminal_pass_rate is None


def test_status_counts_and_pass_rate(tmp_path: Path) -> None:
    from src.telemetry import summarize_telemetry

    runs = tmp_path / "runs"
    _state(runs, "a", status="PASSED_GATE", usd=0.01)
    _state(runs, "b", status="APPROVED", usd=0.02)
    _state(runs, "c", status="FAILED_CIRCUIT_BREAKER", reason="repeated Tier 0", usd=0.03)
    _state(runs, "d", status="DRAFTING", usd=0.0)  # in-flight — excluded from pass rate

    summary = summarize_telemetry(runs)
    assert summary.runs_scanned == 4
    by_status = {row.tag: row.count for row in summary.status_counts}
    assert by_status["PASSED_GATE"] == 1
    assert by_status["APPROVED"] == 1
    assert by_status["FAILED_CIRCUIT_BREAKER"] == 1
    assert by_status["DRAFTING"] == 1
    # Terminal = 3 (exclude DRAFTING); pass = PASSED_GATE + APPROVED = 2 → 2/3
    assert summary.terminal_runs == 3
    assert summary.terminal_passes == 2
    assert summary.terminal_pass_rate == pytest.approx(2 / 3)
    fail_modes = {row.tag: row.count for row in summary.failure_modes}
    assert fail_modes["FAILED_CIRCUIT_BREAKER"] == 1


def test_cost_rollup_and_silent_zero(tmp_path: Path) -> None:
    from src.telemetry import summarize_telemetry

    runs = tmp_path / "runs"
    _state(runs, "ok", status="PASSED_GATE", usd=0.05)
    _trace(runs, "ok", costs=[0.02, 0.03])
    _state(runs, "silent", status="PASSED_GATE", usd=0.04)
    _trace(runs, "silent", costs=[0.0, 0.0])  # budget says spend, traces all zero
    _state(runs, "no_trace", status="FAILED_BUDGET", usd=0.01)

    summary = summarize_telemetry(runs)
    assert summary.total_budget_usd == pytest.approx(0.10)
    assert summary.total_trace_usd == pytest.approx(0.05)
    assert summary.silent_cost_zero_runs == 1
    assert "silent" in summary.silent_cost_zero_run_ids
    # ok traces with tokens and $0 are also undercounted calls.
    assert summary.undercounted_cost_calls == 2
    assert summary.undercounted_cost_run_ids == ["silent"]


def test_undercounted_when_budget_and_trace_both_zero(tmp_path: Path) -> None:
    from src.telemetry import summarize_telemetry

    runs = tmp_path / "runs"
    # Coupled zeros: _resolve_cost left cost unresolved, so budget and traces both say $0.
    _state(runs, "coupled", status="PASSED_GATE", usd=0.0)
    _trace(runs, "coupled", costs=[0.0, 0.01, 0.0])
    _state(runs, "clean", status="PASSED_GATE", usd=0.03)
    _trace(runs, "clean", costs=[0.01, 0.02])

    summary = summarize_telemetry(runs)
    assert summary.silent_cost_zero_runs == 0
    assert summary.undercounted_cost_calls == 2
    assert summary.undercounted_cost_run_ids == ["coupled"]


def test_undercount_flags_unknown_cost_source(tmp_path: Path) -> None:
    from src.telemetry import summarize_telemetry

    runs = tmp_path / "runs"
    _state(runs, "unk", status="PASSED_GATE", usd=0.0)
    _trace(runs, "unk", costs=[0.0], cost_source="unknown")

    summary = summarize_telemetry(runs)
    assert summary.undercounted_cost_calls == 1
    assert summary.undercounted_cost_run_ids == ["unk"]


@pytest.mark.parametrize("source", ["override", "litellm", "cost_per_token", "error"])
def test_undercount_ignores_resolved_cost_sources(tmp_path: Path, source: str) -> None:
    from src.telemetry import summarize_telemetry

    runs = tmp_path / "runs"
    _state(runs, "deliberate", status="PASSED_GATE", usd=0.0)
    _trace(runs, "deliberate", costs=[0.0], cost_source=source)

    summary = summarize_telemetry(runs)
    assert summary.undercounted_cost_calls == 0
    assert summary.undercounted_cost_run_ids == []


def test_undercount_ignores_failed_calls(tmp_path: Path) -> None:
    from src.telemetry import summarize_telemetry

    runs = tmp_path / "runs"
    _state(runs, "failed", status="FAILED_BUDGET", usd=0.0)
    _trace(runs, "failed", costs=[0.0], ok=False)

    summary = summarize_telemetry(runs)
    assert summary.undercounted_cost_calls == 0
    assert summary.undercounted_cost_run_ids == []


def test_profile_filter(tmp_path: Path) -> None:
    from src.telemetry import summarize_telemetry

    runs = tmp_path / "runs"
    _state(runs, "a1", status="PASSED_GATE", profile="acme", usd=0.01)
    _state(runs, "b1", status="FAILED_BUDGET", profile="other", usd=0.99)

    summary = summarize_telemetry(runs, profile="acme")
    assert summary.profile_filter == "acme"
    assert summary.runs_scanned == 1
    assert summary.total_budget_usd == pytest.approx(0.01)


def test_cli_telemetry_summary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runs = tmp_path / "runs"
    _state(runs, "r1", status="PASSED_GATE", usd=0.01)
    _state(
        runs,
        "r2",
        status="FAILED_CIRCUIT_BREAKER",
        reason="repeated identical Tier 0 rule_ids",
        usd=0.02,
    )
    monkeypatch.setattr("src.cli._repo_root", lambda: tmp_path)

    result = CliRunner().invoke(
        app,
        ["telemetry", "summary", "--runs-dir", str(runs)],
        env={"COLUMNS": "120", "TERM": "dumb"},
    )
    blob = (result.stdout or "") + (result.stderr or "")
    assert result.exit_code == 0, blob
    assert "PASSED_GATE" in blob
    assert "FAILED_CIRCUIT_BREAKER" in blob
    assert "Telemetry" in blob or "telemetry" in blob.lower()


def test_cli_telemetry_summary_shows_undercounted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runs = tmp_path / "runs"
    _state(runs, "coupled", status="PASSED_GATE", usd=0.0)
    _trace(runs, "coupled", costs=[0.0])
    monkeypatch.setattr("src.cli._repo_root", lambda: tmp_path)

    result = CliRunner().invoke(
        app,
        ["telemetry", "summary", "--runs-dir", str(runs)],
        env={"COLUMNS": "200", "TERM": "dumb"},
    )
    blob = (result.stdout or "") + (result.stderr or "")
    assert result.exit_code == 0, blob
    assert "undercounted_calls=1" in blob
    assert "coupled" in blob
