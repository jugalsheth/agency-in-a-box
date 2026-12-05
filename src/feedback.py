from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Literal

from src.schemas import (
    DiffSample,
    FeedbackSummary,
    HumanFeedback,
    RationalePhrase,
    RuleProposal,
    RunState,
    TagCount,
    VerdictCounts,
)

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
    fit_aliases = {"private", "jugal-fit"}
    if requested in fit_aliases and actual in fit_aliases:
        return True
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
