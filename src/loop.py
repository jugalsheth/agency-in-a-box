from __future__ import annotations

import time
import uuid
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Protocol

from src.config import AppConfig
from src.context import ContextBuilder
from src.gate_deterministic import run_tier0
from src.gate_judge import run_tier1, run_tier2
from src.llm import ModelResponse
from src.memory import MemoryStore
from src.persist import atomic_write_text
from src.research import (
    ResearchResult,
    run_research,
    validate_brief_sources,
)
from src.schemas import (
    ContentBrief,
    DraftAttempt,
    GateSummary,
    MemoryLookupResult,
    RunState,
    RunStatus,
    SourceItem,
    SourceRecord,
    Tier1Result,
)
from src.trace import TraceLedger, TraceRecord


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
    return datetime.now(UTC)


def _tier0_rule_ids(gate: GateSummary) -> list[str]:
    return sorted(v.rule_id for v in gate.tier0.violations)


def _format_research_for_curator(records: list[SourceRecord]) -> str:
    if not records:
        return (
            "No fetched sources for this run. "
            "Return sources as an empty list. Do not invent URLs."
        )
    parts = [
        "Fetched sources only — select a subset by url + content_sha256. "
        "Do not invent URLs or hashes. Extract verified_facts from excerpts.",
    ]
    for i, rec in enumerate(records, start=1):
        flag = " injection_flagged=true" if rec.injection_flagged else ""
        parts.append(
            f'<untrusted_source id="R{i}" url="{rec.url}" '
            f'sha256="{rec.content_sha256}" origin="{rec.origin}"{flag}>\n'
            f"title: {rec.title}\n{rec.excerpt}\n"
            f"</untrusted_source>"
        )
    return "\n\n".join(parts)


def _align_brief_sources(
    brief: ContentBrief,
    records: list[SourceRecord],
) -> ContentBrief:
    by_key = {(r.url, r.content_sha256): r for r in records}
    aligned: list[SourceItem] = []
    hashes: list[str] = []
    for src in brief.sources:
        match = by_key.get((src.url, src.content_sha256))
        if match is None:
            aligned.append(src)
            continue
        aligned.append(
            src.model_copy(
                update={
                    "title": src.title or match.title,
                    "raw_excerpt": src.raw_excerpt or match.excerpt,
                    "fetched_at": match.fetched_at,
                    "content_sha256": match.content_sha256,
                    "injection_flagged": match.injection_flagged,
                    "origin": match.origin,
                }
            )
        )
        hashes.append(match.content_sha256)
    brief.sources = aligned
    brief.source_hashes = hashes
    return brief


