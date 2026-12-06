from __future__ import annotations

import hashlib
import re
from collections import Counter
from datetime import datetime, timezone
from difflib import unified_diff
from pathlib import Path
from typing import Literal

from src.persist import atomic_write_text
from src.schemas import (
    ApplyResult,
    DiffSample,
    FeedbackSummary,
    HumanFeedback,
    RationalePhrase,
    RuleProposal,
    RunState,
    StoredProposal,
    TagCount,
    VerdictCounts,
)

_PROPOSALS_DIRNAME = "feedback-proposals"
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")

ProposalTarget = Literal["brand.md", "gatekeeper.md", "tier0"]

_BRAND_TAGS = frozenset(
    {
        "voice_fidelity",
        "voice",
        "brand_voice",
        "tone",
        "banned_phrase",
        "banned_phrases",
    }
)
_TIER0_TAGS = frozenset(
    {
        "word_band",
        "word_count",
        "spoken_stats",
        "spoken_stats_walking_reel",
        "missing_source",
        "citation",
        "unsourced_number",
    }
)


def _profile_matches(actual: str | None, requested: str | None) -> bool:
    if not requested:
        return True
    if not actual:
        return False
    return actual == requested


def resolve_proposal_target(tag: str) -> ProposalTarget:
    key = tag.strip().lower()
    if key in _BRAND_TAGS:
        return "brand.md"
    if key in _TIER0_TAGS:
        return "tier0"
    return "gatekeeper.md"


def _normalize_rationale(text: str) -> str:
    return " ".join(text.split())


def _suggested_addition(
    tag: str, target: ProposalTarget, rationales: list[str]
) -> str:
    sample = rationales[0] if rationales else f"address recurring '{tag}' failures"
    if target == "brand.md" and tag.strip().lower() in {"banned_phrase", "banned_phrases"}:
        return f'- "{sample}"  # under ## Banned phrases'
    if target == "brand.md":
        return f"Add brand voice guidance for '{tag}': {sample}"
    if target == "tier0":
        return f"Strengthen Tier 0 check related to '{tag}': {sample}"
    return f"Add gatekeeper checklist item for '{tag}': {sample}"


