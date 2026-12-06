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
        profile="brand-a",
    )
    _seed_feedback(
        runs,
        "fit2",
        verdict="rejected",
        rationale="still bad",
        failure_tags=["voice_fidelity"],
        profile="brand-a",
    )
    _seed_feedback(
        runs,
        "builds1",
        verdict="rejected",
        rationale="other",
        failure_tags=["voice_fidelity"],
        profile="brand-b",
    )

    summary = summarize_feedback(runs, profile="brand-a", min_count=2)
    assert summary.profile_filter == "brand-a"
    assert summary.feedback_files_found == 2
    assert summary.verdict_counts.rejected == 2
    assert len(summary.proposals) == 1
    assert summary.proposals[0].failure_tag == "voice_fidelity"


def test_profile_matches_exact_only(tmp_path: Path) -> None:
    assert _profile_matches("private", "private") is True
    assert _profile_matches("brand-a", "brand-a") is True
    assert _profile_matches("brand-a", "brand-b") is False
    assert _profile_matches("private", "brand-a") is False
    assert _profile_matches(None, "brand-a") is False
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
        "a1",
        verdict="rejected",
        rationale="voice",
        failure_tags=["voice_fidelity"],
        profile="brand-a",
    )
    _seed_feedback(
        runs,
        "b1",
        verdict="rejected",
        rationale="other",
        failure_tags=["hook_weak"],
        profile="brand-b",
    )

    as_a = summarize_feedback(runs, profile="brand-a", min_count=99)
    assert as_a.feedback_files_found == 1
    assert as_a.verdict_counts.rejected == 1

    as_private = summarize_feedback(runs, profile="private", min_count=99)
    assert as_private.feedback_files_found == 1
    assert as_private.verdict_counts.approved == 1

    as_b = summarize_feedback(runs, profile="brand-b", min_count=99)
    assert as_b.feedback_files_found == 1
    assert as_b.verdict_counts.rejected == 1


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


def _private_brand_profile(tmp_path: Path) -> Path:
    """Minimal private profile with brand + gatekeeper for apply tests."""
    private = tmp_path / "private-agency"
    profile = private / "profiles" / "acme-fit"
    rules = profile / "rules"
    rules.mkdir(parents=True)
    shutil.copy(SAMPLE / "rules" / "brand.md", rules / "brand.md")
    shutil.copy(SAMPLE / "rules" / "gatekeeper.md", rules / "gatekeeper.md")
    (profile / "state").mkdir()
    (profile / "state" / "moments.json").write_text("[]\n", encoding="utf-8")
    (profile / "state" / "topics.json").write_text("[]\n", encoding="utf-8")
    (profile / "state" / "hooks.json").write_text("[]\n", encoding="utf-8")
    (rules / "formats").mkdir()
    (rules / "formats" / "walking_reel.md").write_text("# format\n", encoding="utf-8")
    (profile / "profile.yaml").write_text("slug: acme-fit\n", encoding="utf-8")
    return private


def test_write_proposals_persists_versioned_files_under_private_dir(
    tmp_path: Path,
) -> None:
    from src.feedback import summarize_feedback, write_proposals

    runs = tmp_path / "runs"
    private = _private_brand_profile(tmp_path)
    _seed_feedback(
        runs,
        "w1",
        verdict="rejected",
        rationale="hype",
        failure_tags=["voice_fidelity"],
        profile="acme-fit",
    )
    _seed_feedback(
        runs,
        "w2",
        verdict="rejected",
        rationale="hype again",
        failure_tags=["voice_fidelity"],
        profile="acme-fit",
    )
    summary = summarize_feedback(runs, profile="acme-fit", min_count=2)
    stored = write_proposals(summary, private_dir=private, profile="acme-fit")
    assert len(stored) == 1
    prop = stored[0]
    assert prop.status == "pending"
    assert prop.profile == "acme-fit"
    assert prop.failure_tag == "voice_fidelity"
    assert prop.target == "brand.md"
    path = private / "feedback-proposals" / f"{prop.proposal_id}.json"
    assert path.is_file()
    # summarize alone must not mutate brand
    brand = private / "profiles" / "acme-fit" / "rules" / "brand.md"
    before = brand.read_text(encoding="utf-8")
    assert "Add brand voice guidance" not in before