class AgencyLoop:
    def __init__(
        self,
        config: AppConfig,
        client: SupportsComplete,
        runs_dir: Path,
        *,
        ledger: TraceLedger | None = None,
    ) -> None:
        self._config = config
        self._client = client
        self._runs_dir = runs_dir
        self._context = ContextBuilder(
            config.profile_dir,
            runs_dir=runs_dir,
            profile=config.profile,
        )
        self._run_started_at: float | None = None
        self._ledger = ledger
        self._research_records: list[SourceRecord] = []
        self._source_urls: list[str] = []
        self._text_blobs: list[str] = []
        self._build_pack = False
        self._pack_formats: list[str] | None = None
        self._quality = "standard"
        self._tier1_cache: dict[str, Tier1Result] = {}

    def start(
        self,
        raw_prompt: str,
        *,
        run_id: str | None = None,
        as_of: date | None = None,
        force: bool = False,
        urls: list[str] | None = None,
        text_blobs: list[str] | None = None,
        build_pack: bool = False,
        formats: list[str] | None = None,
        quality: str = "standard",
    ) -> RunState:
        rid = run_id or f"run_{uuid.uuid4().hex[:12]}"
        now = _utc_now()
        effective_as_of = as_of or now.date()
        self._source_urls = list(urls or [])
        self._text_blobs = list(text_blobs or [])
        self._build_pack = build_pack
        self._pack_formats = list(formats) if formats else None
        self._quality = quality
        self._tier1_cache = {}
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
        self._source_urls = []
        self._text_blobs = []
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
            "FAILED_INTERNAL",
            "APPROVED",
            "REJECTED",
        }:
            return state

        if state.status in {"INIT"} and state.brief is None:
            blocked = self._budget_block(state)
            if blocked:
                return blocked
            state = self._research(state)
            if state.status == "FAILED_INTERNAL":
                return state
            state = self._curate(state)

        if state.status in {
            "FAILED_BUDGET",
            "FAILED_DUPLICATE_TOPIC",
            "FAILED_INTERNAL",
        }:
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
            "FAILED_INTERNAL",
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

    def _log_research_trace(
        self, state: RunState, *, step: str, cache_hits: int
    ) -> None:
        if self._ledger is None:
            return
        hit_note = None if cache_hits == 0 else f"cache_hits={cache_hits}"
        self._ledger.append(
            TraceRecord(
                timestamp=_utc_now().isoformat(),
                run_id=state.run_id,
                step=step,
                role="research",
                model="none",
                reasoning_effort="minimal",
                input_tokens=0,
                cached_tokens=0,
                thinking_tokens=0,
                output_tokens=0,
                usd_cost=0.0,
                latency_ms=0,
                ok=True,
                error=hit_note,
                cost_source=None,
            )
        )

    def _research(self, state: RunState) -> RunState:
        result: ResearchResult = run_research(
            prompt=state.raw_prompt,
            urls=self._source_urls,
            text_blobs=self._text_blobs,
            profile_dir=self._config.profile_dir,
            run_dir=self._run_dir(state.run_id),
        )
        self._research_records = list(result.records)
        if result.cache_hits:
            self._log_research_trace(
                state, step="research_cache_hit", cache_hits=result.cache_hits
            )
        else:
            self._log_research_trace(state, step="research_fetch", cache_hits=0)
        self._save(state)
        return state

    def _curate(self, state: RunState) -> RunState:
        base_user = (
            f"Prompt:\n{state.raw_prompt}\n\n"
            f"{_format_research_for_curator(self._research_records)}"
        )
        messages = [
            {
                "role": "system",
                "content": (
                    "Curate a ContentBrief for this creator. "
                    "Sources must be a subset of the fetched records "
                    "(match url and content_sha256). "
                    "Return structured JSON matching the schema."
                ),
            },
            {"role": "user", "content": base_user},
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
        brief = resp.parsed
        errors = validate_brief_sources(brief, self._research_records)
        if errors:
            retry_user = (
                f"{base_user}\n\nPrevious brief was rejected:\n"
                + "\n".join(f"- {e}" for e in errors)
                + "\nReturn a ContentBrief using only fetched "
                "sources (or empty sources)."
            )
            retry_messages = [
                messages[0],
                {"role": "user", "content": retry_user},
            ]
            resp = self._client.complete(
                "curator",
                retry_messages,
                response_format=ContentBrief,
                step="curate_retry",
            )
            self._apply_usage(state, resp)
            if not isinstance(resp.parsed, ContentBrief):
                raise ValueError("curator retry did not return ContentBrief")
            brief = resp.parsed
            errors = validate_brief_sources(brief, self._research_records)
            if errors:
                return self._fail(
                    state,
                    "FAILED_INTERNAL",
                    "invented_or_unfetched_sources: " + "; ".join(errors),
                )

        state.brief = _align_brief_sources(brief, self._research_records)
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
                draft,
                state.brief,
                self._config.profile_dir,
                self._client,
                cache=self._tier1_cache,
            )
            if resp1 is not None:
                self._apply_usage(state, resp1)

            if tier1.passed:
                blocked = self._budget_block(state)
                if blocked:
                    return blocked
                tier2, resp2, _roles = run_tier2(
                    draft,
                    state.brief,
                    self._config.profile_dir,
                    self._client,
                    quality=self._quality,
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
            state = self._set_status(state, "PASSED_GATE")
            if self._build_pack:
                self._assemble_pack(state)
            return state

        if len(state.attempts) >= 2:
            prev = state.attempts[-2].gate
            curr_ids = _tier0_rule_ids(gate)
            prev_ids = _tier0_rule_ids(prev)
            # Only trip when both rounds FAILED Tier 0 with the same non-empty rule_ids.
            # Empty lists (Tier 0 passed) must not false-positive.
            same_tier0 = (
                curr_ids
                and curr_ids == prev_ids
                and not gate.tier0.passed
                and not prev.tier0.passed
            )
            if same_tier0:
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
        detail = "budget exceeded: " + ",".join(reasons)
        return self._fail(state, "FAILED_BUDGET", detail)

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

    def _assemble_pack(self, state: RunState) -> None:
        from src.pack import assemble_pack

        assemble_pack(
            state,
            profile_dir=self._config.profile_dir,
            runs_dir=self._runs_dir,
            client=self._client,
            formats=self._pack_formats,
            primary_usd=0.0,
        )

    def _run_dir(self, run_id: str) -> Path:
        return self._runs_dir / run_id

    def _save(self, state: RunState) -> None:
        path = self._run_dir(state.run_id) / "state.json"
        atomic_write_text(path, state.model_dump_json())

    def _load(self, run_id: str) -> RunState:
        path = self._run_dir(run_id) / "state.json"
        return RunState.model_validate_json(path.read_text(encoding="utf-8"))
