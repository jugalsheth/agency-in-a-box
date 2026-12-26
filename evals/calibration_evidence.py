from __future__ import annotations

import statistics
import time
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Annotated, Any, Literal

import typer
from pydantic import BaseModel, ConfigDict, Field

from src.gate_judge import SupportsComplete, run_tier2
from src.schemas import ContentBrief, JudgeVerdict, SourceItem

# The 24/30 ship threshold is owned by src/schemas.py and never changed here.
SHIP_THRESHOLD: int = int(JudgeVerdict.model_fields["ship_threshold"].default)
DEFAULT_BAND_LOW: int = 21
DEFAULT_BAND_HIGH: int = 27
DEFAULT_EXTRA_REPEATS: int = 3

RUBRIC_DIMENSIONS: tuple[str, ...] = (
    "friend_test",
    "gate_zero_viewer_rule",
    "mechanical_loop",
    "named_artifact",
    "voice_fidelity",
    "hook_strength",
)

BandStatus = Literal["stable_pass", "stable_reject", "unstable"]
RejectCause = Literal[
    "none",
    "floor_only",
    "floor_and_threshold",
    "threshold_only",
    "mixed",
]
ReviewerSignal = Literal[
    "trust_pass",
    "trust_pass_watch_margin",
    "trust_reject_clear",
    "inspect_floor_blocker",
    "inspect_threshold_gap",
    "override_review_flip",
]


class JudgeDrawFixture(BaseModel):
    """Single recorded Tier-2 judge draw stored in an offline trace fixture."""

    model_config = ConfigDict(extra="forbid")

    verdict: JudgeVerdict
    model: str
    usd_cost: float = Field(default=0.0, ge=0.0)
    latency_ms: int = Field(default=0, ge=0)


class TraceCaseFixture(BaseModel):
    """Recorded Tier-2 draws for one eval case (initial draw + repeat pool)."""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    expected: str
    human_label: Literal["pass", "reject"]
    format_type: Literal[
        "walking_reel",
        "talking_head",
        "linkedin_post",
        "linkedin_carousel",
        "newsletter_item",
    ] = "walking_reel"
    topic: str = "easy aerobic walks"
    draft_excerpt: str = "Easy aerobic walks support a conversational pace [S1]."
    draws: list[JudgeDrawFixture] = Field(min_length=1)


class TraceFixtureSuite(BaseModel):
    """Collection of recorded Tier-2 judge traces for offline calibration evidence."""

    model_config = ConfigDict(extra="forbid")

    suite_name: str
    as_of: str
    notes: str = ""
    cases: list[TraceCaseFixture] = Field(min_length=1)


class JudgeDraw(BaseModel):
    """Executed Tier-2 draw captured during initial scoring or boundary repeats."""

    draw_index: int
    is_extra_repeat: bool
    verdict: JudgeVerdict
    model: str
    usd_cost: float = 0.0
    latency_ms: int = 0


class DimensionStats(BaseModel):
    """Repeat statistics for a single rubric dimension on one case."""

    dimension: str
    scores: list[int]
    mean: float
    min_score: int
    max_score: int
    spread: int
    stdev: float
    floor: int
    floor_fail_count: int
    floor_fail_rate: float
    drove_flip: bool = False


class FloorFailureDetail(BaseModel):
    """Explicit summary of a dimension that failed its floor in >=1 draw."""

    dimension: str
    floor: int
    fail_count: int
    total_draws: int
    fail_rate: float
    min_score: int
    max_score: int


class CaseEvidence(BaseModel):
    """Full boundary-band repeat statistics and reviewer diagnostics for one case."""

    case_id: str
    expected: str
    human_label: str
    format_type: str = ""
    ship_threshold: int = SHIP_THRESHOLD
    initial_score: int
    in_boundary_band: bool
    extra_repeats_requested: int
    extra_repeats_run: int
    budget_capped: bool = False
    n_draws: int
    scores: list[int]
    mean_score: float
    median_score: float
    min_score: int
    max_score: int
    spread: int
    stdev: float
    distance_to_threshold: float
    verdicts: list[Literal["PASS", "REJECT"]]
    pass_count: int
    reject_count: int
    pass_rate: float
    flipped: bool
    band_status: BandStatus
    reject_cause: RejectCause
    floor_failures: list[FloorFailureDetail] = Field(default_factory=list)
    flip_dimensions: list[str] = Field(default_factory=list)
    dimensions: list[DimensionStats] = Field(default_factory=list)
    models_used: list[str] = Field(default_factory=list)
    model_mix_detected: bool = False
    initial_usd: float = 0.0
    extra_usd: float = 0.0
    total_usd: float = 0.0
    reviewer_signal: ReviewerSignal
    reviewer_note: str
    draws: list[JudgeDraw] = Field(default_factory=list)


class SuiteDimensionSummary(BaseModel):
    """Suite-wide stability and floor-failure summary for one rubric dimension."""

    dimension: str
    cases_observed: int
    mean_score: float
    avg_spread: float
    max_spread: int
    floor_fail_draws: int
    floor_fail_cases: int
    flip_driver_cases: int


class BandSummary(BaseModel):
    """Top-level counts and IDs across stable-pass, stable-reject, and unstable cases."""

    total_tier2_cases: int
    in_band_cases: int
    out_of_band_cases: int
    stable_pass_count: int
    stable_reject_count: int
    unstable_count: int
    stable_pass_ids: list[str] = Field(default_factory=list)
    stable_reject_ids: list[str] = Field(default_factory=list)
    unstable_ids: list[str] = Field(default_factory=list)
    floor_blocked_count: int = 0
    floor_blocked_ids: list[str] = Field(default_factory=list)
    model_mix_count: int = 0
    model_mix_ids: list[str] = Field(default_factory=list)
    budget_capped_count: int = 0
    human_pass_in_band: int = 0
    human_reject_in_band: int = 0