def _load_feedback(path: Path) -> HumanFeedback | None:
    try:
        return HumanFeedback.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _profile_for_run(run_dir: Path) -> str | None:
    state_path = run_dir / "state.json"
    if not state_path.is_file():
        return None
    try:
        state = RunState.model_validate_json(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return state.profile


def summarize_feedback(
    runs_dir: Path,
    *,
    profile: str | None = None,
    min_count: int = 2,
    max_rationale_phrases: int = 10,
    max_diff_samples: int = 5,
) -> FeedbackSummary:
    if not runs_dir.is_dir():
        return FeedbackSummary(
            profile_filter=profile,
            runs_scanned=0,
            feedback_files_found=0,
            verdict_counts=VerdictCounts(),
            failure_tag_counts=[],
            top_rationale_phrases=[],
            sample_diffs=[],
            proposals=[],
        )

    run_dirs = sorted(p for p in runs_dir.iterdir() if p.is_dir())
    verdicts = VerdictCounts()
    tag_counter: Counter[str] = Counter()
    rationale_counter: Counter[str] = Counter()
    tag_rationales: dict[str, list[str]] = {}
    tag_run_ids: dict[str, list[str]] = {}
    sample_diffs: list[DiffSample] = []
    feedback_found = 0
    runs_scanned = 0

    for run_dir in run_dirs:
        fb_path = run_dir / "human_feedback.json"
        if not fb_path.is_file():
            continue
        runs_scanned += 1
        if profile is not None:
            run_profile = _profile_for_run(run_dir)
            if not _profile_matches(run_profile, profile):
                continue
        feedback = _load_feedback(fb_path)
        if feedback is None:
            continue
        feedback_found += 1

        if feedback.verdict == "approved":
            verdicts.approved += 1
        elif feedback.verdict == "approved_with_edits":
            verdicts.approved_with_edits += 1
        else:
            verdicts.rejected += 1

        phrase = _normalize_rationale(feedback.rationale)
        if phrase:
            rationale_counter[phrase] += 1

        if feedback.unified_diff.strip() and len(sample_diffs) < max_diff_samples:
            sample_diffs.append(
                DiffSample(run_id=feedback.run_id, unified_diff=feedback.unified_diff)
            )

        for raw_tag in feedback.failure_tags:
            tag = raw_tag.strip()
            if not tag:
                continue
            tag_counter[tag] += 1
            tag_rationales.setdefault(tag, [])
            tag_run_ids.setdefault(tag, [])
            if feedback.rationale and feedback.rationale not in tag_rationales[tag]:
                tag_rationales[tag].append(feedback.rationale)
            if feedback.run_id not in tag_run_ids[tag]:
                tag_run_ids[tag].append(feedback.run_id)

    failure_tag_counts = [
        TagCount(tag=tag, count=count) for tag, count in tag_counter.most_common()
    ]
    top_rationale_phrases = [
        RationalePhrase(phrase=phrase, count=count)
        for phrase, count in rationale_counter.most_common(max_rationale_phrases)
    ]
    proposals: list[RuleProposal] = []
    for tag, count in tag_counter.most_common():
        if count < min_count:
            continue
        target = resolve_proposal_target(tag)
        rationales = tag_rationales.get(tag, [])
        proposals.append(
            RuleProposal(
                failure_tag=tag,
                occurrences=count,
                target=target,
                suggested_addition=_suggested_addition(tag, target, rationales),
                sample_rationales=rationales[:5],
                sample_run_ids=tag_run_ids.get(tag, [])[:10],
            )
        )

    return FeedbackSummary(
        profile_filter=profile,
        runs_scanned=runs_scanned,
        feedback_files_found=feedback_found,
        verdict_counts=verdicts,
        failure_tag_counts=failure_tag_counts,
        top_rationale_phrases=top_rationale_phrases,
        sample_diffs=sample_diffs,
        proposals=proposals,
    )


def _proposals_dir(private_dir: Path) -> Path:
    return private_dir / _PROPOSALS_DIRNAME


def _proposal_path(private_dir: Path, proposal_id: str) -> Path:
    if not _SAFE_ID_RE.fullmatch(proposal_id):
        raise ValueError(f"invalid proposal_id: {proposal_id}")
    return _proposals_dir(private_dir) / f"{proposal_id}.json"


def _make_proposal_id(profile: str, proposal: RuleProposal, created_at: datetime) -> str:
    stamp = created_at.strftime("%Y%m%dT%H%M%SZ")
    tag_slug = re.sub(r"[^A-Za-z0-9_-]+", "-", proposal.failure_tag).strip("-")[:40]
    digest = hashlib.sha256(
        f"{profile}:{proposal.failure_tag}:{proposal.suggested_addition}".encode()
    ).hexdigest()[:8]
    return f"{stamp}-{tag_slug}-{digest}"


def write_proposals(
    summary: FeedbackSummary,
    *,
    private_dir: Path,
    profile: str,
    created_at: datetime | None = None,
) -> list[StoredProposal]:
    """Persist versioned proposal JSON under private_dir (never edits rule files)."""
    if not profile or profile == "sample":
        raise ValueError(
            "write_proposals requires a non-sample private profile "
            "(sample rules stay in the public repo)"
        )
    when = created_at or datetime.now(timezone.utc)
    out_dir = _proposals_dir(private_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stored: list[StoredProposal] = []
    for proposal in summary.proposals:
        proposal_id = _make_proposal_id(profile, proposal, when)
        record = StoredProposal(
            proposal_id=proposal_id,
            created_at=when,
            status="pending",
            profile=profile,
            failure_tag=proposal.failure_tag,
            occurrences=proposal.occurrences,
            target=proposal.target,
            suggested_addition=proposal.suggested_addition,
            sample_rationales=list(proposal.sample_rationales),
            sample_run_ids=list(proposal.sample_run_ids),
        )
        atomic_write_text(
            _proposal_path(private_dir, proposal_id),
            record.model_dump_json(),
        )
        stored.append(record)
    return stored


def load_stored_proposal(private_dir: Path, proposal_id: str) -> StoredProposal:
    path = _proposal_path(private_dir, proposal_id)
    if not path.is_file():
        raise ValueError(f"proposal not found: {proposal_id}")
    return StoredProposal.model_validate_json(path.read_text(encoding="utf-8"))


def _rule_file_for(profile_dir: Path, target: str) -> Path:
    if target == "brand.md":
        return profile_dir / "rules" / "brand.md"
    if target == "gatekeeper.md":
        return profile_dir / "rules" / "gatekeeper.md"
    raise ValueError(f"unsupported apply target: {target}")


def _resolve_private_profile_dir(private_dir: Path, profile: str) -> Path:
    if profile == "sample":
        raise ValueError(
            "refuse to apply proposals to sample profile "
            "(would mutate public examples/)"
        )
    if profile == "private":
        # Legacy: private dir itself may be the profile root.
        if (private_dir / "rules" / "brand.md").is_file():
            return private_dir
    named = private_dir / "profiles" / profile
    if named.is_dir():
        return named
    raise ValueError(f"profile '{profile}' not found under {private_dir / 'profiles'}")


def apply_proposal(
    proposal_id: str,
    *,
    private_dir: Path,
    repo_root: Path,
    confirm: bool = False,
) -> ApplyResult:
    """Append a pending proposal to brand/gatekeeper after explicit confirm."""
    del repo_root  # reserved for future path checks / rule-commit SHA
    if not confirm:
        raise ValueError("confirm=True required to apply a proposal (pass --yes)")

    record = load_stored_proposal(private_dir, proposal_id)
    if record.status == "applied":
        raise ValueError(f"proposal already applied: {proposal_id}")
    if record.profile == "sample":
        raise ValueError(
            "refuse to apply proposals to sample profile "
            "(would mutate public examples/)"
        )
    if record.target == "tier0":
        raise ValueError(
            "tier0 proposals cannot be auto-applied; "
            "edit src/gate_deterministic.py manually"
        )
    if record.target not in {"brand.md", "gatekeeper.md"}:
        raise ValueError(f"unsupported target: {record.target}")

    profile_dir = _resolve_private_profile_dir(private_dir, record.profile)
    target_path = _rule_file_for(profile_dir, record.target)
    if not target_path.is_file():
        raise ValueError(f"rule file missing: {target_path}")

    before = target_path.read_text(encoding="utf-8")
    addition = record.suggested_addition.strip()
    if not before.endswith("\n"):
        before_for_write = before + "\n"
    else:
        before_for_write = before
    after = before_for_write + "\n## Feedback proposal\n\n" + addition + "\n"
    diff = "".join(
        unified_diff(
            before.splitlines(keepends=True),
            after.splitlines(keepends=True),
            fromfile=str(target_path),
            tofile=str(target_path),
        )
    )

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_path = target_path.with_suffix(target_path.suffix + f".bak.{stamp}")
    atomic_write_text(backup_path, before)
    atomic_write_text(target_path, after)

    applied_at = datetime.now(timezone.utc)
    updated = record.model_copy(
        update={
            "status": "applied",
            "applied_at": applied_at,
            "backup_path": str(backup_path),
        }
    )
    atomic_write_text(
        _proposal_path(private_dir, proposal_id),
        updated.model_dump_json(),
    )
    return ApplyResult(
        proposal_id=proposal_id,
        status="applied",
        target_path=str(target_path),
        backup_path=str(backup_path),
        unified_diff=diff,
    )
