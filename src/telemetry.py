"""Cross-run telemetry from state.json + trace.jsonl (read-only)."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from src.schemas import RunState, TagCount, TelemetrySummary
from src.trace import TraceRecord

_IN_FLIGHT = frozenset({"INIT", "CURATED", "DRAFTING", "GATED"})
_PASS_STATUSES = frozenset({"PASSED_GATE", "APPROVED"})


def _profile_matches(actual: str | None, requested: str | None) -> bool:
    if not requested:
        return True
    if not actual:
        return False
    return actual == requested


def _load_state(path: Path) -> RunState | None:
    try:
        return RunState.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _sum_trace_usd(path: Path) -> tuple[float, int]:
    """Return (sum usd_cost, line_count). Missing/empty file → (0.0, 0)."""
    if not path.is_file():
        return 0.0, 0
    total = 0.0
    count = 0
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return 0.0, 0
    for line in text.splitlines():
        raw = line.strip()
        if not raw:
            continue
        try:
            rec = TraceRecord.model_validate_json(raw)
        except ValueError:
            continue
        total += float(rec.usd_cost)
        count += 1
    return total, count


def summarize_telemetry(
    runs_dir: Path,
    *,
    profile: str | None = None,
) -> TelemetrySummary:
    if not runs_dir.is_dir():
        return TelemetrySummary(
            profile_filter=profile,
            runs_scanned=0,
            status_counts=[],
            failure_modes=[],
            terminal_runs=0,
            terminal_passes=0,
            terminal_pass_rate=None,
            total_budget_usd=0.0,
            total_trace_usd=0.0,
            silent_cost_zero_runs=0,
            silent_cost_zero_run_ids=[],
        )

    status_counter: Counter[str] = Counter()
    failure_counter: Counter[str] = Counter()
    total_budget = 0.0
    total_trace = 0.0
    terminal_runs = 0
    terminal_passes = 0
    silent_ids: list[str] = []
    scanned = 0

    for run_dir in sorted(p for p in runs_dir.iterdir() if p.is_dir()):
        state = _load_state(run_dir / "state.json")
        if state is None:
            continue
        if not _profile_matches(state.profile, profile):
            continue
        scanned += 1
        status_counter[state.status] += 1
        total_budget += float(state.budget.usd_spent)

        if state.status.startswith("FAILED_"):
            failure_counter[state.status] += 1

        if state.status not in _IN_FLIGHT:
            terminal_runs += 1
            if state.status in _PASS_STATUSES:
                terminal_passes += 1

        trace_usd, trace_lines = _sum_trace_usd(run_dir / "trace.jsonl")
        total_trace += trace_usd
        if state.budget.usd_spent > 0 and trace_lines > 0 and trace_usd == 0.0:
            silent_ids.append(state.run_id)

    pass_rate = (
        (terminal_passes / terminal_runs) if terminal_runs > 0 else None
    )
    return TelemetrySummary(
        profile_filter=profile,
        runs_scanned=scanned,
        status_counts=[
            TagCount(tag=tag, count=count) for tag, count in status_counter.most_common()
        ],
        failure_modes=[
            TagCount(tag=tag, count=count)
            for tag, count in failure_counter.most_common()
        ],
        terminal_runs=terminal_runs,
        terminal_passes=terminal_passes,
        terminal_pass_rate=pass_rate,
        total_budget_usd=total_budget,
        total_trace_usd=total_trace,
        silent_cost_zero_runs=len(silent_ids),
        silent_cost_zero_run_ids=silent_ids,
    )