class CostSummary(BaseModel):
    """Spend and efficiency accounting for initial vs boundary-band extra judging passes."""

    initial_calls: int
    initial_usd: float
    extra_calls: int
    extra_usd: float
    total_calls: int
    total_usd: float
    avg_usd_per_call: float
    skipped_out_of_band_cases: int
    calls_saved_vs_uniform: int
    estimated_usd_saved_vs_uniform: float
    extra_cost_share_pct: float
    max_extra_usd: float | None = None
    budget_capped_cases: int = 0


class CaseDrift(BaseModel):
    """Per-case comparison between a baseline evidence pack and the current pack."""

    case_id: str
    human_label: str
    baseline_mean: float
    current_mean: float
    mean_score_delta: float
    baseline_spread: int
    current_spread: int
    spread_delta: int
    baseline_pass_rate: float
    current_pass_rate: float
    pass_rate_delta: float
    baseline_status: BandStatus
    current_status: BandStatus
    status_changed: bool
    regression: bool
    improvement: bool
    top_shifted_dimension: str | None = None
    top_dimension_delta: float = 0.0


class DriftReport(BaseModel):
    """Cross-run drift diagnostics comparing a baseline pack against the current run."""

    baseline_date: str
    current_date: str
    baseline_models: list[str] = Field(default_factory=list)
    current_models: list[str] = Field(default_factory=list)
    model_changed: bool = False
    matched_cases: int
    added_case_ids: list[str] = Field(default_factory=list)
    removed_case_ids: list[str] = Field(default_factory=list)
    stable_pass_delta: int
    stable_reject_delta: int
    unstable_delta: int
    overall_mean_score_delta: float
    extra_usd_delta: float
    regression_case_ids: list[str] = Field(default_factory=list)
    improvement_case_ids: list[str] = Field(default_factory=list)
    cases: list[CaseDrift] = Field(default_factory=list)


class CalibrationEvidencePack(BaseModel):
    """Complete Markdown/JSON calibration evidence pack for boundary-band review."""

    schema_version: str = "1.0"
    generated_for_date: str
    suite_name: str = "eval-suite"
    mode: Literal["offline_traces", "offline", "live"] = "offline_traces"
    ship_threshold: int = SHIP_THRESHOLD
    band_low: int = DEFAULT_BAND_LOW
    band_high: int = DEFAULT_BAND_HIGH
    extra_repeats: int = DEFAULT_EXTRA_REPEATS
    models_observed: list[str] = Field(default_factory=list)
    band_summary: BandSummary
    cost_summary: CostSummary
    dimension_summary: list[SuiteDimensionSummary] = Field(default_factory=list)
    cases: list[CaseEvidence] = Field(default_factory=list)
    drift: DriftReport | None = None


class ReplayTraceClient:
    """Offline SupportsComplete client that replays recorded Tier-2 judge draws."""

    def __init__(self, draws: list[JudgeDrawFixture]) -> None:
        if not draws:
            raise ValueError("ReplayTraceClient requires at least one recorded draw")
        self._draws = draws
        self.calls: int = 0

    def complete(
        self,
        role: str,
        messages: list[dict[str, Any]],
        *,
        response_format: type | None = None,
        tools: list | None = None,
        step: str = "complete",
    ) -> SimpleNamespace:
        if role != "gate_judge":
            raise ValueError(f"ReplayTraceClient only supports gate_judge, got {role}")
        idx = min(self.calls, len(self._draws) - 1)
        draw = self._draws[idx]
        self.calls += 1
        return SimpleNamespace(
            parsed=draw.verdict,
            model=draw.model,
            usd_cost=draw.usd_cost,
            latency_ms=draw.latency_ms,
        )


def is_in_boundary_band(
    total_score: int,
    *,
    band_low: int = DEFAULT_BAND_LOW,
    band_high: int = DEFAULT_BAND_HIGH,
) -> bool:
    """Return True when a Tier-2 total score lands inside the boundary band (inclusive)."""
    if band_low > band_high:
        raise ValueError(f"band_low ({band_low}) must be <= band_high ({band_high})")
    return band_low <= total_score <= band_high


def score_case_with_boundary_repeats(
    *,
    case_id: str,
    expected: str,
    human_label: str,
    draft: str,
    brief: ContentBrief,
    profile_dir: Path,
    client: SupportsComplete,
    band_low: int = DEFAULT_BAND_LOW,
    band_high: int = DEFAULT_BAND_HIGH,
    extra_repeats: int = DEFAULT_EXTRA_REPEATS,
    delay: float = 0.0,
    max_extra_usd: float | None = None,
    extra_usd_spent_so_far: float = 0.0,
) -> CaseEvidence:
    """Run Tier 2 once and trigger N additional repeats if the initial score is in-band.

    Uses ``run_tier2`` unchanged so the 24/30 ship threshold and per-dimension floors
    are enforced identically on every draw.
    """
    if extra_repeats < 0:
        raise ValueError(f"extra_repeats must be >= 0, got {extra_repeats}")
    if band_low > band_high:
        raise ValueError(f"band_low ({band_low}) must be <= band_high ({band_high})")

    draws: list[JudgeDraw] = []
    if delay > 0:
        time.sleep(delay)
    first_verdict, first_resp, _roles = run_tier2(draft, brief, profile_dir, client)
    draws.append(
        JudgeDraw(
            draw_index=0,
            is_extra_repeat=False,
            verdict=first_verdict,
            model=_extract_model(first_resp),
            usd_cost=_extract_cost(first_resp),
            latency_ms=_extract_latency(first_resp),
        )
    )

    in_band = is_in_boundary_band(
        first_verdict.total_score, band_low=band_low, band_high=band_high
    )
    case_extra_usd = 0.0
    budget_capped = False

    if in_band and extra_repeats > 0:
        for idx in range(1, extra_repeats + 1):
            if (
                max_extra_usd is not None
                and (extra_usd_spent_so_far + case_extra_usd) >= max_extra_usd
            ):
                budget_capped = True
                break
            if delay > 0:
                time.sleep(delay)
            verdict, resp, _roles = run_tier2(draft, brief, profile_dir, client)
            cost = _extract_cost(resp)
            case_extra_usd += cost
            draws.append(
                JudgeDraw(
                    draw_index=idx,
                    is_extra_repeat=True,
                    verdict=verdict,
                    model=_extract_model(resp),
                    usd_cost=cost,
                    latency_ms=_extract_latency(resp),
                )
            )

    return summarize_case_draws(
        case_id=case_id,
        expected=expected,
        human_label=human_label,
        format_type=brief.format_type,
        draws=draws,
        band_low=band_low,
        band_high=band_high,
        extra_repeats_requested=extra_repeats if in_band else 0,
        budget_capped=budget_capped,
    )


