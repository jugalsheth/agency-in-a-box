from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from typer.testing import CliRunner

from src.cli import app
from src.publish_check import content_sha256, load_approval_manifest
from src.review import apply_review
from src.schemas import HumanFeedback, RunState

WHEN = datetime(2026, 12, 4, 18, 0, tzinfo=timezone.utc)
SHA = "a" * 40


def _seed(runs: Path, run_id: str, draft: str, *, status: str = "PASSED_GATE") -> None:
    now = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
    state = RunState(
        run_id=run_id,
        profile="sample",
        status=status,  # type: ignore[arg-type]
        created_at=now,
        updated_at=now,
        raw_prompt="why easy walks",
        final_draft=draft,
    )
    run_dir = runs / run_id
    run_dir.mkdir(parents=True)
    (run_dir / "state.json").write_text(state.model_dump_json(), encoding="utf-8")


def _review(runs: Path, run_id: str, **kwargs: object) -> HumanFeedback:
    payload: dict[str, object] = {
        "action": "approve",
        "rationale": "ship it",
        "runs_dir": runs,
        "edited_text": None,
        "failure_tags": None,
        "rule_commit_sha": SHA,
        "reviewed_at": WHEN,
    }
    payload.update(kwargs)
    return apply_review(run_id, **payload)  # type: ignore[arg-type]


def test_approve_writes_feedback_manifest_and_approved_state(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    draft = "alpha beta"
    _seed(runs, "run_ok", draft)
    feedback = _review(runs, "run_ok")
    assert isinstance(feedback, HumanFeedback)
    assert feedback.verdict == "approved"
    assert feedback.unified_diff == ""
    assert feedback.failure_tags == []
    assert feedback.rationale == "ship it"
    state = RunState.model_validate_json(
        (runs / "run_ok" / "state.json").read_text(encoding="utf-8")
    )
    assert state.status == "APPROVED"
    assert state.updated_at == WHEN
    manifest = load_approval_manifest("run_ok", runs_dir=runs)
    assert manifest.normalized_sha256 == content_sha256(draft)
    assert manifest.rule_commit_sha == SHA


def test_edit_writes_unified_diff_and_hashes_edited_text(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    original = "alpha beta"
    edited = "alpha gamma"
    _seed(runs, "run_edit", original)
    feedback = _review(
        runs,
        "run_edit",
        action="edit",
        rationale="tightened the line",
        edited_text=edited,
    )
    assert feedback.verdict == "approved_with_edits"
    assert "beta" in feedback.unified_diff
    assert "gamma" in feedback.unified_diff
    assert any(line.startswith("-") for line in feedback.unified_diff.splitlines())
    assert any(line.startswith("+") for line in feedback.unified_diff.splitlines())
    state = RunState.model_validate_json(
        (runs / "run_edit" / "state.json").read_text(encoding="utf-8")
    )
    assert state.status == "APPROVED"
    assert state.final_draft == edited
    manifest = load_approval_manifest("run_edit", runs_dir=runs)
    assert manifest.normalized_sha256 == content_sha256(edited)
    assert manifest.normalized_sha256 != content_sha256(original)

    _seed(runs, "run_noop", original)
    with pytest.raises(ValueError):
        _review(runs, "run_noop", action="edit", edited_text=original)


def test_reject_records_failure_tags_and_skips_manifest(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    _seed(runs, "run_no", "alpha beta")
    feedback = _review(
        runs,
        "run_no",
        action="reject",
        rationale="too hype",
        failure_tags=["voice_fidelity"],
    )
    assert feedback.verdict == "rejected"
    assert feedback.failure_tags == ["voice_fidelity"]
    assert feedback.rationale == "too hype"
    state = RunState.model_validate_json(
        (runs / "run_no" / "state.json").read_text(encoding="utf-8")
    )
    assert state.status == "REJECTED"
    assert not (runs / "run_no" / "approval_manifest.json").exists()


def test_reject_requires_tags_and_rationale(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    _seed(runs, "run_tags", "alpha beta")
    with pytest.raises(ValueError):
        _review(runs, "run_tags", action="reject", rationale="nope", failure_tags=[])
    with pytest.raises(ValueError):
        _review(runs, "run_tags", action="reject", rationale="   ", failure_tags=["voice_fidelity"])
    with pytest.raises(ValueError):
        _review(runs, "run_tags", action="approve", rationale="  ")
    assert not (runs / "run_tags" / "human_feedback.json").exists()


def test_review_refuses_run_that_has_not_passed_gate(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    _seed(runs, "run_draft", "alpha beta", status="DRAFTING")
    before = sorted(p.name for p in (runs / "run_draft").iterdir())
    with pytest.raises(ValueError):
        _review(runs, "run_draft")
    after = sorted(p.name for p in (runs / "run_draft").iterdir())
    assert after == before
    assert "human_feedback.json" not in after
    assert "approval_manifest.json" not in after


def test_cli_review_approve_then_verify_hash_rejects_one_word_edit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_id = "run_cli"
    draft = "alpha beta"
    _seed(tmp_path / "runs", run_id, draft)
    monkeypatch.setattr("src.cli._repo_root", lambda: tmp_path)
    monkeypatch.setattr("src.cli.current_rule_commit_sha", lambda root: "c" * 40)

    runner = CliRunner()
    reviewed = runner.invoke(app, ["review", run_id], input="approve\nship it\n")
    assert reviewed.exit_code == 0, reviewed.stdout + reviewed.stderr

    approved = tmp_path / "approved.txt"
    approved.write_text(draft, encoding="utf-8")
    ok = runner.invoke(app, ["verify-hash", run_id, str(approved)])
    assert ok.exit_code == 0, ok.stdout + ok.stderr

    edited = tmp_path / "edited.txt"
    edited.write_text("alpha gamma", encoding="utf-8")
    bad = runner.invoke(app, ["verify-hash", run_id, str(edited)])
    blob = (bad.stdout or "") + (bad.stderr or "")
    assert bad.exit_code == 1
    assert "mismatch" in blob.lower()
