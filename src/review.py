from __future__ import annotations

from datetime import datetime
from difflib import unified_diff
from pathlib import Path
from typing import Literal

from src.publish_check import canonicalize, write_approval_manifest
from src.schemas import HumanFeedback, RunState

ReviewAction = Literal["approve", "edit", "reject"]


def apply_review(
    run_id: str,
    *,
    action: ReviewAction,
    rationale: str,
    runs_dir: Path,
    edited_text: str | None = None,
    failure_tags: list[str] | None = None,
    rule_commit_sha: str,
    reviewed_at: datetime,
) -> HumanFeedback:
    state = _load_state(runs_dir, run_id)
    _require_passed(state)
    cleaned = _require_rationale(rationale)
    tags = _tags_for(action, failure_tags)
    approved = _resolve_text(state, action, edited_text)
    feedback = _feedback(run_id, action, cleaned, tags, state, approved, reviewed_at)
    _write_model(runs_dir / run_id / "human_feedback.json", feedback)
    _persist_decision(state, action, approved, runs_dir, rule_commit_sha, reviewed_at)
    return feedback


def _load_state(runs_dir: Path, run_id: str) -> RunState:
    path = runs_dir / run_id / "state.json"
    return RunState.model_validate_json(path.read_text(encoding="utf-8"))


def _require_passed(state: RunState) -> None:
    if state.status != "PASSED_GATE":
        raise ValueError("review requires status PASSED_GATE")


def _require_rationale(rationale: str) -> str:
    cleaned = rationale.strip()
    if not cleaned:
        raise ValueError("rationale is required")
    return cleaned


def _tags_for(action: ReviewAction, failure_tags: list[str] | None) -> list[str]:
    tags = [tag.strip() for tag in (failure_tags or []) if tag.strip()]
    if action == "reject" and not tags:
        raise ValueError("reject requires failure tags")
    if action != "reject":
        return []
    return tags


def _resolve_text(state: RunState, action: ReviewAction, edited_text: str | None) -> str:
    original = state.final_draft or ""
    if action != "edit":
        return original
    if edited_text is None:
        raise ValueError("edit requires edited text")
    if canonicalize(edited_text) == canonicalize(original):
        raise ValueError("edit produced no diff")
    return edited_text


def _feedback(
    run_id: str,
    action: ReviewAction,
    rationale: str,
    tags: list[str],
    state: RunState,
    approved: str,
    reviewed_at: datetime,
) -> HumanFeedback:
    verdict = {
        "approve": "approved",
        "edit": "approved_with_edits",
        "reject": "rejected",
    }[action]
    diff = ""
    if action == "edit":
        diff = _unified(state.final_draft or "", approved)
    return HumanFeedback(
        run_id=run_id,
        verdict=verdict,  # type: ignore[arg-type]
        failure_tags=tags,
        rationale=rationale,
        unified_diff=diff,
        reviewed_at=reviewed_at,
    )


def _unified(before: str, after: str) -> str:
    lines = unified_diff(
        before.splitlines(),
        after.splitlines(),
        fromfile="approved_draft",
        tofile="edited_draft",
        lineterm="",
    )
    return "\n".join(lines)


def _persist_decision(
    state: RunState,
    action: ReviewAction,
    approved: str,
    runs_dir: Path,
    rule_commit_sha: str,
    reviewed_at: datetime,
) -> None:
    if action == "reject":
        state.status = "REJECTED"
    else:
        if action == "edit":
            state.final_draft = approved
        write_approval_manifest(
            state.run_id,
            approved,
            runs_dir=runs_dir,
            rule_commit_sha=rule_commit_sha,
            approved_at=reviewed_at,
        )
        state.status = "APPROVED"
    state.updated_at = reviewed_at
    _write_model(runs_dir / state.run_id / "state.json", state)


def _write_model(path: Path, model: HumanFeedback | RunState) -> None:
    path.write_text(model.model_dump_json(), encoding="utf-8")
