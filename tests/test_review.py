from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

import pytest
from typer.testing import CliRunner

from src.cli import _prompt_review, app
from src.publish_check import content_sha256, load_approval_manifest
from src.review import apply_review
from src.schemas import ContentBrief, HumanFeedback, RunState, SourceItem

WHEN = datetime(2026, 12, 4, 18, 0, tzinfo=timezone.utc)
SHA = "a" * 40
REPO = Path(__file__).resolve().parents[1]
SAMPLE = REPO / "examples" / "sample-creator"


def _brief(*, allowed: list[str] | None = None, topic: str = "Cold plunge after Zone 2") -> ContentBrief:
    return ContentBrief(
        topic=topic,
        format_type="walking_reel",
        angle="recovery",
        target_word_min=80,
        target_word_max=140,
        sources=[
            SourceItem(
                id="S1",
                url="https://example.com",
                title="T",
                verified_facts=["f"],
                raw_excerpt="e",
            )
        ],
        allowed_moment_ids=allowed or ["M2"],
    )


def _seed(
    runs: Path,
    run_id: str,
    draft: str,
    *,
    status: str = "PASSED_GATE",
    brief: ContentBrief | None = None,
    profile: str = "sample",
) -> None:
    now = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
    state = RunState(
        run_id=run_id,
        profile=profile,
        status=status,  # type: ignore[arg-type]
        created_at=now,
        updated_at=now,
        raw_prompt="why easy walks",
        brief=brief,
        final_draft=draft,
    )
    run_dir = runs / run_id
    run_dir.mkdir(parents=True)
    (run_dir / "state.json").write_text(state.model_dump_json(), encoding="utf-8")


def _profile(tmp_path: Path) -> Path:
    dest = tmp_path / "sample-creator"
    shutil.copytree(SAMPLE, dest)
    return dest


def _review(runs: Path, run_id: str, *, profile_dir: Path, **kwargs: object) -> HumanFeedback:
    payload: dict[str, object] = {
        "action": "approve",
        "rationale": "ship it",
        "runs_dir": runs,
        "edited_text": None,
        "failure_tags": None,
        "rule_commit_sha": SHA,
        "reviewed_at": WHEN,
        "profile_dir": profile_dir,
    }
    payload.update(kwargs)
    payload["profile_dir"] = profile_dir
    return apply_review(run_id, **payload)  # type: ignore[arg-type]


