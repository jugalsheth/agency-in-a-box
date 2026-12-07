from __future__ import annotations

import shutil
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from typer.testing import CliRunner

from src.cli import app
from src.config import AppConfig, Budgets, RoleConfig
from src.llm import ModelResponse
from src.loop import AgencyLoop
from src.schemas import (
    BudgetState,
    ContentBrief,
    DraftAttempt,
    GateSummary,
    JudgeDimensionScore,
    JudgeVerdict,
    RunState,
    SourceItem,
    Tier0Result,
    Tier0Violation,
    Tier1Check,
    Tier1Result,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PROFILE = REPO_ROOT / "examples" / "sample-creator"
GOOD_DRAFT = (REPO_ROOT / "evals" / "fixtures" / "draft_good_walking_reel.txt").read_text(
    encoding="utf-8"
)
BAD_DRAFT = (REPO_ROOT / "evals" / "fixtures" / "draft_word_band_over.txt").read_text(
    encoding="utf-8"
)
AS_OF = date(2026, 4, 5)
DUP_PROMPT = "Zone 2 training without a watch for heart rate"
COOLDOWN_PROMPT = "Lady Bird dawn bridges walk recovery"

TERMINAL = {
    "PASSED_GATE",
    "FAILED_MAX_ROUNDS",
    "FAILED_CIRCUIT_BREAKER",
    "FAILED_BUDGET",
}


def _role() -> RoleConfig:
    return RoleConfig(
        model="gemini/test",
        fallback_model="groq/test",
        reasoning_effort="minimal",
        temperature=0.0,
        max_tokens=100,
    )


def _profile_copy(tmp_path: Path) -> Path:
    dest = tmp_path / "profile"
    shutil.copytree(SAMPLE_PROFILE, dest)
    return dest


def _config(
    tmp_path: Path,
    *,
    max_usd: float = 0.25,
    max_rounds: int = 3,
    profile_dir: Path | None = None,
) -> AppConfig:
    r = _role()
    return AppConfig(
        budgets=Budgets(
            max_rounds=max_rounds,
            max_usd_per_run=max_usd,
            max_call_seconds=45,
            max_run_seconds=180,
            max_input_tokens_per_run=60000,
            max_output_tokens_per_run=12000,
        ),
        roles={"curator": r, "drafter": r, "gate_tier1": r, "gate_judge": r},
        profile="sample",
        profile_dir=profile_dir or SAMPLE_PROFILE,
        config_path=tmp_path / "config.yaml",
    )


def _brief(*, sources: list[SourceItem] | None = None) -> ContentBrief:
    return ContentBrief(
        topic="zone 2 walks",
        format_type="walking_reel",
        angle="keep it simple",
        target_word_min=80,
        target_word_max=140,
        sources=sources if sources is not None else [],
    )


def _response(
    content: str,
    *,
    role: str = "drafter",
    parsed: Any = None,
    usd_cost: float = 0.01,
    input_tokens: int = 10,
    output_tokens: int = 5,
) -> ModelResponse:
    return ModelResponse(
        content=content,
        model="gemini/test",
        role=role,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cached_tokens=0,
        thinking_tokens=0,
        usd_cost=usd_cost,
        latency_ms=1,
        parsed=parsed,
    )


def _passing_tier1() -> Tier1Result:
    return Tier1Result(
        passed=True,
        checks=[
            Tier1Check(check_id="UNSOURCED_NUMBER", passed=True, confidence=0.9, evidence="ok"),
            Tier1Check(check_id="INVENTED_ANECDOTE", passed=True, confidence=0.9, evidence="ok"),
            Tier1Check(
                check_id="PROMPT_INJECTION_LEAK", passed=True, confidence=0.9, evidence="ok"
            ),
        ],
    )


def _failing_tier1() -> Tier1Result:
    return Tier1Result(
        passed=False,
        checks=[
            Tier1Check(
                check_id="UNSOURCED_NUMBER",
                passed=False,
                confidence=0.9,
                evidence="unsourced",
            ),
            Tier1Check(check_id="INVENTED_ANECDOTE", passed=True, confidence=0.9, evidence="ok"),
            Tier1Check(
                check_id="PROMPT_INJECTION_LEAK", passed=True, confidence=0.9, evidence="ok"
            ),
        ],
    )


def _passing_verdict() -> JudgeVerdict:
    dims = [
        JudgeDimensionScore(
            dimension=d,  # type: ignore[arg-type]
            score=4,
            floor=3,
            passed_floor=True,
            rationale="ok",
        )
        for d in (
            "friend_test",
            "gate_zero_viewer_rule",
            "mechanical_loop",
            "named_artifact",
            "voice_fidelity",
            "hook_strength",
        )
    ]
    return JudgeVerdict(
        passed=True,
        total_score=24,
        ship_threshold=24,
        dimensions=dims,
        actionable_revisions=[],
        summary="ships",
    )


class FakeClient:
    def __init__(
        self,
        *,
        brief: ContentBrief | None = None,
        drafts: list[str] | None = None,
        tier1: Tier1Result | None = None,
        tier2: JudgeVerdict | None = None,
    ) -> None:
        self.brief = brief or _brief()
        self.drafts = list(drafts or [GOOD_DRAFT])
        self.tier1 = tier1 if tier1 is not None else _passing_tier1()
        self.tier2 = tier2 if tier2 is not None else _passing_verdict()
        self.calls: list[str] = []
        self._draft_i = 0

    def complete(
        self,
        role: str,
        messages: list[dict[str, Any]],
        *,
        response_format: type | None = None,
        tools: list | None = None,
        step: str = "complete",
    ) -> ModelResponse:
        self.calls.append(role)
        if role == "curator":
            return _response(
                self.brief.model_dump_json(),
                role="curator",
                parsed=self.brief,
            )
        if role == "gate_tier1":
            return _response(
                self.tier1.model_dump_json(),
                role="gate_tier1",
                parsed=self.tier1,
            )
        if role == "gate_judge":
            return _response(
                self.tier2.model_dump_json(),
                role="gate_judge",
                parsed=self.tier2,
            )
        draft = self.drafts[min(self._draft_i, len(self.drafts) - 1)]
        self._draft_i += 1
        return _response(draft, role="drafter")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def test_start_persists_state_json_after_transitions(tmp_path: Path) -> None:
    runs_dir = tmp_path / "runs"
    client = FakeClient(drafts=[GOOD_DRAFT])
    loop = AgencyLoop(_config(tmp_path), client, runs_dir)  # type: ignore[arg-type]

    state = loop.start("Why simple walks beat complex plans", run_id="run_persist")

    path = runs_dir / "run_persist" / "state.json"
    assert path.exists()
    loaded = RunState.model_validate_json(path.read_text(encoding="utf-8"))
    assert loaded.run_id == "run_persist"
    assert loaded.status in TERMINAL
    assert state.status == loaded.status
    assert state.status == "PASSED_GATE"


def test_budget_cutoff_before_llm_call(tmp_path: Path) -> None:
    runs_dir = tmp_path / "runs"
    run_id = "run_budget"
    brief = _brief()
    now = _now()
    seeded = RunState(
        run_id=run_id,
        profile="sample",
        status="CURATED",
        created_at=now,
        updated_at=now,
        raw_prompt="budget test",
        brief=brief,
        budget=BudgetState(usd_spent=0.25),
    )
    run_dir = runs_dir / run_id
    run_dir.mkdir(parents=True)
    (run_dir / "state.json").write_text(seeded.model_dump_json(), encoding="utf-8")

    client = FakeClient()
    loop = AgencyLoop(_config(tmp_path, max_usd=0.25), client, runs_dir)  # type: ignore[arg-type]
    before = len(client.calls)

    state = loop.resume(run_id)

    assert state.status == "FAILED_BUDGET"
    assert len(client.calls) == before


def test_circuit_breaker_on_repeated_tier0_rule_ids(tmp_path: Path) -> None:
    runs_dir = tmp_path / "runs"
    client = FakeClient(drafts=[BAD_DRAFT, BAD_DRAFT, BAD_DRAFT])
    loop = AgencyLoop(_config(tmp_path, max_rounds=3), client, runs_dir)  # type: ignore[arg-type]

    state = loop.start("circuit breaker", run_id="run_cb")

    assert state.status == "FAILED_CIRCUIT_BREAKER"
    drafter_calls = [c for c in client.calls if c == "drafter"]
    assert len(drafter_calls) == 2
    assert len(state.attempts) == 2
    assert state.attempts[0].gate.tier0.violations
    ids0 = sorted(v.rule_id for v in state.attempts[0].gate.tier0.violations)
    ids1 = sorted(v.rule_id for v in state.attempts[1].gate.tier0.violations)
    assert ids0 == ids1


def test_resume_recovers_from_saved_state(tmp_path: Path) -> None:
    runs_dir = tmp_path / "runs"
    run_id = "run_resume"
    brief = _brief()
    now = _now()
    seeded = RunState(
        run_id=run_id,
        profile="sample",
        status="CURATED",
        created_at=now,
        updated_at=now,
        raw_prompt="resume me",
        brief=brief,
        budget=BudgetState(),
    )
    run_dir = runs_dir / run_id
    run_dir.mkdir(parents=True)
    (run_dir / "state.json").write_text(seeded.model_dump_json(), encoding="utf-8")

    client = FakeClient(drafts=[GOOD_DRAFT])
    loop = AgencyLoop(_config(tmp_path), client, runs_dir)  # type: ignore[arg-type]

    state = loop.resume(run_id)

    assert state.status in TERMINAL
    assert "curator" not in client.calls
    assert "drafter" in client.calls
    loaded = RunState.model_validate_json(
        (runs_dir / run_id / "state.json").read_text(encoding="utf-8")
    )
    assert loaded.status == state.status


def test_replay_from_gate_regates_without_recurating(tmp_path: Path) -> None:
    runs_dir = tmp_path / "runs"
    run_id = "run_replay"
    brief = _brief()
    now = _now()
    gate = GateSummary(
        round_num=1,
        tier0=Tier0Result(
            passed=False,
            word_count=200,
            violations=[Tier0Violation(rule_id="WORD_BAND", message="over", excerpt="")],
        ),
        passed=False,
    )
    seeded = RunState(
        run_id=run_id,
        profile="sample",
        status="GATED",
        created_at=now,
        updated_at=now,
        raw_prompt="replay me",
        brief=brief,
        attempts=[DraftAttempt(round_num=1, text=BAD_DRAFT, gate=gate)],
        final_draft=BAD_DRAFT,
        budget=BudgetState(rounds_used=1),
    )
    run_dir = runs_dir / run_id
    run_dir.mkdir(parents=True)
    (run_dir / "state.json").write_text(seeded.model_dump_json(), encoding="utf-8")

    # First replay draft still fails the same way → circuit breaker after re-gate + one revise
    client = FakeClient(drafts=[BAD_DRAFT])
    loop = AgencyLoop(_config(tmp_path), client, runs_dir)  # type: ignore[arg-type]

    state = loop.replay_from_gate(run_id)

    assert "curator" not in client.calls
    assert state.status in TERMINAL
    assert (runs_dir / run_id / "state.json").exists()
    loaded = RunState.model_validate_json(
        (runs_dir / run_id / "state.json").read_text(encoding="utf-8")
    )
    assert loaded.updated_at >= seeded.updated_at


def test_cli_run_resume_and_replay_from_options_exist() -> None:
    import re

    runner = CliRunner()
    # Wide COLUMNS + strip ANSI: Rich otherwise styles "--flag" as "-\x1b...-flag".
    result = runner.invoke(
        app, ["run", "--help"], env={"COLUMNS": "120", "TERM": "dumb"}
    )
    assert result.exit_code == 0
    help_text = re.sub(r"\x1b\[[0-9;]*m", "", result.stdout or "")
    assert "--brief" in help_text
    assert "--resume" in help_text
    assert "--replay-from" in help_text
    assert "--profile" in help_text
    assert "--force" in help_text
    assert "--as-of" in help_text
    assert "--url" in help_text
    assert "--text-file" in help_text
    assert "--pack" in help_text


def test_duplicate_topic_stops_before_any_llm_calls(tmp_path: Path) -> None:
    runs_dir = tmp_path / "runs"
    profile = _profile_copy(tmp_path)
    client = FakeClient(drafts=[GOOD_DRAFT])
    loop = AgencyLoop(_config(tmp_path, profile_dir=profile), client, runs_dir)  # type: ignore[arg-type]

    state = loop.start(DUP_PROMPT, run_id="run_dup", as_of=AS_OF, force=False)

    assert state.status == "FAILED_DUPLICATE_TOPIC"
    assert client.calls == []
    assert state.memory is not None
    assert state.memory.duplicate_topic is not None
    assert state.memory.duplicate_topic.topic_id == "T1"
    reason = state.termination_reason or ""
    assert "T1" in reason
    assert "2026-03-31" in reason
    assert "5" in reason
    loaded = RunState.model_validate_json(
        (runs_dir / "run_dup" / "state.json").read_text(encoding="utf-8")
    )
    assert loaded.status == "FAILED_DUPLICATE_TOPIC"
    assert loaded.memory is not None
    assert loaded.memory.duplicate_topic is not None
    assert loaded.memory.duplicate_topic.topic_id == "T1"


def test_force_overrides_duplicate_topic_and_drafts(tmp_path: Path) -> None:
    runs_dir = tmp_path / "runs"
    profile = _profile_copy(tmp_path)
    client = FakeClient(drafts=[GOOD_DRAFT])
    loop = AgencyLoop(_config(tmp_path, profile_dir=profile), client, runs_dir)  # type: ignore[arg-type]

    state = loop.start(DUP_PROMPT, run_id="run_force", as_of=AS_OF, force=True)

    assert "drafter" in client.calls
    assert state.status != "FAILED_DUPLICATE_TOPIC"
    assert state.status in TERMINAL | {"PASSED_GATE"}
    assert state.memory is not None
    assert state.memory.duplicate_topic is not None
    assert state.memory.duplicate_topic.topic_id == "T1"


def test_cooldown_moment_excluded_from_allowed_moment_ids(tmp_path: Path) -> None:
    runs_dir = tmp_path / "runs"
    profile = _profile_copy(tmp_path)
    client = FakeClient(drafts=[GOOD_DRAFT])
    loop = AgencyLoop(_config(tmp_path, profile_dir=profile), client, runs_dir)  # type: ignore[arg-type]

    state = loop.start(COOLDOWN_PROMPT, run_id="run_cool", as_of=AS_OF, force=False)

    assert state.status != "FAILED_DUPLICATE_TOPIC"
    assert state.brief is not None
    assert state.memory is not None
    assert "M1" not in state.brief.allowed_moment_ids
    assert any(r.moment_id == "M1" for r in state.memory.moment_refusals)
    assert state.brief.allowed_moment_ids == [m.id for m in state.memory.moments]


def test_tier2_skipped_when_tier0_fails(tmp_path: Path) -> None:
    runs_dir = tmp_path / "runs"
    client = FakeClient(drafts=[BAD_DRAFT, BAD_DRAFT])
    loop = AgencyLoop(_config(tmp_path), client, runs_dir)  # type: ignore[arg-type]

    state = loop.start("tier0 fail short-circuit", run_id="run_t0")

    assert "gate_judge" not in client.calls
    assert "gate_tier1" not in client.calls
    assert state.status == "FAILED_CIRCUIT_BREAKER"
    assert state.attempts[0].gate.tier1 is None
    assert state.attempts[0].gate.tier2 is None


def test_tier2_skipped_when_tier1_fails(tmp_path: Path) -> None:
    runs_dir = tmp_path / "runs"
    client = FakeClient(drafts=[GOOD_DRAFT], tier1=_failing_tier1())
    loop = AgencyLoop(_config(tmp_path), client, runs_dir)  # type: ignore[arg-type]

    state = loop.start("tier1 fail", run_id="run_t1")

    assert "gate_tier1" in client.calls
    assert "gate_judge" not in client.calls
    assert state.status != "PASSED_GATE"
    assert state.attempts[-1].gate.tier1 is not None
    assert state.attempts[-1].gate.tier1.passed is False
    assert state.attempts[-1].gate.tier2 is None


def test_full_funnel_pass_sets_tier1_and_tier2_on_summary(tmp_path: Path) -> None:
    runs_dir = tmp_path / "runs"
    client = FakeClient(drafts=[GOOD_DRAFT])
    loop = AgencyLoop(_config(tmp_path), client, runs_dir)  # type: ignore[arg-type]

    state = loop.start("full funnel", run_id="run_full")

    assert state.status == "PASSED_GATE"
    assert "gate_tier1" in client.calls
    assert "gate_judge" in client.calls
    gate = state.attempts[-1].gate
    assert gate.tier1 is not None and gate.tier1.passed is True
    assert gate.tier2 is not None and gate.tier2.passed is True
    assert gate.passed is True


def _failing_verdict() -> JudgeVerdict:
    dims = [
        JudgeDimensionScore(
            dimension=d,  # type: ignore[arg-type]
            score=2,
            floor=3,
            passed_floor=False,
            rationale=f"{d} too weak",
        )
        for d in (
            "friend_test",
            "gate_zero_viewer_rule",
            "mechanical_loop",
            "named_artifact",
            "voice_fidelity",
            "hook_strength",
        )
    ]
    return JudgeVerdict(
        passed=False,
        total_score=12,
        ship_threshold=24,
        dimensions=dims,
        actionable_revisions=["rewrite the hook for a named viewer"],
        summary="below ship threshold",
    )


def test_circuit_breaker_ignores_empty_tier0_when_tier2_fails(tmp_path: Path) -> None:
    """Empty Tier 0 rule_id sets must not trip CB across Tier-2-only failures."""
    runs_dir = tmp_path / "runs"
    client = FakeClient(
        drafts=[GOOD_DRAFT, GOOD_DRAFT, GOOD_DRAFT],
        tier2=_failing_verdict(),
    )
    loop = AgencyLoop(_config(tmp_path, max_rounds=3), client, runs_dir)  # type: ignore[arg-type]

    state = loop.start("tier2 only fails", run_id="run_no_false_cb")

    assert state.status != "FAILED_CIRCUIT_BREAKER"
    assert state.status == "FAILED_MAX_ROUNDS"
    assert len(state.attempts) == 3
    assert all(a.gate.tier0.passed for a in state.attempts)
    assert all(a.gate.tier2 is not None and not a.gate.tier2.passed for a in state.attempts)
    assert len([c for c in client.calls if c == "drafter"]) == 3


def test_research_populates_sources_json_before_curate(tmp_path: Path, monkeypatch) -> None:
    from datetime import datetime, timezone

    from src.research import ResearchResult
    from src.schemas import SourceRecord

    runs_dir = tmp_path / "runs"
    now = datetime.now(timezone.utc)
    record = SourceRecord(
        url="https://example.com/real",
        title="Real",
        fetched_at=now,
        content_sha256="abc123",
        excerpt="easy walks help recovery",
    )
    brief = _brief(
        sources=[
            SourceItem(
                id="S1",
                url=record.url,
                title=record.title,
                verified_facts=["easy walks help recovery"],
                raw_excerpt=record.excerpt,
                content_sha256=record.content_sha256,
                fetched_at=record.fetched_at,
            )
        ]
    )

    def fake_run_research(**kwargs: object) -> ResearchResult:
        run_dir = kwargs["run_dir"]  # type: ignore[index]
        research_dir = Path(run_dir) / "research"  # type: ignore[arg-type]
        research_dir.mkdir(parents=True, exist_ok=True)
        (research_dir / "sources.json").write_text(
            record.model_dump_json(), encoding="utf-8"
        )
        return ResearchResult(records=[record], cache_hits=0, fetch_errors=[])

    monkeypatch.setattr("src.loop.run_research", fake_run_research)
    client = FakeClient(brief=brief, drafts=[GOOD_DRAFT])
    loop = AgencyLoop(_config(tmp_path), client, runs_dir)  # type: ignore[arg-type]

    state = loop.start("research topic", run_id="run_research", urls=["https://example.com/real"])

    assert state.status == "PASSED_GATE"
    assert (runs_dir / "run_research" / "research" / "sources.json").exists()
    assert "curator" in client.calls


def test_invented_source_fails_before_drafting(tmp_path: Path, monkeypatch) -> None:
    from datetime import datetime, timezone

    from src.research import ResearchResult
    from src.schemas import SourceRecord

    runs_dir = tmp_path / "runs"
    now = datetime.now(timezone.utc)
    real = SourceRecord(
        url="https://example.com/real",
        title="Real",
        fetched_at=now,
        content_sha256="realhash",
        excerpt="real excerpt",
    )
    invented = _brief(
        sources=[
            SourceItem(
                id="S1",
                url="https://example.com/fake",
                title="Fake",
                verified_facts=["99%"],
                raw_excerpt="invented",
                content_sha256="fakehash",
            )
        ]
    )

    def fake_run_research(**kwargs: object) -> ResearchResult:
        return ResearchResult(records=[real], cache_hits=0, fetch_errors=[])

    monkeypatch.setattr("src.loop.run_research", fake_run_research)

    class InventingClient(FakeClient):
        def complete(self, role: str, messages: list[dict[str, Any]], **kwargs: Any) -> ModelResponse:
            self.calls.append(role)
            if role == "curator":
                return _response(
                    invented.model_dump_json(),
                    role="curator",
                    parsed=invented,
                )
            raise AssertionError(f"unexpected role after invented sources: {role}")

    client = InventingClient()
    loop = AgencyLoop(_config(tmp_path), client, runs_dir)  # type: ignore[arg-type]
    state = loop.start("invented", run_id="run_invented", urls=["https://example.com/real"])

    assert state.status == "FAILED_INTERNAL"
    assert state.termination_reason is not None
    assert "invented" in state.termination_reason or "unfetched" in state.termination_reason
    assert "drafter" not in client.calls
    assert client.calls.count("curator") == 2  # initial + one retry


class RetryThenValidClient(FakeClient):
    def __init__(self, *, bad: ContentBrief, good: ContentBrief, **kwargs: Any) -> None:
        super().__init__(brief=bad, **kwargs)
        self._bad = bad
        self._good = good
        self._curator_n = 0

    def complete(self, role: str, messages: list[dict[str, Any]], **kwargs: Any) -> ModelResponse:
        self.calls.append(role)
        if role == "curator":
            self._curator_n += 1
            brief = self._bad if self._curator_n == 1 else self._good
            return _response(brief.model_dump_json(), role="curator", parsed=brief)
        if role == "gate_tier1":
            return _response(self.tier1.model_dump_json(), role="gate_tier1", parsed=self.tier1)
        if role == "gate_judge":
            return _response(self.tier2.model_dump_json(), role="gate_judge", parsed=self.tier2)
        draft = self.drafts[min(self._draft_i, len(self.drafts) - 1)]
        self._draft_i += 1
        return _response(draft, role="drafter")


def test_curator_retry_then_accepts_valid_subset(tmp_path: Path, monkeypatch) -> None:
    from datetime import datetime, timezone

    from src.research import ResearchResult
    from src.schemas import SourceRecord

    runs_dir = tmp_path / "runs"
    now = datetime.now(timezone.utc)
    real = SourceRecord(
        url="https://example.com/real",
        title="Real",
        fetched_at=now,
        content_sha256="realhash",
        excerpt="real excerpt",
    )
    bad = _brief(
        sources=[
            SourceItem(
                id="S1",
                url="https://example.com/fake",
                title="Fake",
                verified_facts=["x"],
                raw_excerpt="x",
                content_sha256="nope",
            )
        ]
    )
    good = _brief(
        sources=[
            SourceItem(
                id="S1",
                url=real.url,
                title=real.title,
                verified_facts=["real excerpt"],
                raw_excerpt=real.excerpt,
                content_sha256=real.content_sha256,
            )
        ]
    )

    monkeypatch.setattr(
        "src.loop.run_research",
        lambda **kwargs: ResearchResult(records=[real], cache_hits=1, fetch_errors=[]),
    )
    client = RetryThenValidClient(bad=bad, good=good, drafts=[GOOD_DRAFT])
    loop = AgencyLoop(_config(tmp_path), client, runs_dir)  # type: ignore[arg-type]
    state = loop.start("retry ok", run_id="run_retry", urls=["https://example.com/real"])

    assert state.status == "PASSED_GATE"
    assert client.calls.count("curator") == 2
    assert "drafter" in client.calls
