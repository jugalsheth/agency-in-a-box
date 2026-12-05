from __future__ import annotations

import time
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Protocol

from src.config import AppConfig
from src.context import ContextBuilder
from src.gate_deterministic import run_tier0
from src.gate_judge import run_tier1, run_tier2
from src.llm import ModelResponse
from src.memory import MemoryStore
from src.schemas import (
    ContentBrief,
    DraftAttempt,
    GateSummary,
    MemoryLookupResult,
    RunState,
    RunStatus,
)


class SupportsComplete(Protocol):
    def complete(
        self,
        role: str,
        messages: list[dict],
        *,
        response_format: type | None = None,
        tools: list | None = None,
        step: str = "complete",
    ) -> ModelResponse: ...


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _tier0_rule_ids(gate: GateSummary) -> list[str]:
    return sorted(v.rule_id for v in gate.tier0.violations)


class AgencyLoop:
    def __init__(
        self,
        config: AppConfig,
        client: SupportsComplete,
        runs_dir: Path,
    ) -> None:
        self._config = config
        self._client = client
        self._runs_dir = runs_dir
        self._context = ContextBuilder(config.profile_dir)
        self._run_started_at: float | None = None

    def start(
        self,
        raw_prompt: str,
        *,
        run_id: str | None = None,
        as_of: date | None = None,
        force: bool = False,
    ) -> RunState:
        rid = run_id or f"run_{uuid.uuid4().hex[:12]}"
        now = _utc_now()
        effective_as_of = as_of or now.date()
        state = RunState(
            run_id=rid,
            profile=self._config.profile,
            status="INIT",
            created_at=now,
            updated_at=now,
            raw_prompt=raw_prompt,
        )
        self._run_started_at = time.perf_counter()
        self._save(state)
        blocked = self._maybe_fail_duplicate(state, as_of=effective_as_of, force=force)
        if blocked:
            return blocked
        return self._continue(state, as_of=effective_as_of)

    def resume(self, run_id: str, *, as_of: date | None = None) -> RunState:
        state = self._load(run_id)
        self._run_started_at = time.perf_counter() - state.budget.elapsed_seconds
        return self._continue(state, as_of=as_of or _utc_now().date())

    def replay_from_gate(self, run_id: str) -> RunState:
        state = self._load(run_id)
        if state.brief is None:
            raise ValueError(f"run {run_id} has no brief to replay")
        draft = state.final_draft
        if draft is None and state.attempts:
            draft = state.attempts[-1].text
        if not draft:
            raise ValueError(f"run {run_id} has no draft to re-gate")
        self._run_started_at = time.perf_counter() - state.budget.elapsed_seconds
        return self._after_draft(state, draft)

    def _maybe_fail_duplicate(
        self,
        state: RunState,
        *,
        as_of: date,
        force: bool,
    ) -> RunState | None:
        store = MemoryStore(self._config.profile_dir)
        match = store.check_duplicate_topic(state.raw_prompt, as_of=as_of)
        if match is None or force:
            return None
        state.memory = MemoryLookupResult(duplicate_topic=match)
        reason = (
            f"duplicate topic {match.topic_id} covered {match.covered_at} "
            f"({match.days_ago} days ago)"
        )
        return self._fail(state, "FAILED_DUPLICATE_TOPIC", reason)

    def _apply_memory(self, state: RunState, *, as_of: date) -> RunState:
        assert state.brief is not None
        store = MemoryStore(self._config.profile_dir)
        memory = store.lookup(
            brief_text=state.raw_prompt,
            format_type=state.brief.format_type,
            as_of=as_of,
        )
        state.memory = memory
        state.brief.allowed_moment_ids = [m.id for m in memory.moments]
        self._save(state)
        return state

    def _continue(self, state: RunState, *, as_of: date | None = None) -> RunState:
        effective_as_of = as_of or _utc_now().date()
        if state.status in {
            "PASSED_GATE",
            "FAILED_MAX_ROUNDS",
            "FAILED_CIRCUIT_BREAKER",
            "FAILED_BUDGET",
            "FAILED_DUPLICATE_TOPIC",
            "APPROVED",
            "REJECTED",
        }:
            return state

        if state.status in {"INIT"} and state.brief is None:
            blocked = self._budget_block(state)
            if blocked:
                return blocked
            state = self._curate(state)

        if state.status in {"FAILED_BUDGET", "FAILED_DUPLICATE_TOPIC"}:
            return state

        if state.brief is None:
            raise ValueError("brief missing after curation")

        if state.memory is None:
            state = self._apply_memory(state, as_of=effective_as_of)

        while state.status not in {
            "PASSED_GATE",
            "FAILED_MAX_ROUNDS",
            "FAILED_CIRCUIT_BREAKER",
            "FAILED_BUDGET",
            "FAILED_DUPLICATE_TOPIC",
        }:
            if state.budget.rounds_used >= self._config.budgets.max_rounds:
                return self._fail(state, "FAILED_MAX_ROUNDS", "max rounds exhausted")

            blocked = self._budget_block(state)
            if blocked:
                return blocked

            latest = state.attempts[-1] if state.attempts else None
            draft = self._draft(
                state,
                latest_draft=latest.text if latest else None,
                gate=latest.gate if latest else None,
            )
            if state.status == "FAILED_BUDGET":
                return state
            state = self._after_draft(state, draft)

        return state

    def _curate(self, state: RunState) -> RunState:
        messages = [
            {
                "role": "system",
                "content": (
                    "Curate a ContentBrief for this creator. "
                    "Return structured JSON matching the schema."
                ),
            },
            {"role": "user", "content": state.raw_prompt},
        ]
        resp = self._client.complete(
            "curator",
            messages,
            response_format=ContentBrief,
            step="curate",
        )
        self._apply_usage(state, resp)
        if not isinstance(resp.parsed, ContentBrief):
            raise ValueError("curator did not return ContentBrief")
        state.brief = resp.parsed
        return self._set_status(state, "CURATED")

    def _draft(
        self,
        state: RunState,
        *,
        latest_draft: str | None,
        gate: GateSummary | None,
    ) -> str:
        assert state.brief is not None
        messages = self._context.build_drafter_messages(
            state.brief,
            latest_draft=latest_draft,
            gate=gate,
            memory=state.memory,
        )
        self._set_status(state, "DRAFTING")
        resp = self._client.complete("drafter", messages, step="draft")
        self._apply_usage(state, resp)
        state.budget.rounds_used += 1
        self._save(state)
        return resp.content

    def _after_draft(self, state: RunState, draft: str) -> RunState:
        assert state.brief is not None
        tier0 = run_tier0(draft, state.brief, self._config.profile_dir)
        round_num = len(state.attempts) + 1
        tier1 = None
        tier2 = None
        passed = False

        if tier0.passed:
            blocked = self._budget_block(state)
            if blocked:
                return blocked
            tier1, resp1 = run_tier1(
                draft, state.brief, self._config.profile_dir, self._client
            )
            self._apply_usage(state, resp1)

            if tier1.passed:
                blocked = self._budget_block(state)
                if blocked:
                    return blocked
                tier2, resp2 = run_tier2(
                    draft, state.brief, self._config.profile_dir, self._client
                )
                self._apply_usage(state, resp2)
                passed = tier2.passed

        gate = GateSummary(
            round_num=round_num,
            tier0=tier0,
            tier1=tier1,
            tier2=tier2,
            passed=passed,
        )
        state.attempts.append(DraftAttempt(round_num=round_num, text=draft, gate=gate))
        state.final_draft = draft
        state = self._set_status(state, "GATED")

        if gate.passed:
            return self._set_status(state, "PASSED_GATE")

        if len(state.attempts) >= 2:
            prev = state.attempts[-2].gate
            curr_ids = _tier0_rule_ids(gate)
            prev_ids = _tier0_rule_ids(prev)
            # Only trip when both rounds FAILED Tier 0 with the same non-empty rule_ids.
            # Empty lists (Tier 0 passed) must not false-positive.
            if curr_ids and curr_ids == prev_ids and not gate.tier0.passed and not prev.tier0.passed:
                return self._fail(
                    state,
                    "FAILED_CIRCUIT_BREAKER",
                    "repeated identical Tier 0 rule_ids",
                )

        if state.budget.rounds_used >= self._config.budgets.max_rounds:
            return self._fail(state, "FAILED_MAX_ROUNDS", "max rounds exhausted")

        return state

    def _budget_block(self, state: RunState) -> RunState | None:
        self._sync_elapsed(state)
        caps = self._config.budgets
        b = state.budget
        reasons: list[str] = []
        if b.usd_spent >= caps.max_usd_per_run:
            reasons.append("usd")
        if b.input_tokens >= caps.max_input_tokens_per_run:
            reasons.append("input_tokens")
        if b.output_tokens >= caps.max_output_tokens_per_run:
            reasons.append("output_tokens")
        if b.elapsed_seconds >= caps.max_run_seconds:
            reasons.append("wall_clock")
        if not reasons:
            return None
        return self._fail(state, "FAILED_BUDGET", "budget exceeded: " + ",".join(reasons))

    def _apply_usage(self, state: RunState, resp: ModelResponse) -> None:
        state.budget.input_tokens += resp.input_tokens
        state.budget.output_tokens += resp.output_tokens
        state.budget.cached_tokens += resp.cached_tokens
        state.budget.thinking_tokens += resp.thinking_tokens
        state.budget.usd_spent += resp.usd_cost
        self._sync_elapsed(state)

    def _sync_elapsed(self, state: RunState) -> None:
        if self._run_started_at is None:
            self._run_started_at = time.perf_counter()
        state.budget.elapsed_seconds = time.perf_counter() - self._run_started_at

    def _set_status(self, state: RunState, status: RunStatus) -> RunState:
        state.status = status
        state.updated_at = _utc_now()
        self._save(state)
        return state

    def _fail(self, state: RunState, status: RunStatus, reason: str) -> RunState:
        state.termination_reason = reason
        return self._set_status(state, status)

    def _run_dir(self, run_id: str) -> Path:
        return self._runs_dir / run_id

    def _save(self, state: RunState) -> None:
        path = self._run_dir(state.run_id)
        path.mkdir(parents=True, exist_ok=True)
        (path / "state.json").write_text(state.model_dump_json(), encoding="utf-8")

    def _load(self, run_id: str) -> RunState:
        path = self._run_dir(run_id) / "state.json"
        return RunState.model_validate_json(path.read_text(encoding="utf-8"))
