from __future__ import annotations

import shutil
from datetime import datetime, timezone
from pathlib import Path

import pytest
from typer.testing import CliRunner

from src.cli import app
from src.feedback import _profile_matches, resolve_proposal_target, summarize_feedback
from src.schemas import HumanFeedback, RunState

WHEN = datetime(2026, 12, 4, 18, 0, tzinfo=timezone.utc)
REPO = Path(__file__).resolve().parents[1]
SAMPLE = REPO / "examples" / "sample-creator"


def _seed_state(
    runs: Path,
    run_id: str,
    *,
    profile: str = "sample",
) -> None:
    now = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
    state = RunState(
        run_id=run_id,
        profile=profile,
        status="REJECTED",
        created_at=now,
        updated_at=now,
        raw_prompt="brief",
    )
    run_dir = runs / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "state.json").write_text(state.model_dump_json(), encoding="utf-8")


def _seed_feedback(
    runs: Path,
    run_id: str,
    *,
    verdict: str,
    rationale: str,
    failure_tags: list[str] | None = None,
    unified_diff: str = "",
    profile: str = "sample",
) -> None:
    _seed_state(runs, run_id, profile=profile)
    fb = HumanFeedback(
        run_id=run_id,
        verdict=verdict,  # type: ignore[arg-type]
        failure_tags=failure_tags or [],
        rationale=rationale,
        unified_diff=unified_diff,
        reviewed_at=WHEN,
    )
    (runs / run_id / "human_feedback.json").write_text(
        fb.model_dump_json(), encoding="utf-8"
    )