def summarize_case_draws(
    *,
    case_id: str,
    expected: str,
    human_label: str,
    draws: list[JudgeDraw],
    format_type: str = "",
    band_low: int = DEFAULT_BAND_LOW,
    band_high: int = DEFAULT_BAND_HIGH,
    extra_repeats_requested: int | None = None,
    budget_capped: bool = False,
) -> CaseEvidence:
    """Compute repeat statistics, floor diagnostics, and reviewer signals from draws."""
    if not draws:
        raise ValueError(f"case {case_id} requires at least one draw")

    initial = draws[0]
    initial_score = initial.verdict.total_score
    in_band = is_in_boundary_band(initial_score, band_low=band_low, band_high=band_high)
    scores = [d.verdict.total_score for d in draws]
    verdicts: list[Literal["PASS", "REJECT"]] = [
        "PASS" if d.verdict.passed else "REJECT" for d in draws
    ]
    n_draws = len(draws)
    extra_run = sum(1 for d in draws if d.is_extra_repeat)
    requested = (
        extra_repeats_requested if extra_repeats_requested is not None else extra_run
    )

    mean_score = round(statistics.mean(scores), 3)
    median_score = round(float(statistics.median(scores)), 3)
    min_score = min(scores)
    max_score = max(scores)
    spread = max_score - min_score
    stdev = round(statistics.stdev(scores), 3) if n_draws >= 2 else 0.0
    distance = round(mean_score - float(SHIP_THRESHOLD), 3)

    pass_count = sum(1 for v in verdicts if v == "PASS")
    reject_count = n_draws - pass_count
    pass_rate = round(pass_count / n_draws, 3)
    flipped = pass_count > 0 and reject_count > 0

    if flipped:
        band_status: BandStatus = "unstable"
    elif pass_count == n_draws:
        band_status = "stable_pass"
    else:
        band_status = "stable_reject"

    reject_cause = _classify_reject_cause(draws)
    dimensions, floor_failures, flip_dimensions = _compute_dimension_stats(
        draws, flipped=flipped
    )

    models_used = list(dict.fromkeys(d.model for d in draws if d.model))
    model_mix = len(models_used) > 1

    initial_usd = round(
        sum(d.usd_cost for d in draws if not d.is_extra_repeat), 6
    )
    extra_usd = round(sum(d.usd_cost for d in draws if d.is_extra_repeat), 6)
    total_usd = round(initial_usd + extra_usd, 6)

    signal, note = _reviewer_advisory(
        band_status=band_status,
        in_boundary_band=in_band,
        band_low=band_low,
        min_score=min_score,
        max_score=max_score,
        pass_count=pass_count,
        n_draws=n_draws,
        reject_cause=reject_cause,
        floor_failures=floor_failures,
        flip_dimensions=flip_dimensions,
        dimensions=dimensions,
        model_mix_detected=model_mix,
        models_used=models_used,
        budget_capped=budget_capped,
    )

    return CaseEvidence(
        case_id=case_id,
        expected=expected,
        human_label=human_label,
        format_type=format_type,
        ship_threshold=SHIP_THRESHOLD,
        initial_score=initial_score,
        in_boundary_band=in_band,
        extra_repeats_requested=requested,
        extra_repeats_run=extra_run,
        budget_capped=budget_capped,
        n_draws=n_draws,
        scores=scores,
        mean_score=mean_score,
        median_score=median_score,
        min_score=min_score,
        max_score=max_score,
        spread=spread,
        stdev=stdev,
        distance_to_threshold=distance,
        verdicts=verdicts,
        pass_count=pass_count,
        reject_count=reject_count,
        pass_rate=pass_rate,
        flipped=flipped,
        band_status=band_status,
        reject_cause=reject_cause,
        floor_failures=floor_failures,
        flip_dimensions=flip_dimensions,
        dimensions=dimensions,
        models_used=models_used,
        model_mix_detected=model_mix,
        initial_usd=initial_usd,
        extra_usd=extra_usd,
        total_usd=total_usd,
        reviewer_signal=signal,
        reviewer_note=note,
        draws=draws,
    )


