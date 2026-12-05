from __future__ import annotations

from datetime import datetime, timezone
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
    RunState,
    SourceItem,
    Tier0Result,
    Tier0Violation,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PROFILE = REPO_ROOT / "examples" / "sample-creator"
GOOD_DRAFT = (REPO_ROOT / "evals" / "fixtures" / "draft_good_walking_reel.txt").read_text(
    encoding="utf-8"
)
BAD_DRAFT = (REPO_ROOT / "evals" / "fixtures" / "draft_word_band_over.txt").read_text(
    encoding="utf-8"
)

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


def _config(tmp_path: Path, *, max_usd: float = 0.25, max_rounds: int = 3) -> AppConfig:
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
        profile_dir=SAMPLE_PROFILE,
        config_path=tmp_path / "config.yaml",
    )


def _brief() -> ContentBrief:
    return ContentBrief(
        topic="zone 2 walks",
        format_type="walking_reel",
        angle="keep it simple",
        target_word_min=80,
        target_word_max=140,
        sources=[
            SourceItem(
                id="S1",
                url="https://example.com",
                title="T",
                verified_facts=["easy walks help"],
                raw_excerpt="easy aerobic walks",
            )
        ],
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


class FakeClient:
    def __init__(
        self,
        *,
        brief: ContentBrief | None = None,
        drafts: list[str] | None = None,
    ) -> None:
        self.brief = brief or _brief()
        self.drafts = list(drafts or [GOOD_DRAFT])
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
    runner = CliRunner()
    result = runner.invoke(app, ["run", "--help"])
    assert result.exit_code == 0
    help_text = result.stdout
    assert "--brief" in help_text
    assert "--resume" in help_text
    assert "--replay-from" in help_text
    assert "--profile" in help_text