def test_verdict_counts(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    _seed_feedback(runs, "r1", verdict="approved", rationale="ship")
    _seed_feedback(
        runs, "r2", verdict="approved_with_edits", rationale="tighten", unified_diff="@@"
    )
    _seed_feedback(
        runs, "r3", verdict="rejected", rationale="hype", failure_tags=["voice_fidelity"]
    )
    _seed_feedback(
        runs, "r4", verdict="rejected", rationale="weak hook", failure_tags=["hook_weak"]
    )

    summary = summarize_feedback(runs)
    assert summary.verdict_counts.approved == 1
    assert summary.verdict_counts.approved_with_edits == 1
    assert summary.verdict_counts.rejected == 2
    assert summary.feedback_files_found == 4
    assert summary.runs_scanned == 4


def test_failure_tag_aggregation_ranked(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    _seed_feedback(
        runs, "a", verdict="rejected", rationale="voice off", failure_tags=["voice_fidelity"]
    )
    _seed_feedback(
        runs,
        "b",
        verdict="rejected",
        rationale="voice again",
        failure_tags=["voice_fidelity", "hook_weak"],
    )
    _seed_feedback(
        runs, "c", verdict="rejected", rationale="hook", failure_tags=["hook_weak"]
    )
    _seed_feedback(
        runs, "d", verdict="rejected", rationale="voice 3", failure_tags=["voice_fidelity"]
    )

    summary = summarize_feedback(runs, min_count=99)
    tags = [(t.tag, t.count) for t in summary.failure_tag_counts]
    assert tags[0] == ("voice_fidelity", 3)
    assert tags[1] == ("hook_weak", 2)


def test_profile_filter_uses_state_json(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    _seed_feedback(
        runs,
        "fit1",
        verdict="rejected",
        rationale="bad voice",
        failure_tags=["voice_fidelity"],
        profile="jugal-fit",
    )
    _seed_feedback(
        runs,
        "fit2",
        verdict="rejected",
        rationale="still bad",
        failure_tags=["voice_fidelity"],
        profile="jugal-fit",
    )
    _seed_feedback(
        runs,
        "builds1",
        verdict="rejected",
        rationale="other",
        failure_tags=["voice_fidelity"],
        profile="jugal-builds",
    )

    summary = summarize_feedback(runs, profile="jugal-fit", min_count=2)
    assert summary.profile_filter == "jugal-fit"
    assert summary.feedback_files_found == 2
    assert summary.verdict_counts.rejected == 2
    assert len(summary.proposals) == 1
    assert summary.proposals[0].failure_tag == "voice_fidelity"


def test_profile_matches_aliases_private_and_jugal_fit(tmp_path: Path) -> None:
    assert _profile_matches("private", "jugal-fit") is True
    assert _profile_matches("jugal-fit", "private") is True
    assert _profile_matches("private", "private") is True
    assert _profile_matches("jugal-builds", "jugal-fit") is False
    assert _profile_matches(None, "jugal-fit") is False
    assert _profile_matches("private", None) is True

    runs = tmp_path / "runs"
    _seed_feedback(
        runs,
        "priv1",
        verdict="approved",
        rationale="ship",
        profile="private",
    )
    _seed_feedback(
        runs,
        "fit1",
        verdict="rejected",
        rationale="voice",
        failure_tags=["voice_fidelity"],
        profile="jugal-fit",
    )
    _seed_feedback(
        runs,
        "builds1",
        verdict="rejected",
        rationale="other",
        failure_tags=["hook_weak"],
        profile="jugal-builds",
    )

    as_fit = summarize_feedback(runs, profile="jugal-fit", min_count=99)
    assert as_fit.feedback_files_found == 2
    assert as_fit.verdict_counts.approved == 1
    assert as_fit.verdict_counts.rejected == 1

    as_private = summarize_feedback(runs, profile="private", min_count=99)
    assert as_private.feedback_files_found == 2

    as_builds = summarize_feedback(runs, profile="jugal-builds", min_count=99)
    assert as_builds.feedback_files_found == 1
    assert as_builds.verdict_counts.rejected == 1


def test_proposal_emitted_at_min_count(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    _seed_feedback(
        runs, "p1", verdict="rejected", rationale="weak", failure_tags=["hook_weak"]
    )
    _seed_feedback(
        runs, "p2", verdict="rejected", rationale="still weak", failure_tags=["hook_weak"]
    )

    at_two = summarize_feedback(runs, min_count=2)
    assert any(p.failure_tag == "hook_weak" for p in at_two.proposals)

    at_three = summarize_feedback(runs, min_count=3)
    assert not any(p.failure_tag == "hook_weak" for p in at_three.proposals)


def test_proposal_target_mapping() -> None:
    assert resolve_proposal_target("voice_fidelity") == "brand.md"
    assert resolve_proposal_target("word_band") == "tier0"
    assert resolve_proposal_target("WORD_BAND") == "tier0"
    assert resolve_proposal_target("hook_weak") == "gatekeeper.md"


def test_no_automatic_rule_mutation(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    rules = tmp_path / "rules"
    rules.mkdir()
    brand_src = SAMPLE / "rules" / "brand.md"
    gate_src = SAMPLE / "rules" / "gatekeeper.md"
    brand = rules / "brand.md"
    gate = rules / "gatekeeper.md"
    shutil.copy(brand_src, brand)
    shutil.copy(gate_src, gate)
    before_brand = brand.read_bytes()
    before_gate = gate.read_bytes()

    _seed_feedback(
        runs, "m1", verdict="rejected", rationale="hype", failure_tags=["voice_fidelity"]
    )
    _seed_feedback(
        runs, "m2", verdict="rejected", rationale="hype again", failure_tags=["voice_fidelity"]
    )

    summarize_feedback(runs, min_count=2)

    assert brand.read_bytes() == before_brand
    assert gate.read_bytes() == before_gate


def test_cli_feedback_summary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runs = tmp_path / "runs"
    _seed_feedback(
        runs, "cli1", verdict="rejected", rationale="not my voice", failure_tags=["voice_fidelity"]
    )
    _seed_feedback(
        runs, "cli2", verdict="rejected", rationale="still off", failure_tags=["voice_fidelity"]
    )
    monkeypatch.setattr("src.cli._repo_root", lambda: tmp_path)

    runner = CliRunner()
    result = runner.invoke(
        app,
        ["feedback", "summary", "--runs-dir", str(runs), "--min-count", "2"],
    )
    blob = (result.stdout or "") + (result.stderr or "")
    assert result.exit_code == 0, blob
    assert "voice_fidelity" in blob
    assert "brand.md" in blob