def build_evidence_pack(
    cases: list[CaseEvidence],
    *,
    generated_for_date: date | str,
    suite_name: str = "eval-suite",
    mode: Literal["offline_traces", "offline", "live"] = "offline_traces",
    band_low: int = DEFAULT_BAND_LOW,
    band_high: int = DEFAULT_BAND_HIGH,
    extra_repeats: int = DEFAULT_EXTRA_REPEATS,
    max_extra_usd: float | None = None,
    baseline: CalibrationEvidencePack | None = None,
) -> CalibrationEvidencePack:
    """Assemble band summary, cost summary, dimension heatmap, and optional drift."""
    date_str = (
        generated_for_date.isoformat()
        if isinstance(generated_for_date, date)
        else generated_for_date
    )

    stable_pass_ids = [c.case_id for c in cases if c.band_status == "stable_pass"]
    stable_reject_ids = [c.case_id for c in cases if c.band_status == "stable_reject"]
    unstable_ids = [c.case_id for c in cases if c.band_status == "unstable"]
    floor_blocked_ids = [c.case_id for c in cases if c.floor_failures]
    model_mix_ids = [c.case_id for c in cases if c.model_mix_detected]
    in_band_cases = sum(1 for c in cases if c.in_boundary_band)
    out_of_band_cases = len(cases) - in_band_cases
    budget_capped_cases = sum(1 for c in cases if c.budget_capped)

    band_summary = BandSummary(
        total_tier2_cases=len(cases),
        in_band_cases=in_band_cases,
        out_of_band_cases=out_of_band_cases,
        stable_pass_count=len(stable_pass_ids),
        stable_reject_count=len(stable_reject_ids),
        unstable_count=len(unstable_ids),
        stable_pass_ids=stable_pass_ids,
        stable_reject_ids=stable_reject_ids,
        unstable_ids=unstable_ids,
        floor_blocked_count=len(floor_blocked_ids),
        floor_blocked_ids=floor_blocked_ids,
        model_mix_count=len(model_mix_ids),
        model_mix_ids=model_mix_ids,
        budget_capped_count=budget_capped_cases,
        human_pass_in_band=sum(
            1 for c in cases if c.in_boundary_band and c.human_label == "pass"
        ),
        human_reject_in_band=sum(
            1 for c in cases if c.in_boundary_band and c.human_label == "reject"
        ),
    )

    initial_calls = len(cases)
    initial_usd = round(sum(c.initial_usd for c in cases), 6)
    extra_calls = sum(c.extra_repeats_run for c in cases)
    extra_usd = round(sum(c.extra_usd for c in cases), 6)
    total_calls = initial_calls + extra_calls
    total_usd = round(initial_usd + extra_usd, 6)
    avg_usd = round(total_usd / total_calls, 6) if total_calls else 0.0
    calls_saved = out_of_band_cases * extra_repeats
    usd_saved = round(calls_saved * avg_usd, 6)
    extra_share = round((extra_usd / total_usd) * 100.0, 2) if total_usd > 0 else 0.0

    cost_summary = CostSummary(
        initial_calls=initial_calls,
        initial_usd=initial_usd,
        extra_calls=extra_calls,
        extra_usd=extra_usd,
        total_calls=total_calls,
        total_usd=total_usd,
        avg_usd_per_call=avg_usd,
        skipped_out_of_band_cases=out_of_band_cases,
        calls_saved_vs_uniform=calls_saved,
        estimated_usd_saved_vs_uniform=usd_saved,
        extra_cost_share_pct=extra_share,
        max_extra_usd=max_extra_usd,
        budget_capped_cases=budget_capped_cases,
    )

    dimension_summary = _suite_dimension_summary(cases)
    models_observed = list(
        dict.fromkeys(model for c in cases for model in c.models_used)
    )

    pack = CalibrationEvidencePack(
        generated_for_date=date_str,
        suite_name=suite_name,
        mode=mode,
        ship_threshold=SHIP_THRESHOLD,
        band_low=band_low,
        band_high=band_high,
        extra_repeats=extra_repeats,
        models_observed=models_observed,
        band_summary=band_summary,
        cost_summary=cost_summary,
        dimension_summary=dimension_summary,
        cases=cases,
    )
    if baseline is not None:
        pack.drift = compare_evidence_packs(baseline, pack)
    return pack


def build_evidence_pack_from_traces(
    fixture_path: Path,
    *,
    profile_dir: Path,
    band_low: int = DEFAULT_BAND_LOW,
    band_high: int = DEFAULT_BAND_HIGH,
    extra_repeats: int = DEFAULT_EXTRA_REPEATS,
    max_extra_usd: float | None = None,
    baseline: CalibrationEvidencePack | None = None,
) -> CalibrationEvidencePack:
    """Replay a committed JSON trace fixture through the real ``run_tier2`` repeat scorer."""
    suite = TraceFixtureSuite.model_validate_json(
        fixture_path.read_text(encoding="utf-8")
    )
    case_evidences: list[CaseEvidence] = []
    extra_spent = 0.0
    for item in suite.cases:
        client = ReplayTraceClient(item.draws)
        brief = ContentBrief(
            topic=item.topic,
            format_type=item.format_type,
            angle="calibration evidence replay",
            target_word_min=40,
            target_word_max=200,
            sources=[
                SourceItem(
                    id="S1",
                    url="https://example.test/easy-walks",
                    title="Easy aerobic walks",
                    verified_facts=["Easy aerobic walks support a conversational pace."],
                    raw_excerpt="Easy aerobic walks support a conversational pace.",
                )
            ],
            allowed_moment_ids=[],
        )
        evidence = score_case_with_boundary_repeats(
            case_id=item.case_id,
            expected=item.expected,
            human_label=item.human_label,
            draft=item.draft_excerpt,
            brief=brief,
            profile_dir=profile_dir,
            client=client,
            band_low=band_low,
            band_high=band_high,
            extra_repeats=extra_repeats,
            delay=0.0,
            max_extra_usd=max_extra_usd,
            extra_usd_spent_so_far=extra_spent,
        )
        extra_spent += evidence.extra_usd
        case_evidences.append(evidence)

    return build_evidence_pack(
        case_evidences,
        generated_for_date=suite.as_of,
        suite_name=suite.suite_name,
        mode="offline_traces",
        band_low=band_low,
        band_high=band_high,
        extra_repeats=extra_repeats,
        max_extra_usd=max_extra_usd,
        baseline=baseline,
    )