def test_approve_writes_feedback_manifest_and_approved_state(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    profile = _profile(tmp_path)
    draft = "alpha beta"
    _seed(runs, "run_ok", draft)
    feedback = _review(runs, "run_ok", profile_dir=profile)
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
    profile = _profile(tmp_path)
    original = "alpha beta"
    edited = "alpha gamma"
    _seed(runs, "run_edit", original)
    feedback = _review(
        runs,
        "run_edit",
        profile_dir=profile,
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
        _review(runs, "run_noop", profile_dir=profile, action="edit", edited_text=original)


def test_reject_records_failure_tags_and_skips_manifest(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    profile = _profile(tmp_path)
    _seed(runs, "run_no", "alpha beta")
    feedback = _review(
        runs,
        "run_no",
        profile_dir=profile,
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
    profile = _profile(tmp_path)
    _seed(runs, "run_tags", "alpha beta")
    with pytest.raises(ValueError):
        _review(
            runs, "run_tags", profile_dir=profile, action="reject", rationale="nope", failure_tags=[]
        )
    with pytest.raises(ValueError):
        _review(
            runs,
            "run_tags",
            profile_dir=profile,
            action="reject",
            rationale="   ",
            failure_tags=["voice_fidelity"],
        )
    with pytest.raises(ValueError):
        _review(runs, "run_tags", profile_dir=profile, action="approve", rationale="  ")
    assert not (runs / "run_tags" / "human_feedback.json").exists()


def test_review_refuses_run_that_has_not_passed_gate(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    profile = _profile(tmp_path)
    _seed(runs, "run_draft", "alpha beta", status="DRAFTING")
    before = sorted(p.name for p in (runs / "run_draft").iterdir())
    with pytest.raises(ValueError):
        _review(runs, "run_draft", profile_dir=profile)
    after = sorted(p.name for p in (runs / "run_draft").iterdir())
    assert after == before
    assert "human_feedback.json" not in after
    assert "approval_manifest.json" not in after


def test_cli_review_approve_then_verify_hash_rejects_one_word_edit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_id = "run_cli"
    draft = "alpha beta"
    profile = _profile(tmp_path)
    _seed(tmp_path / "runs", run_id, draft, brief=_brief())
    monkeypatch.setattr("src.cli._repo_root", lambda: tmp_path)
    monkeypatch.setattr("src.cli.current_rule_commit_sha", lambda root: "c" * 40)
    cfg = type("Cfg", (), {"profile_dir": profile, "profile": "sample"})()
    monkeypatch.setattr("src.cli.load_config", lambda **kwargs: cfg)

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


def test_approve_writes_memory_on_tmp_profile_not_repo(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    profile = _profile(tmp_path)
    before_moments = json.loads((SAMPLE / "state" / "moments.json").read_text())
    before_topics = json.loads((SAMPLE / "state" / "topics.json").read_text())
    draft = "alpha beta"
    _seed(runs, "run_mem_ok", draft, brief=_brief(allowed=["M2"]), profile="private")

    _review(runs, "run_mem_ok", profile_dir=profile)

    moments = json.loads((profile / "state" / "moments.json").read_text())
    topics = json.loads((profile / "state" / "topics.json").read_text())
    m2 = next(m for m in moments if m["id"] == "M2")
    assert m2["use_count"] == 1
    assert m2["last_used_at"] == "2026-12-04"
    assert topics[-1]["topic"] == "Cold plunge after Zone 2"
    assert topics[-1]["run_id"] == "run_mem_ok"
    assert json.loads((SAMPLE / "state" / "moments.json").read_text()) == before_moments
    assert json.loads((SAMPLE / "state" / "topics.json").read_text()) == before_topics


def test_approve_sample_skips_memory_and_leaves_state_untouched(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    profile = _profile(tmp_path)
    before_m = (profile / "state" / "moments.json").read_bytes()
    before_t = (profile / "state" / "topics.json").read_bytes()
    repo_m = (SAMPLE / "state" / "moments.json").read_bytes()
    repo_t = (SAMPLE / "state" / "topics.json").read_bytes()
    draft = "alpha beta"
    _seed(runs, "run_sample", draft, brief=_brief(allowed=["M2"]), profile="sample")

    feedback = _review(runs, "run_sample", profile_dir=profile)

    assert (profile / "state" / "moments.json").read_bytes() == before_m
    assert (profile / "state" / "topics.json").read_bytes() == before_t
    assert (SAMPLE / "state" / "moments.json").read_bytes() == repo_m
    assert (SAMPLE / "state" / "topics.json").read_bytes() == repo_t
    assert feedback.verdict == "approved"
    assert (runs / "run_sample" / "human_feedback.json").exists()
    manifest = load_approval_manifest("run_sample", runs_dir=runs)
    assert manifest.normalized_sha256 == content_sha256(draft)
    state = RunState.model_validate_json(
        (runs / "run_sample" / "state.json").read_text(encoding="utf-8")
    )
    assert state.status == "APPROVED"


def test_explicit_profile_arg_skips_memory_even_if_state_profile_differs(
    tmp_path: Path,
) -> None:
    runs = tmp_path / "runs"
    profile = _profile(tmp_path)
    before = (profile / "state" / "moments.json").read_bytes()
    _seed(runs, "run_arg", "alpha beta", brief=_brief(allowed=["M2"]), profile="acme")

    _review(runs, "run_arg", profile_dir=profile, profile="sample")

    assert (profile / "state" / "moments.json").read_bytes() == before


def test_edit_also_records_approval_memory(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    profile = _profile(tmp_path)
    _seed(runs, "run_mem_edit", "alpha beta", brief=_brief(allowed=["M2"]), profile="private")

    _review(
        runs,
        "run_mem_edit",
        action="edit",
        rationale="tightened",
        edited_text="alpha gamma",
        profile_dir=profile,
    )

    moments = json.loads((profile / "state" / "moments.json").read_text())
    topics = json.loads((profile / "state" / "topics.json").read_text())
    m2 = next(m for m in moments if m["id"] == "M2")
    assert m2["use_count"] == 1
    assert m2["last_used_at"] == "2026-12-04"
    assert topics[-1]["run_id"] == "run_mem_edit"


def test_reject_does_not_mutate_moments_or_topics(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    profile = _profile(tmp_path)
    before_m = (profile / "state" / "moments.json").read_bytes()
    before_t = (profile / "state" / "topics.json").read_bytes()
    repo_m = (SAMPLE / "state" / "moments.json").read_bytes()
    repo_t = (SAMPLE / "state" / "topics.json").read_bytes()
    _seed(runs, "run_mem_no", "alpha beta", brief=_brief(allowed=["M2"]))

    _review(
        runs,
        "run_mem_no",
        action="reject",
        rationale="too hype",
        failure_tags=["voice_fidelity"],
        profile_dir=profile,
    )

    assert (profile / "state" / "moments.json").read_bytes() == before_m
    assert (profile / "state" / "topics.json").read_bytes() == before_t
    assert (SAMPLE / "state" / "moments.json").read_bytes() == repo_m
    assert (SAMPLE / "state" / "topics.json").read_bytes() == repo_t


def test_prompt_review_reprompts_on_typo_action(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = iter(["approve?", "approve", "ship it"])
    monkeypatch.setattr("typer.prompt", lambda *a, **k: next(answers))

    action, rationale, edited_text, failure_tags = _prompt_review()

    assert action == "approve"
    assert rationale == "ship it"
    assert edited_text is None
    assert failure_tags is None


def test_review_without_profile_flag_uses_state_profile_for_memory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    private = tmp_path / "private-agency"
    brand = private / "profiles" / "acme"
    shutil.copytree(SAMPLE, brand)
    (root / "config.yaml").write_text(
        (REPO / "config.yaml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    run_id = "run_acme"
    draft = "alpha beta"
    before_sample = json.loads((SAMPLE / "state" / "moments.json").read_text(encoding="utf-8"))
    _seed(
        root / "runs",
        run_id,
        draft,
        brief=_brief(allowed=["M2"]),
        profile="acme",
    )

    monkeypatch.setattr("src.cli._repo_root", lambda: root)
    monkeypatch.setattr("src.cli.current_rule_commit_sha", lambda r: "c" * 40)
    monkeypatch.setenv("AGENCY_PRIVATE_DIR", str(private))

    reviewed = CliRunner().invoke(app, ["review", run_id], input="approve\nship it\n")
    assert reviewed.exit_code == 0, reviewed.stdout + reviewed.stderr

    moments = json.loads((brand / "state" / "moments.json").read_text(encoding="utf-8"))
    m2 = next(m for m in moments if m["id"] == "M2")
    assert m2["use_count"] == 1
    assert (
        json.loads((SAMPLE / "state" / "moments.json").read_text(encoding="utf-8"))
        == before_sample
    )


def test_review_explicit_profile_overrides_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    private = tmp_path / "private-agency"
    brand = private / "profiles" / "acme"
    shutil.copytree(SAMPLE, brand)
    sample_copy = root / "examples" / "sample-creator"
    shutil.copytree(SAMPLE, sample_copy)
    (root / "config.yaml").write_text(
        (REPO / "config.yaml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    run_id = "run_override"
    draft = "alpha beta"
    _seed(
        root / "runs",
        run_id,
        draft,
        brief=_brief(allowed=["M2"]),
        profile="acme",
    )

    monkeypatch.setattr("src.cli._repo_root", lambda: root)
    monkeypatch.setattr("src.cli.current_rule_commit_sha", lambda r: "c" * 40)
    monkeypatch.setenv("AGENCY_PRIVATE_DIR", str(private))

    reviewed = CliRunner().invoke(
        app, ["review", run_id, "--profile", "sample"], input="approve\nship it\n"
    )
    assert reviewed.exit_code == 0, reviewed.stdout + reviewed.stderr

    sample_moments = json.loads(
        (sample_copy / "state" / "moments.json").read_text(encoding="utf-8")
    )
    sample_m2 = next(m for m in sample_moments if m["id"] == "M2")
    assert sample_m2["use_count"] == 0
    assert (sample_copy / "state" / "topics.json").read_bytes() == (
        SAMPLE / "state" / "topics.json"
    ).read_bytes()

    brand_moments = json.loads((brand / "state" / "moments.json").read_text(encoding="utf-8"))
    brand_m2 = next(m for m in brand_moments if m["id"] == "M2")
    assert brand_m2["use_count"] == 0