def test_apply_proposal_appends_with_backup_and_requires_explicit_confirm(
    tmp_path: Path,
) -> None:
    from src.feedback import apply_proposal, summarize_feedback, write_proposals

    runs = tmp_path / "runs"
    private = _private_brand_profile(tmp_path)
    brand = private / "profiles" / "acme-fit" / "rules" / "brand.md"
    before = brand.read_text(encoding="utf-8")
    _seed_feedback(
        runs,
        "a1",
        verdict="rejected",
        rationale="sounded like a brochure",
        failure_tags=["voice_fidelity"],
        profile="acme-fit",
    )
    _seed_feedback(
        runs,
        "a2",
        verdict="rejected",
        rationale="brochure again",
        failure_tags=["voice_fidelity"],
        profile="acme-fit",
    )
    summary = summarize_feedback(runs, profile="acme-fit", min_count=2)
    stored = write_proposals(summary, private_dir=private, profile="acme-fit")
    proposal_id = stored[0].proposal_id

    with pytest.raises(ValueError, match="confirm"):
        apply_proposal(
            proposal_id,
            private_dir=private,
            repo_root=tmp_path / "repo",
            confirm=False,
        )
    assert brand.read_text(encoding="utf-8") == before

    result = apply_proposal(
        proposal_id,
        private_dir=private,
        repo_root=tmp_path / "repo",
        confirm=True,
    )
    assert result.status == "applied"
    after = brand.read_text(encoding="utf-8")
    assert after != before
    assert stored[0].suggested_addition in after
    assert result.backup_path is not None
    assert Path(result.backup_path).is_file()
    assert Path(result.backup_path).read_text(encoding="utf-8") == before
    # Proposal record marked applied
    from src.feedback import load_stored_proposal

    reloaded = load_stored_proposal(private, proposal_id)
    assert reloaded.status == "applied"


def test_apply_refuses_sample_profile_and_tier0(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.feedback import apply_proposal, write_proposals
    from src.schemas import RuleProposal, StoredProposal

    private = _private_brand_profile(tmp_path)
    proposals_dir = private / "feedback-proposals"
    proposals_dir.mkdir(parents=True)

    sample_prop = StoredProposal(
        proposal_id="2026-sample-voice",
        created_at=WHEN,
        status="pending",
        profile="sample",
        failure_tag="voice_fidelity",
        occurrences=2,
        target="brand.md",
        suggested_addition="never mutate sample",
        sample_rationales=["x"],
        sample_run_ids=["r1"],
    )
    (proposals_dir / f"{sample_prop.proposal_id}.json").write_text(
        sample_prop.model_dump_json(), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="sample"):
        apply_proposal(
            sample_prop.proposal_id,
            private_dir=private,
            repo_root=REPO,
            confirm=True,
        )

    tier0 = StoredProposal(
        proposal_id="2026-tier0-word",
        created_at=WHEN,
        status="pending",
        profile="acme-fit",
        failure_tag="word_band",
        occurrences=2,
        target="tier0",
        suggested_addition="edit gate_deterministic.py manually",
        sample_rationales=["x"],
        sample_run_ids=["r1"],
    )
    (proposals_dir / f"{tier0.proposal_id}.json").write_text(
        tier0.model_dump_json(), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="tier0"):
        apply_proposal(
            tier0.proposal_id,
            private_dir=private,
            repo_root=REPO,
            confirm=True,
        )


def test_cli_feedback_write_and_apply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runs = tmp_path / "runs"
    private = _private_brand_profile(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    shutil.copy(REPO / "config.yaml", repo / "config.yaml")
    _seed_feedback(
        runs,
        "c1",
        verdict="rejected",
        rationale="off voice",
        failure_tags=["voice_fidelity"],
        profile="acme-fit",
    )
    _seed_feedback(
        runs,
        "c2",
        verdict="rejected",
        rationale="off again",
        failure_tags=["voice_fidelity"],
        profile="acme-fit",
    )
    monkeypatch.setattr("src.cli._repo_root", lambda: repo)
    monkeypatch.setenv("AGENCY_PRIVATE_DIR", str(private))

    runner = CliRunner()
    written = runner.invoke(
        app,
        [
            "feedback",
            "summary",
            "--runs-dir",
            str(runs),
            "--profile",
            "acme-fit",
            "--min-count",
            "2",
            "--write-proposals",
        ],
    )
    out = (written.stdout or "") + (written.stderr or "")
    assert written.exit_code == 0, out
    assert "wrote" in out.lower() or "proposal" in out.lower()
    props = list((private / "feedback-proposals").glob("*.json"))
    assert len(props) == 1
    proposal_id = props[0].stem

    brand = private / "profiles" / "acme-fit" / "rules" / "brand.md"
    before = brand.read_text(encoding="utf-8")
    applied = runner.invoke(
        app,
        ["feedback", "apply", proposal_id, "--yes"],
    )
    blob = (applied.stdout or "") + (applied.stderr or "")
    assert applied.exit_code == 0, blob
    assert brand.read_text(encoding="utf-8") != before
