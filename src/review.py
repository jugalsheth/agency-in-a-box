from __future__ import annotations

import re
from datetime import datetime
from difflib import unified_diff
from pathlib import Path
from typing import Literal

from src.memory import MemoryStore
from src.pack import load_pack
from src.persist import atomic_write_text
from src.publish_check import canonicalize, write_approval_manifest
from src.schemas import HumanFeedback, RunState, SurfaceHashItem

ReviewAction = Literal["approve", "edit", "reject"]

_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "and",
        "or",
        "to",
        "of",
        "in",
        "on",
        "for",
        "with",
        "without",
        "at",
        "is",
        "are",
        "be",
        "by",
        "from",
        "it",
        "this",
        "that",
        "as",
        "your",
        "you",
        "my",
        "me",
        "we",
        "our",
        "their",
        "them",
        "i",
        "into",
        "over",
        "under",
        "near",
        "after",
        "before",
        "about",
        "up",
        "out",
        "so",
        "if",
        "than",
        "then",
        "just",
        "only",
        "also",
        "can",
        "do",
        "does",
        "did",
        "not",
        "no",
        "yes",
    }
)
_TOKEN_RE = re.compile(r"[a-z0-9]+")


def apply_review(
    run_id: str,
    *,
    action: ReviewAction,
    rationale: str,
    runs_dir: Path,
    profile_dir: Path,
    edited_text: str | None = None,
    failure_tags: list[str] | None = None,
    rule_commit_sha: str,
    reviewed_at: datetime,
    profile: str | None = None,
) -> HumanFeedback:
    state = _load_state(runs_dir, run_id)
    _require_passed(state)
    cleaned = _require_rationale(rationale)
    tags = _tags_for(action, failure_tags)
    approved = _resolve_text(state, action, edited_text)
    feedback = _feedback(run_id, action, cleaned, tags, state, approved, reviewed_at)
    _write_model(runs_dir / run_id / "human_feedback.json", feedback)
    _persist_decision(
        state,
        action,
        approved,
        runs_dir,
        profile_dir,
        rule_commit_sha,
        reviewed_at,
        profile or state.profile,
    )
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


def _topic_keywords(topic: str) -> list[str]:
    tokens = _TOKEN_RE.findall(topic.casefold())
    return [t for t in tokens if t not in _STOPWORDS and len(t) >= 2]


def _record_approval_memory(
    state: RunState,
    *,
    profile_dir: Path,
    reviewed_at: datetime,
    profile: str,
) -> None:
    if profile == "sample":
        return
    if state.brief is None:
        return
    MemoryStore(profile_dir).record_approval(
        topic=state.brief.topic,
        keywords=_topic_keywords(state.brief.topic),
        used_moment_ids=list(state.brief.allowed_moment_ids),
        run_id=state.run_id,
        approved_date=reviewed_at.date(),
    )


def _persist_decision(
    state: RunState,
    action: ReviewAction,
    approved: str,
    runs_dir: Path,
    profile_dir: Path,
    rule_commit_sha: str,
    reviewed_at: datetime,
    profile: str,
) -> None:
    if action == "reject":
        state.status = "REJECTED"
    else:
        if action == "edit":
            state.final_draft = approved
        surface_hashes: list[SurfaceHashItem] = []
        pack = load_pack(state.run_id, runs_dir=runs_dir)
        if pack is not None:
            surface_hashes = [
                SurfaceHashItem(
                    format=s.format, path=s.path, sha256=s.sha256
                )
                for s in pack.surfaces
                if s.status == "ok" and s.sha256
            ]
        write_approval_manifest(
            state.run_id,
            approved,
            runs_dir=runs_dir,
            rule_commit_sha=rule_commit_sha,
            approved_at=reviewed_at,
            surface_hashes=surface_hashes,
        )
        state.status = "APPROVED"
        _record_approval_memory(
            state, profile_dir=profile_dir, reviewed_at=reviewed_at, profile=profile
        )
    state.updated_at = reviewed_at
    _write_model(runs_dir / state.run_id / "state.json", state)


def _write_model(path: Path, model: HumanFeedback | RunState) -> None:
    atomic_write_text(path, model.model_dump_json())