def compare_evidence_packs(
    baseline: CalibrationEvidencePack,
    current: CalibrationEvidencePack,
) -> DriftReport:
    """Compare two calibration evidence packs to detect score, stability, and model drift."""
    base_map = {c.case_id: c for c in baseline.cases}
    curr_map = {c.case_id: c for c in current.cases}

    added = [c.case_id for c in current.cases if c.case_id not in base_map]
    removed = [c.case_id for c in baseline.cases if c.case_id not in curr_map]

    case_drifts: list[CaseDrift] = []
    mean_deltas: list[float] = []
    regressions: list[str] = []
    improvements: list[str] = []

    for curr in current.cases:
        base = base_map.get(curr.case_id)
        if base is None:
            continue
        mean_delta = round(curr.mean_score - base.mean_score, 3)
        spread_delta = curr.spread - base.spread
        pass_rate_delta = round(curr.pass_rate - base.pass_rate, 3)
        status_changed = curr.band_status != base.band_status
        regression, improvement = _classify_drift_direction(
            curr.human_label, base.band_status, curr.band_status
        )
        top_dim, top_delta = _top_shifted_dimension(base, curr)

        mean_deltas.append(mean_delta)
        if regression:
            regressions.append(curr.case_id)
        if improvement:
            improvements.append(curr.case_id)

        case_drifts.append(
            CaseDrift(
                case_id=curr.case_id,
                human_label=curr.human_label,
                baseline_mean=base.mean_score,
                current_mean=curr.mean_score,
                mean_score_delta=mean_delta,
                baseline_spread=base.spread,
                current_spread=curr.spread,
                spread_delta=spread_delta,
                baseline_pass_rate=base.pass_rate,
                current_pass_rate=curr.pass_rate,
                pass_rate_delta=pass_rate_delta,
                baseline_status=base.band_status,
                current_status=curr.band_status,
                status_changed=status_changed,
                regression=regression,
                improvement=improvement,
                top_shifted_dimension=top_dim,
                top_dimension_delta=top_delta,
            )
        )

    base_models = sorted(baseline.models_observed)
    curr_models = sorted(current.models_observed)
    overall_delta = (
        round(statistics.mean(mean_deltas), 3) if mean_deltas else 0.0
    )

    return DriftReport(
        baseline_date=baseline.generated_for_date,
        current_date=current.generated_for_date,
        baseline_models=base_models,
        current_models=curr_models,
        model_changed=base_models != curr_models,
        matched_cases=len(case_drifts),
        added_case_ids=added,
        removed_case_ids=removed,
        stable_pass_delta=(
            current.band_summary.stable_pass_count
            - baseline.band_summary.stable_pass_count
        ),
        stable_reject_delta=(
            current.band_summary.stable_reject_count
            - baseline.band_summary.stable_reject_count
        ),
        unstable_delta=(
            current.band_summary.unstable_count
            - baseline.band_summary.unstable_count
        ),
        overall_mean_score_delta=overall_delta,
        extra_usd_delta=round(
            current.cost_summary.extra_usd - baseline.cost_summary.extra_usd, 6
        ),
        regression_case_ids=regressions,
        improvement_case_ids=improvements,
        cases=case_drifts,
    )


def render_markdown_report(pack: CalibrationEvidencePack) -> str:
    """Render a reviewer-ready Markdown calibration evidence report."""
    bs = pack.band_summary
    cs = pack.cost_summary
    models_text = ", ".join(pack.models_observed) or "none"

    lines: list[str] = [
        f"# Calibration Evidence Pack — {pack.generated_for_date}",
        "",
        f"- **Suite:** `{pack.suite_name}` (`mode={pack.mode}`)",
        f"- **Ship threshold:** `{pack.ship_threshold}/30` (unchanged; dimension floors `>= 3` enforced on every draw)",
        f"- **Boundary band:** `{pack.band_low}–{pack.band_high}` inclusive (`+{pack.extra_repeats}` additional repeats when initial draw lands in-band)",
        f"- **Judge models observed:** {models_text}",
    ]
    if bs.model_mix_count > 0:
        lines.append(
            f"- **WARNING — Model mix detected:** {', '.join(bs.model_mix_ids)} "
            "(fallback routing mixed >1 judge model across repeats; treat variance as cross-model drift until re-run cleanly)"
        )
    if bs.budget_capped_count > 0:
        lines.append(
            f"- **Note — Extra-spend cap reached:** {bs.budget_capped_count} boundary case(s) ran fewer than {pack.extra_repeats} additional repeats (`max_extra_usd=${cs.max_extra_usd:.6f}`)"
        )

    lines.extend(
        [
            "",
            "## Band Summary",
            "",
            "| Category | Count | Cases |",
            "| --- | ---: | --- |",
            f"| Stable pass | {bs.stable_pass_count} | {_join_ids(bs.stable_pass_ids)} |",
            f"| Stable reject | {bs.stable_reject_count} | {_join_ids(bs.stable_reject_ids)} |",
            f"| Unstable (verdict flipped) | {bs.unstable_count} | {_join_ids(bs.unstable_ids)} |",
            f"| Floor-blocked (any draw `< floor`) | {bs.floor_blocked_count} | {_join_ids(bs.floor_blocked_ids)} |",
            f"| In boundary band (`{pack.band_low}–{pack.band_high}`) | {bs.in_band_cases} | human pass={bs.human_pass_in_band}, human reject={bs.human_reject_in_band} |",
            f"| Outside band (0 extra repeats) | {bs.out_of_band_cases} | total Tier-2 cases={bs.total_tier2_cases} |",
            "",
            "## Cost & Efficiency",
            "",
            "| Metric | Value |",
            "| --- | ---: |",
            f"| Initial Tier-2 calls | {cs.initial_calls} (${cs.initial_usd:.6f}) |",
            f"| Extra boundary-band calls | {cs.extra_calls} (${cs.extra_usd:.6f}) |",
            f"| Total Tier-2 calls | {cs.total_calls} (${cs.total_usd:.6f}) |",
            f"| Avg cost per judge call | ${cs.avg_usd_per_call:.6f} |",
            f"| Extra-repeat share of Tier-2 spend | {cs.extra_cost_share_pct:.2f}% |",
            f"| Out-of-band cases skipped | {cs.skipped_out_of_band_cases} |",
            f"| Calls saved vs uniform `+{pack.extra_repeats}` repeats | {cs.calls_saved_vs_uniform} (est. ${cs.estimated_usd_saved_vs_uniform:.6f}) |",
            "",
            "## Per-Case Repeat Distribution",
            "",
            "| Case | Label | Format | Initial | Scores | Mean | Spread | Stdev | Δ24 | Pass Rate | Flip | Band Status | Reject Cause | Floor Failures | Signal |",
            "| --- | --- | --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | --- | --- | --- | --- | --- |",
        ]
    )

    for case in pack.cases:
        scores_str = ", ".join(str(s) for s in case.scores)
        delta_str = f"{case.distance_to_threshold:+.2f}"
        pass_rate_str = f"{case.pass_count}/{case.n_draws} ({case.pass_rate:.2f})"
        flip_str = "YES" if case.flipped else "no"
        floors_str = (
            ", ".join(
                f"`{f.dimension}` ({f.fail_count}/{f.total_draws})"
                for f in case.floor_failures
            )
            or "none"
        )
        lines.append(
            f"| {case.case_id} | {case.human_label} | {case.format_type or '-'} "
            f"| {case.initial_score}/30 | [{scores_str}] | {case.mean_score:.2f} "
            f"| {case.spread} | {case.stdev:.2f} | {delta_str} | {pass_rate_str} "
            f"| {flip_str} | `{case.band_status}` | `{case.reject_cause}` "
            f"| {floors_str} | `{case.reviewer_signal}` |"
        )

    lines.extend(["", "## Suite-Wide Per-Dimension Diagnostics", ""])
    lines.extend(
        [
            "| Dimension | Mean | Avg Spread | Max Spread | Floor-Fail Draws | Floor-Fail Cases | Flip-Driver Cases |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for dim in pack.dimension_summary:
        lines.append(
            f"| `{dim.dimension}` | {dim.mean_score:.2f} | {dim.avg_spread:.2f} "
            f"| {dim.max_spread} | {dim.floor_fail_draws} | {dim.floor_fail_cases} "
            f"| {dim.flip_driver_cases} |"
        )

    attention_cases = [
        c
        for c in pack.cases
        if c.in_boundary_band
        or c.flipped
        or c.model_mix_detected
        or c.budget_capped
    ]
    if attention_cases:
        lines.extend(["", "## Boundary & Attention Case Diagnostics", ""])
        for case in attention_cases:
            lines.extend(_render_case_detail(case))

    if pack.drift is not None:
        lines.extend(_render_drift_section(pack.drift))

    while lines and lines[-1] == "":
        lines.pop()

    return "\n".join(lines) + "\n"


def write_evidence_pack(
    pack: CalibrationEvidencePack,
    out_dir: Path,
    *,
    stem: str = "calibration-evidence",
    overwrite: bool = False,
) -> tuple[Path, Path]:
    """Write Markdown and JSON evidence reports to ``out_dir``."""
    out_dir.mkdir(parents=True, exist_ok=True)
    md_path = out_dir / f"{stem}.md"
    json_path = out_dir / f"{stem}.json"
    if not overwrite:
        suffix = 2
        while md_path.exists() or json_path.exists():
            md_path = out_dir / f"{stem}-{suffix}.md"
            json_path = out_dir / f"{stem}-{suffix}.json"
            suffix += 1
    md_path.write_text(render_markdown_report(pack), encoding="utf-8")
    json_path.write_text(
        pack.model_dump_json(indent=2) + "\n", encoding="utf-8"
    )
    return md_path, json_path


def _extract_model(resp: object) -> str:
    model = getattr(resp, "model", None)
    return str(model) if model else "unknown"


def _extract_cost(resp: object) -> float:
    return float(getattr(resp, "usd_cost", 0.0) or 0.0)


def _extract_latency(resp: object) -> int:
    return int(getattr(resp, "latency_ms", 0) or 0)


def _classify_reject_cause(draws: list[JudgeDraw]) -> RejectCause:
    causes: set[RejectCause] = set()
    for draw in draws:
        verdict = draw.verdict
        if verdict.passed:
            continue
        has_floor_fail = any(
            (not dim.passed_floor) or (dim.score < dim.floor)
            for dim in verdict.dimensions
        )
        below_threshold = verdict.total_score < verdict.ship_threshold
        if has_floor_fail and below_threshold:
            causes.add("floor_and_threshold")
        elif has_floor_fail:
            causes.add("floor_only")
        elif below_threshold:
            causes.add("threshold_only")
        else:
            causes.add("floor_only")
    if not causes:
        return "none"
    if len(causes) == 1:
        return next(iter(causes))
    return "mixed"


def _compute_dimension_stats(
    draws: list[JudgeDraw],
    *,
    flipped: bool,
) -> tuple[list[DimensionStats], list[FloorFailureDetail], list[str]]:
    n_draws = len(draws)
    stats_list: list[DimensionStats] = []
    floor_failures: list[FloorFailureDetail] = []
    flip_dimensions: list[str] = []

    for dim_name in RUBRIC_DIMENSIONS:
        dim_records = []
        pass_scores: list[int] = []
        reject_scores: list[int] = []
        reject_floor_fails = 0

        for draw in draws:
            match = next(
                (d for d in draw.verdict.dimensions if d.dimension == dim_name),
                None,
            )
            if match is None:
                continue
            dim_records.append((draw.verdict.passed, match))
            if draw.verdict.passed:
                pass_scores.append(match.score)
            else:
                reject_scores.append(match.score)
                if (not match.passed_floor) or (match.score < match.floor):
                    reject_floor_fails += 1

        if not dim_records:
            continue

        scores = [rec.score for _passed, rec in dim_records]
        floor = min(rec.floor for _passed, rec in dim_records)
        fail_count = sum(
            1
            for _passed, rec in dim_records
            if (not rec.passed_floor) or (rec.score < rec.floor)
        )
        fail_rate = round(fail_count / len(dim_records), 3)
        mean_val = round(statistics.mean(scores), 3)
        min_val = min(scores)
        max_val = max(scores)
        spread = max_val - min_val
        stdev = round(statistics.stdev(scores), 3) if len(scores) >= 2 else 0.0

        drove_flip = False
        if (
            flipped
            and pass_scores
            and reject_scores
            and (
                reject_floor_fails > 0
                or statistics.mean(pass_scores) > statistics.mean(reject_scores)
            )
        ):
            drove_flip = True
            flip_dimensions.append(dim_name)

        stats_list.append(
            DimensionStats(
                dimension=dim_name,
                scores=scores,
                mean=mean_val,
                min_score=min_val,
                max_score=max_val,
                spread=spread,
                stdev=stdev,
                floor=floor,
                floor_fail_count=fail_count,
                floor_fail_rate=fail_rate,
                drove_flip=drove_flip,
            )
        )
        if fail_count > 0:
            floor_failures.append(
                FloorFailureDetail(
                    dimension=dim_name,
                    floor=floor,
                    fail_count=fail_count,
                    total_draws=n_draws,
                    fail_rate=fail_rate,
                    min_score=min_val,
                    max_score=max_val,
                )
            )

    return stats_list, floor_failures, flip_dimensions


def _reviewer_advisory(
    *,
    band_status: BandStatus,
    in_boundary_band: bool,
    band_low: int,
    min_score: int,
    max_score: int,
    pass_count: int,
    n_draws: int,
    reject_cause: RejectCause,
    floor_failures: list[FloorFailureDetail],
    flip_dimensions: list[str],
    dimensions: list[DimensionStats],
    model_mix_detected: bool,
    models_used: list[str],
    budget_capped: bool,
) -> tuple[ReviewerSignal, str]:
    suffix_parts: list[str] = []
    if model_mix_detected:
        suffix_parts.append(
            f"WARNING: mixed judge models across draws ({', '.join(models_used)})."
        )
    if budget_capped:
        suffix_parts.append("Extra repeats stopped early by max_extra_usd cap.")
    suffix = (" " + " ".join(suffix_parts)) if suffix_parts else ""

    if band_status == "unstable":
        drivers = ", ".join(flip_dimensions) or "multiple dimensions"
        return (
            "override_review_flip",
            (
                f"Verdict flipped ({pass_count}/{n_draws} PASS); "
                f"driven by {drivers}. Inspect draft before accepting or overriding.{suffix}"
            ),
        )

    if band_status == "stable_pass":
        min_dim = min((d.min_score for d in dimensions), default=4)
        if min_score == SHIP_THRESHOLD or min_dim <= 3:
            return (
                "trust_pass_watch_margin",
                (
                    f"All {n_draws}/{n_draws} draws passed (>={SHIP_THRESHOLD}/30, floors met), "
                    f"but margin is tight (min total {min_score}/30, min dim {min_dim}/5).{suffix}"
                ),
            )
        return (
            "trust_pass",
            f"All {n_draws}/{n_draws} draws passed cleanly above {SHIP_THRESHOLD}/30 with no floor scares.{suffix}",
        )

    # stable_reject
    if not in_boundary_band and max_score < band_low:
        return (
            "trust_reject_clear",
            f"Clear reject below boundary band (score {max_score}/30 < {band_low}); extra repeats skipped.{suffix}",
        )
    if floor_failures:
        named = ", ".join(
            f"{f.dimension} ({f.fail_count}/{f.total_draws} < floor {f.floor})"
            for f in floor_failures
        )
        if reject_cause == "floor_only":
            return (
                "inspect_floor_blocker",
                f"Total reached >={SHIP_THRESHOLD}/30 on every draw, but rejected strictly on dimension floor(s): {named}.{suffix}",
            )
        return (
            "inspect_floor_blocker",
            f"Consistent boundary reject driven by dimension floor failure(s): {named}; do not lower {SHIP_THRESHOLD}/30.{suffix}",
        )
    return (
        "inspect_threshold_gap",
        f"All 6 dimension floors met across {n_draws}/{n_draws} draws, but total stayed below {SHIP_THRESHOLD}/30 (revision/human-review territory).{suffix}",
    )


def _suite_dimension_summary(cases: list[CaseEvidence]) -> list[SuiteDimensionSummary]:
    summary: list[SuiteDimensionSummary] = []
    for dim_name in RUBRIC_DIMENSIONS:
        observed = [
            dim
            for case in cases
            for dim in case.dimensions
            if dim.dimension == dim_name
        ]
        if not observed:
            continue
        all_scores = [s for dim in observed for s in dim.scores]
        summary.append(
            SuiteDimensionSummary(
                dimension=dim_name,
                cases_observed=len(observed),
                mean_score=round(statistics.mean(all_scores), 3),
                avg_spread=round(statistics.mean(d.spread for d in observed), 3),
                max_spread=max(d.spread for d in observed),
                floor_fail_draws=sum(d.floor_fail_count for d in observed),
                floor_fail_cases=sum(1 for d in observed if d.floor_fail_count > 0),
                flip_driver_cases=sum(1 for d in observed if d.drove_flip),
            )
        )
    return summary


def _classify_drift_direction(
    human_label: str,
    baseline_status: BandStatus,
    current_status: BandStatus,
) -> tuple[bool, bool]:
    if baseline_status == current_status:
        return False, False
    expected_stable: BandStatus = (
        "stable_pass" if human_label == "pass" else "stable_reject"
    )
    if current_status == expected_stable:
        return False, True
    if baseline_status == expected_stable:
        return True, False
    if current_status == "unstable":
        return True, False
    return False, False


def _top_shifted_dimension(
    baseline: CaseEvidence,
    current: CaseEvidence,
) -> tuple[str | None, float]:
    base_dims = {d.dimension: d.mean for d in baseline.dimensions}
    best_dim: str | None = None
    best_delta = 0.0
    for dim in current.dimensions:
        if dim.dimension not in base_dims:
            continue
        delta = round(dim.mean - base_dims[dim.dimension], 3)
        if abs(delta) > abs(best_delta):
            best_dim = dim.dimension
            best_delta = delta
    return best_dim, best_delta


def _join_ids(ids: list[str]) -> str:
    return ", ".join(ids) if ids else "none"


def _render_case_detail(case: CaseEvidence) -> list[str]:
    lines = [
        f"### {case.case_id} (`{case.band_status}` — `{case.reviewer_signal}`)",
        "",
        f"- **Human label:** `{case.human_label}` | **Format:** `{case.format_type or '-'}` | **Verdicts:** {', '.join(case.verdicts)}",
        f"- **Scores:** {case.scores} (`mean={case.mean_score:.2f}`, `median={case.median_score:.2f}`, `spread={case.spread}`, `stdev={case.stdev:.2f}`, `Δ24={case.distance_to_threshold:+.2f}`)",
        f"- **Reject cause:** `{case.reject_cause}` | **Models:** {', '.join(case.models_used) or 'none'} (`model_mix={str(case.model_mix_detected).lower()}`)",
        f"- **Spend:** initial `${case.initial_usd:.6f}` + extra `${case.extra_usd:.6f}` = `${case.total_usd:.6f}` (`{case.extra_repeats_run}` extra repeat(s))",
        f"- **Reviewer note:** {case.reviewer_note}",
    ]
    if case.floor_failures:
        failure_items = "; ".join(
            f"`{f.dimension}` failed {f.fail_count}/{f.total_draws} draws (scores {f.min_score}..{f.max_score}, floor {f.floor})"
            for f in case.floor_failures
        )
        lines.append(f"- **Named floor failures:** {failure_items}")
    if case.flip_dimensions:
        lines.append(
            f"- **Flip-driving dimensions:** {', '.join(f'`{d}`' for d in case.flip_dimensions)}"
        )

    lines.extend(
        [
            "",
            "| Dimension | Scores | Mean | Spread | Floor | Floor Fails | Flip Driver |",
            "| --- | --- | ---: | ---: | ---: | ---: | --- |",
        ]
    )
    for dim in case.dimensions:
        dim_scores = ", ".join(str(s) for s in dim.scores)
        driver = "YES" if dim.drove_flip else "no"
        lines.append(
            f"| `{dim.dimension}` | [{dim_scores}] | {dim.mean:.2f} | {dim.spread} "
            f"| {dim.floor} | {dim.floor_fail_count}/{len(dim.scores)} | {driver} |"
        )
    lines.append("")
    return lines


def _render_drift_section(drift: DriftReport) -> list[str]:
    lines = [
        "## Drift vs. Baseline",
        "",
        f"- **Baseline date:** {drift.baseline_date} → **Current date:** {drift.current_date}",
        (
            f"- **Models changed:** `{'yes' if drift.model_changed else 'no'}` "
            f"({', '.join(drift.baseline_models) or 'none'} → {', '.join(drift.current_models) or 'none'})"
        ),
        (
            f"- **Band deltas:** stable_pass `{drift.stable_pass_delta:+d}`, "
            f"stable_reject `{drift.stable_reject_delta:+d}`, unstable `{drift.unstable_delta:+d}`"
        ),
        f"- **Overall mean score delta:** `{drift.overall_mean_score_delta:+.3f}` | **Extra USD delta:** `{drift.extra_usd_delta:+.6f}`",
        f"- **Regressions:** {_join_ids(drift.regression_case_ids)} | **Improvements:** {_join_ids(drift.improvement_case_ids)}",
        "",
        "| Case | Label | Mean (Base → Curr) | ΔMean | Status Transition | Top Shifted Dim | Direction |",
        "| --- | --- | --- | ---: | --- | --- | --- |",
    ]
    for row in drift.cases:
        transition = (
            f"`{row.baseline_status}` → `{row.current_status}`"
            if row.status_changed
            else f"`{row.current_status}` (unchanged)"
        )
        top_dim = (
            f"`{row.top_shifted_dimension}` ({row.top_dimension_delta:+.2f})"
            if row.top_shifted_dimension
            else "none"
        )
        direction = (
            "REGRESSION"
            if row.regression
            else ("IMPROVEMENT" if row.improvement else "neutral")
        )
        lines.append(
            f"| {row.case_id} | {row.human_label} "
            f"| {row.baseline_mean:.2f} → {row.current_mean:.2f} "
            f"| {row.mean_score_delta:+.2f} | {transition} | {top_dim} | {direction} |"
        )
    lines.append("")
    return lines


def main(
    traces: Annotated[
        Path,
        typer.Option("--traces", help="Path to recorded JSON judge-trace fixture"),
    ],
    out_dir: Annotated[
        Path,
        typer.Option("--out-dir", help="Directory for Markdown + JSON evidence outputs"),
    ] = Path("evals/reports"),
    stem: Annotated[
        str, typer.Option("--stem", help="Output filename stem (writes <stem>.md and <stem>.json)")
    ] = "calibration-evidence",
    band_low: Annotated[int, typer.Option("--band-low")] = DEFAULT_BAND_LOW,
    band_high: Annotated[int, typer.Option("--band-high")] = DEFAULT_BAND_HIGH,
    extra_repeats: Annotated[int, typer.Option("--extra-repeats")] = DEFAULT_EXTRA_REPEATS,
    max_extra_usd: Annotated[float | None, typer.Option("--max-extra-usd")] = None,
    baseline: Annotated[
        Path | None,
        typer.Option("--baseline", help="Optional prior evidence pack JSON for drift comparison"),
    ] = None,
    overwrite: Annotated[bool, typer.Option("--overwrite")] = False,
) -> None:
    """Build a Markdown + JSON calibration evidence pack from recorded judge traces."""
    root = Path(__file__).resolve().parents[1]
    profile_dir = root / "examples" / "sample-creator"
    baseline_pack = (
        CalibrationEvidencePack.model_validate_json(
            baseline.read_text(encoding="utf-8")
        )
        if baseline is not None
        else None
    )
    pack = build_evidence_pack_from_traces(
        traces,
        profile_dir=profile_dir,
        band_low=band_low,
        band_high=band_high,
        extra_repeats=extra_repeats,
        max_extra_usd=max_extra_usd,
        baseline=baseline_pack,
    )
    md_path, json_path = write_evidence_pack(
        pack, out_dir, stem=stem, overwrite=overwrite
    )
    typer.echo(
        f"cases={pack.band_summary.total_tier2_cases} "
        f"stable_pass={pack.band_summary.stable_pass_count} "
        f"stable_reject={pack.band_summary.stable_reject_count} "
        f"unstable={pack.band_summary.unstable_count} "
        f"extra_calls={pack.cost_summary.extra_calls} "
        f"total_usd={pack.cost_summary.total_usd:.6f} "
        f"md={md_path} json={json_path}"
    )


if __name__ == "__main__":
    typer.run(main)
