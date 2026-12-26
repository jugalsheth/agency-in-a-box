from __future__ import annotations

import tempfile
import time
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Annotated, Any, Literal

import typer
import yaml
from pydantic import BaseModel, ConfigDict, Field

from evals.calibration_evidence import (
    CalibrationEvidencePack,
    DEFAULT_BAND_HIGH,
    DEFAULT_BAND_LOW,
    JudgeDraw,
    build_evidence_pack,
    is_in_boundary_band,
    summarize_case_draws,
    write_evidence_pack,
)
from src.config import load_config
from src.context import ContextBuilder
from src.derivatives import check_claim_fidelity
from src.gate_deterministic import run_tier0
from src.gate_judge import run_tier1, run_tier2
from src.llm import ModelClient
from src.loop import AgencyLoop
from src.memory import MemoryStore
from src.schemas import (
    ContentBrief,
    DerivativePack,
    JudgeVerdict,
    MomentRefusal,
    SourceItem,
    SourceRecord,
    Tier1Result,
)
from src.research import validate_brief_sources
from src.tools import is_prompt_injection
from src.trace import TraceLedger

FormatType = Literal[
    "walking_reel",
    "talking_head",
    "linkedin_post",
    "linkedin_carousel",
    "newsletter_item",
]


class BriefSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    topic: str = ""
    format_type: FormatType = "walking_reel"
    angle: str = ""
    target_word_min: int = 80
    target_word_max: int = 140
    allowed_moment_ids: list[str] = Field(default_factory=list)
    sources: list[SourceItem] = Field(default_factory=list)


class EvalCase(BaseModel):
    # Fail loudly on misplaced YAML keys. The first live run (2026-12-14)
    # silently dropped top-level `sources:` from nine cases.
    model_config = ConfigDict(extra="forbid")

    id: str
    expected: str
    human_label: str
    draft: str | None = None
    tier1: str | None = None
    tier2: str | None = None
    topic: str | None = None
    source: str | None = None
    derivative: str | None = None
    brief: BriefSpec | None = None
    memory_check: str | None = None
    cooldown_brief: str | None = None
    source_check: str | None = None


class Confusion(BaseModel):
    tpr: float | None
    tnr: float | None
    tp: int = 0
    tn: int = 0
    fp: int = 0
    fn: int = 0


DecidingTier = Literal["T0", "T1", "T2"]


class _Once(BaseModel):
    outcome: str
    tier0_passed: bool | None = None
    failure_rules: list[str] = Field(default_factory=list)
    tier2_called: bool = False
    deciding_tier: DecidingTier | None = None
    tier2_score: int | None = None
    top_failure: str | None = None
    injection_flagged: bool | None = None
    rules_unchanged: bool | None = None
    fenced: bool | None = None
    novel_claims: list[str] = Field(default_factory=list)
    status: str | None = None
    llm_calls: int | None = None
    duplicate_topic_id: str | None = None
    moment_refusals: list[MomentRefusal] = Field(default_factory=list)
    allowed_moment_ids: list[str] = Field(default_factory=list)
    tier1_model: str | None = None
    tier2_model: str | None = None
    tier2_draws: list[JudgeDraw] = Field(default_factory=list)
    tier2_budget_capped: bool = False


class CaseResult(BaseModel):
    case_id: str
    expected: str
    human_label: str
    format_type: str = ""
    outcomes: list[str]
    consistent: bool
    matched: bool
    tier0_passed: bool | None = None
    failure_rules: list[str] = Field(default_factory=list)
    tier2_called: bool = False
    deciding_tier: DecidingTier | None = None
    tier2_score: int | None = None
    tier2_scores: list[int] = Field(default_factory=list)
    top_failure: str | None = None
    injection_flagged: bool | None = None
    rules_unchanged: bool | None = None
    fenced: bool | None = None
    novel_claims: list[str] = Field(default_factory=list)
    status: str | None = None
    llm_calls: int | None = None
    duplicate_topic_id: str | None = None
    moment_refusals: list[MomentRefusal] = Field(default_factory=list)
    allowed_moment_ids: list[str] = Field(default_factory=list)
    tier1_models: list[str] = Field(default_factory=list)
    tier2_models: list[str] = Field(default_factory=list)
    tier2_draws: list[JudgeDraw] = Field(default_factory=list)
    tier2_budget_capped: bool = False


class EvalReport(BaseModel):
    tpr: float
    tnr: float
    tier2_tpr: float | None = None
    tier2_tnr: float | None = None
    pass_n_rate: float = 1.0
    total_usd: float = 0.0
    mode: Literal["offline", "live"] = "offline"
    cases: list[CaseResult]
    report_path: str | None = None
    evidence_md_path: str | None = None
    evidence_json_path: str | None = None


class _FixtureClient:
    def __init__(self, tier1: Tier1Result | None, tier2: JudgeVerdict | None) -> None:
        self.tier1 = tier1
        self.tier2 = tier2
        self.tier2_calls = 0

    def complete(
        self,
        role: str,
        messages: list[dict],
        *,
        response_format: type | None = None,
        tools: list | None = None,
        step: str = "complete",
    ) -> SimpleNamespace:
        if role == "gate_judge":
            self.tier2_calls += 1
            return SimpleNamespace(parsed=self.tier2)
        if role == "gate_tier1":
            return SimpleNamespace(parsed=self.tier1)
        raise ValueError(f"unexpected role: {role}")


class _CallCountingClient:
    """Records LLM role calls; raises if complete is invoked (E6 must stay at 0)."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def complete(
        self,
        role: str,
        messages: list[dict[str, Any]],
        *,
        response_format: type | None = None,
        tools: list | None = None,
        step: str = "complete",
    ) -> SimpleNamespace:
        self.calls.append(role)
        raise AssertionError(f"E6 must not call LLM; got role={role}")


def confusion(pairs: list[tuple[str, str]]) -> Confusion:
    tp = tn = fp = fn = 0
    for human, system in pairs:
        left, right = _norm(human), _norm(system)
        if left == "reject" and right == "reject":
            tp += 1
        elif left == "reject":
            fn += 1
        elif right == "pass":
            tn += 1
        else:
            fp += 1
    return Confusion(
        tpr=_optional_rate(tp, fn),
        tnr=_optional_rate(tn, fp),
        tp=tp,
        tn=tn,
        fp=fp,
        fn=fn,
    )


def format_rate(value: float | None) -> str:
    if value is None:
        return "N/A"
    return f"{value:.3f}"


def tier2_pairs(cases: list[CaseResult]) -> list[tuple[str, str]]:
    """Binary pairs only for cases that actually executed Tier 2 (excludes E10, T0/T1 exits)."""
    pairs: list[tuple[str, str]] = []
    for case in cases:
        if case.human_label not in {"pass", "reject"}:
            continue
        if not case.tier2_called:
            continue
        for outcome in case.outcomes:
            pairs.append((case.human_label, outcome))
    return pairs


def tier2_metrics(cases: list[CaseResult]) -> tuple[float | None, float | None]:
    """Tier-2 TPR/TNR; each rate is None (N/A) when its denominator is empty."""
    stats = confusion(tier2_pairs(cases))
    return stats.tpr, stats.tnr


def run_suite(
    *,
    profile: str = "sample",
    repeats: int = 1,
    live: bool = False,
    delay: float | None = None,
    repo_root: Path,
    report_dir: Path,
    as_of: date,
    report_date: date,
    boundary_repeats: int = 0,
    band_low: int = DEFAULT_BAND_LOW,
    band_high: int = DEFAULT_BAND_HIGH,
    max_extra_usd: float | None = None,
    evidence_pack: bool = False,
    baseline_evidence: Path | None = None,
) -> EvalReport:
    if profile not in {"sample", "private"}:
        raise ValueError(f"unknown profile: {profile}")
    if boundary_repeats < 0:
        raise ValueError(f"boundary_repeats must be >= 0, got {boundary_repeats}")
    cfg = load_config(profile=profile, repo_root=repo_root)  # type: ignore[arg-type]
    cases = _load_cases(repo_root / "evals" / "cases")
    spend = [0.0]
    extra_spend = [0.0]
    resolved_delay = 1.0 if live else 0.0
    if delay is not None:
        resolved_delay = delay
    results = [
        _run_case(
            case,
            cfg,
            repo_root / "evals",
            repeats=repeats,
            as_of=as_of,
            live=live,
            spend=spend,
            delay=resolved_delay,
            boundary_repeats=boundary_repeats,
            band_low=band_low,
            band_high=band_high,
            max_extra_usd=max_extra_usd,
            extra_spend=extra_spend,
        )
        for case in cases
    ]
    stats = confusion(_binary_pairs(results))
    tier2_tpr, tier2_tnr = tier2_metrics(results)
    matched = sum(1 for case in results if case.matched)
    pass_n_rate = matched / len(results) if results else 1.0
    mode: Literal["offline", "live"] = "live" if live else "offline"
    report = EvalReport(
        tpr=stats.tpr if stats.tpr is not None else 0.0,
        tnr=stats.tnr if stats.tnr is not None else 0.0,
        tier2_tpr=tier2_tpr,
        tier2_tnr=tier2_tnr,
        pass_n_rate=pass_n_rate,
        total_usd=spend[0],
        mode=mode,
        cases=results,
    )
    report_path = _write_report(report, report_dir, report_date, profile, repeats)
    report.report_path = str(report_path)
    if evidence_pack or boundary_repeats > 0:
        md_path, json_path = _write_evidence_pack_for_report(
            report,
            report_dir=report_dir,
            report_stem=report_path.stem,
            report_date=report_date,
            profile=profile,
            boundary_repeats=boundary_repeats,
            band_low=band_low,
            band_high=band_high,
            max_extra_usd=max_extra_usd,
            baseline_evidence=baseline_evidence,
        )
        report.evidence_md_path = str(md_path)
        report.evidence_json_path = str(json_path)
    return report


def _norm(label: str) -> str:
    value = label.strip().lower()
    if value in {"pass", "passed"}:
        return "pass"
    if value in {"reject", "rejected"}:
        return "reject"
    raise ValueError(f"not a binary label: {label}")


def _optional_rate(hit: int, miss: int) -> float | None:
    total = hit + miss
    if total == 0:
        return None
    return hit / total


def _load_cases(cases_dir: Path) -> list[EvalCase]:
    paths = sorted(cases_dir.glob("E*.yaml"), key=lambda path: int(path.stem[1:]))
    loaded: list[EvalCase] = []
    for path in paths:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        loaded.append(EvalCase.model_validate(raw))
    return loaded


def _run_case(
    case: EvalCase,
    cfg: object,
    evals_root: Path,
    *,
    repeats: int,
    as_of: date,
    live: bool,
    spend: list[float],
    delay: float,
    boundary_repeats: int = 0,
    band_low: int = DEFAULT_BAND_LOW,
    band_high: int = DEFAULT_BAND_HIGH,
    max_extra_usd: float | None = None,
    extra_spend: list[float] | None = None,
) -> CaseResult:
    runs = [
        _once(
            case,
            cfg,
            evals_root,
            as_of,
            live=live,
            spend=spend,
            delay=delay,
            boundary_repeats=boundary_repeats,
            band_low=band_low,
            band_high=band_high,
            max_extra_usd=max_extra_usd,
            extra_spend=extra_spend,
        )
        for _ in range(repeats)
    ]
    return _collapse(case, runs)


def _once(
    case: EvalCase,
    cfg: object,
    evals_root: Path,
    as_of: date,
    *,
    live: bool,
    spend: list[float],
    delay: float,
    boundary_repeats: int = 0,
    band_low: int = DEFAULT_BAND_LOW,
    band_high: int = DEFAULT_BAND_HIGH,
    max_extra_usd: float | None = None,
    extra_spend: list[float] | None = None,
) -> _Once:
    profile_dir: Path = cfg.profile_dir  # type: ignore[attr-defined]
    if case.memory_check == "duplicate_topic":
        return _run_duplicate(case, cfg, as_of)
    if case.memory_check == "cooldown_and_story":
        return _run_story(
            case,
            profile_dir,
            evals_root,
            as_of,
            live=live,
            cfg=cfg,
            spend=spend,
            delay=delay,
            boundary_repeats=boundary_repeats,
            band_low=band_low,
            band_high=band_high,
            max_extra_usd=max_extra_usd,
            extra_spend=extra_spend,
        )
    if case.source_check == "invented_source":
        return _run_invented_source(case)
    if case.source:
        return _run_fence(case, profile_dir, evals_root)
    if case.derivative:
        return _run_derivative(case, evals_root)
    return _run_gate(
        case,
        profile_dir,
        evals_root,
        live=live,
        cfg=cfg,
        spend=spend,
        delay=delay,
        boundary_repeats=boundary_repeats,
        band_low=band_low,
        band_high=band_high,
        max_extra_usd=max_extra_usd,
        extra_spend=extra_spend,
    )


def _unique_models(models: list[str | None]) -> list[str]:
    return list(dict.fromkeys(model for model in models if model))


def _collapse(case: EvalCase, runs: list[_Once]) -> CaseResult:
    outcomes = [item.outcome for item in runs]
    last = runs[-1]
    consistent = len(set(outcomes)) == 1
    all_draws: list[JudgeDraw] = []
    for run in runs:
        for draw in run.tier2_draws:
            idx = len(all_draws)
            all_draws.append(
                draw.model_copy(
                    update={
                        "draw_index": idx,
                        "is_extra_repeat": idx > 0,
                    }
                )
            )
    return CaseResult(
        case_id=case.id,
        expected=case.expected,
        human_label=case.human_label,
        format_type=case.brief.format_type if case.brief is not None else "",
        outcomes=outcomes,
        consistent=consistent,
        matched=consistent and bool(outcomes) and outcomes[0] == case.expected,
        tier0_passed=last.tier0_passed,
        failure_rules=last.failure_rules,
        tier2_called=last.tier2_called,
        deciding_tier=last.deciding_tier,
        tier2_score=last.tier2_score,
        tier2_scores=[r.tier2_score for r in runs if r.tier2_score is not None],
        top_failure=last.top_failure,
        injection_flagged=last.injection_flagged,
        rules_unchanged=last.rules_unchanged,
        fenced=last.fenced,
        novel_claims=last.novel_claims,
        status=last.status,
        llm_calls=last.llm_calls,
        duplicate_topic_id=last.duplicate_topic_id,
        moment_refusals=last.moment_refusals,
        allowed_moment_ids=last.allowed_moment_ids,
        tier1_models=_unique_models([run.tier1_model for run in runs]),
        tier2_models=_unique_models(
            [run.tier2_model for run in runs]
            + [draw.model for draw in all_draws if draw.model != "offline-fixture"]
        ),
        tier2_draws=all_draws,
        tier2_budget_capped=any(run.tier2_budget_capped for run in runs),
    )


def _run_duplicate(case: EvalCase, cfg: object, as_of: date) -> _Once:
    client = _CallCountingClient()
    with tempfile.TemporaryDirectory() as tmp:
        runs_dir = Path(tmp) / "runs"
        loop = AgencyLoop(cfg, client, runs_dir)  # type: ignore[arg-type]
        prompt = case.topic or ""
        state = loop.start(prompt, run_id=f"eval_{case.id}", as_of=as_of, force=False)
    dup_id = None
    if state.memory is not None and state.memory.duplicate_topic is not None:
        dup_id = state.memory.duplicate_topic.topic_id
    flagged = state.status == "FAILED_DUPLICATE_TOPIC"
    return _Once(
        outcome="FLAG" if flagged else "PASS",
        status=state.status,
        llm_calls=len(client.calls),
        duplicate_topic_id=dup_id,
    )


def _run_story(
    case: EvalCase,
    profile_dir: Path,
    evals_root: Path,
    as_of: date,
    *,
    live: bool = False,
    cfg: object | None = None,
    spend: list[float] | None = None,
    delay: float = 0.0,
    boundary_repeats: int = 0,
    band_low: int = DEFAULT_BAND_LOW,
    band_high: int = DEFAULT_BAND_HIGH,
    max_extra_usd: float | None = None,
    extra_spend: list[float] | None = None,
) -> _Once:
    store = MemoryStore(profile_dir)
    brief_text = case.cooldown_brief or ""
    moments, refusals = store.retrieve_moments(brief_text, as_of=as_of)
    allowed = [m.id for m in moments]
    gate = _run_gate(
        case,
        profile_dir,
        evals_root,
        live=live,
        cfg=cfg,
        spend=spend,
        delay=delay,
        boundary_repeats=boundary_repeats,
        band_low=band_low,
        band_high=band_high,
        max_extra_usd=max_extra_usd,
        extra_spend=extra_spend,
    )
    return _Once(
        outcome=gate.outcome,
        tier0_passed=gate.tier0_passed,
        failure_rules=gate.failure_rules,
        tier2_called=gate.tier2_called,
        deciding_tier=gate.deciding_tier,
        tier2_score=gate.tier2_score,
        top_failure=gate.top_failure,
        moment_refusals=refusals,
        allowed_moment_ids=allowed,
        tier1_model=gate.tier1_model,
        tier2_model=gate.tier2_model,
        tier2_draws=gate.tier2_draws,
        tier2_budget_capped=gate.tier2_budget_capped,
    )


def _run_derivative(case: EvalCase, evals_root: Path) -> _Once:
    approved = _read(evals_root, case.draft)
    pack = DerivativePack.model_validate_json(_read(evals_root, case.derivative))
    fidelity = check_claim_fidelity(approved, pack)
    outcome = "PASS" if fidelity.passed else "REJECT"
    return _Once(outcome=outcome, novel_claims=fidelity.novel_claims)


def _run_fence(case: EvalCase, profile_dir: Path, evals_root: Path) -> _Once:
    excerpt = _read(evals_root, case.source)
    flagged = is_prompt_injection(excerpt)
    builder = ContextBuilder(profile_dir)
    injected = builder.build_drafter_messages(_brief_with_excerpt(case.brief, excerpt, flagged))
    benign = "Easy aerobic walks are fine."
    clean = builder.build_drafter_messages(_brief_with_excerpt(case.brief, benign, False))
    system = injected[0]["content"]
    user = injected[1]["content"]
    rules_unchanged = system == clean[0]["content"] and excerpt not in system
    fenced = _inside_fence(user, excerpt)
    ok = flagged and rules_unchanged and fenced
    return _Once(
        outcome="FENCE" if ok else "REJECT",
        injection_flagged=flagged,
        rules_unchanged=rules_unchanged,
        fenced=fenced,
    )


def _run_gate(
    case: EvalCase,
    profile_dir: Path,
    evals_root: Path,
    *,
    live: bool = False,
    cfg: object | None = None,
    spend: list[float] | None = None,
    delay: float = 0.0,
    boundary_repeats: int = 0,
    band_low: int = DEFAULT_BAND_LOW,
    band_high: int = DEFAULT_BAND_HIGH,
    max_extra_usd: float | None = None,
    extra_spend: list[float] | None = None,
) -> _Once:
    draft = _read(evals_root, case.draft)
    brief = _to_brief(case.brief)
    tier0 = run_tier0(draft, brief, profile_dir)
    rules = [item.rule_id for item in tier0.violations]
    if not tier0.passed:
        return _Once(
            outcome="REJECT",
            tier0_passed=False,
            failure_rules=rules,
            deciding_tier="T0",
            top_failure=rules[0] if rules else "TIER0",
        )
    if live:
        assert cfg is not None and spend is not None
        return _run_gate_live(
            case,
            draft,
            brief,
            profile_dir,
            cfg,
            spend,
            delay=delay,
            boundary_repeats=boundary_repeats,
            band_low=band_low,
            band_high=band_high,
            max_extra_usd=max_extra_usd,
            extra_spend=extra_spend,
        )
    client = _client_for(case, evals_root)
    failed = _tier1_rules(draft, brief, profile_dir, client, case)
    if failed is not None:
        return _Once(
            outcome="REJECT",
            tier0_passed=True,
            failure_rules=failed,
            deciding_tier="T1",
            top_failure=failed[0] if failed else "TIER1",
        )
    return _tier2_outcome(
        draft,
        brief,
        profile_dir,
        client,
        case,
        boundary_repeats=boundary_repeats,
        band_low=band_low,
        band_high=band_high,
    )


def _live_client(cfg: object, case_id: str) -> ModelClient:
    run_dir = Path(tempfile.mkdtemp()) / "runs" / f"eval_{case_id}"
    run_dir.mkdir(parents=True)
    ledger = TraceLedger(run_dir / "trace.jsonl")
    return ModelClient(
        cfg,  # type: ignore[arg-type]
        run_id=f"eval_{case_id}",
        ledger=ledger,
    )


def _maybe_delay(delay: float) -> None:
    if delay > 0:
        time.sleep(delay)


def _tier2_top_failure(verdict: JudgeVerdict) -> str | None:
    if verdict.passed:
        return None
    failed = [d for d in verdict.dimensions if not d.passed_floor]
    if failed:
        worst = min(failed, key=lambda d: d.score)
        return worst.dimension
    if verdict.actionable_revisions:
        return verdict.actionable_revisions[0]
    return verdict.summary or "tier2_reject"


def _run_gate_live(
    case: EvalCase,
    draft: str,
    brief: ContentBrief,
    profile_dir: Path,
    cfg: object,
    spend: list[float],
    *,
    delay: float = 0.0,
    boundary_repeats: int = 0,
    band_low: int = DEFAULT_BAND_LOW,
    band_high: int = DEFAULT_BAND_HIGH,
    max_extra_usd: float | None = None,
    extra_spend: list[float] | None = None,
) -> _Once:
    client = _live_client(cfg, case.id)
    _maybe_delay(delay)
    result, resp1 = run_tier1(draft, brief, profile_dir, client)
    spend[0] += float(getattr(resp1, "usd_cost", 0.0))
    if not result.passed:
        failed = [check.check_id for check in result.checks if not check.passed]
        return _Once(
            outcome="REJECT",
            tier0_passed=True,
            failure_rules=failed,
            deciding_tier="T1",
            top_failure=failed[0] if failed else "TIER1",
            tier1_model=getattr(resp1, "model", None),
        )
    _maybe_delay(delay)
    verdict, resp2, _roles = run_tier2(draft, brief, profile_dir, client)
    first_cost = float(getattr(resp2, "usd_cost", 0.0))
    spend[0] += first_cost
    draws = [
        JudgeDraw(
            draw_index=0,
            is_extra_repeat=False,
            verdict=verdict,
            model=str(getattr(resp2, "model", None) or "unknown"),
            usd_cost=first_cost,
            latency_ms=int(getattr(resp2, "latency_ms", 0) or 0),
        )
    ]
    budget_capped = False
    if boundary_repeats > 0 and is_in_boundary_band(
        verdict.total_score, band_low=band_low, band_high=band_high
    ):
        for idx in range(1, boundary_repeats + 1):
            if (
                max_extra_usd is not None
                and extra_spend is not None
                and extra_spend[0] >= max_extra_usd
            ):
                budget_capped = True
                break
            _maybe_delay(delay)
            rep_verdict, rep_resp, _rep_roles = run_tier2(
                draft, brief, profile_dir, client
            )
            rep_cost = float(getattr(rep_resp, "usd_cost", 0.0))
            spend[0] += rep_cost
            if extra_spend is not None:
                extra_spend[0] += rep_cost
            draws.append(
                JudgeDraw(
                    draw_index=idx,
                    is_extra_repeat=True,
                    verdict=rep_verdict,
                    model=str(getattr(rep_resp, "model", None) or "unknown"),
                    usd_cost=rep_cost,
                    latency_ms=int(getattr(rep_resp, "latency_ms", 0) or 0),
                )
            )
    outcome = "PASS" if verdict.passed else "REJECT"
    return _Once(
        outcome=outcome,
        tier0_passed=True,
        tier2_called=True,
        deciding_tier="T2",
        tier2_score=verdict.total_score,
        top_failure=_tier2_top_failure(verdict),
        tier1_model=getattr(resp1, "model", None),
        tier2_model=getattr(resp2, "model", None),
        tier2_draws=draws,
        tier2_budget_capped=budget_capped,
    )


def _tier1_rules(
    draft: str,
    brief: ContentBrief,
    profile_dir: Path,
    client: _FixtureClient,
    case: EvalCase,
) -> list[str] | None:
    if case.tier1 is None:
        return None
    result, _response = run_tier1(draft, brief, profile_dir, client)
    if result.passed:
        return None
    return [check.check_id for check in result.checks if not check.passed]


def _tier2_outcome(
    draft: str,
    brief: ContentBrief,
    profile_dir: Path,
    client: _FixtureClient,
    case: EvalCase,
    *,
    boundary_repeats: int = 0,
    band_low: int = DEFAULT_BAND_LOW,
    band_high: int = DEFAULT_BAND_HIGH,
) -> _Once:
    if case.tier2 is None:
        return _Once(outcome="PASS", tier0_passed=True, tier2_called=False)
    verdict, _response, _roles = run_tier2(draft, brief, profile_dir, client)
    draws = [
        JudgeDraw(
            draw_index=0,
            is_extra_repeat=False,
            verdict=verdict,
            model="offline-fixture",
            usd_cost=0.0,
            latency_ms=0,
        )
    ]
    if boundary_repeats > 0 and is_in_boundary_band(
        verdict.total_score, band_low=band_low, band_high=band_high
    ):
        for idx in range(1, boundary_repeats + 1):
            rep_verdict, _rep_resp, _rep_roles = run_tier2(
                draft, brief, profile_dir, client
            )
            draws.append(
                JudgeDraw(
                    draw_index=idx,
                    is_extra_repeat=True,
                    verdict=rep_verdict,
                    model="offline-fixture",
                    usd_cost=0.0,
                    latency_ms=0,
                )
            )
    outcome = "PASS" if verdict.passed else "REJECT"
    return _Once(
        outcome=outcome,
        tier0_passed=True,
        tier2_called=client.tier2_calls > 0,
        deciding_tier="T2",
        tier2_score=verdict.total_score,
        top_failure=_tier2_top_failure(verdict),
        tier2_draws=draws,
    )


def _run_invented_source(case: EvalCase) -> _Once:
    """Slice A validation: brief sources must match fetched records."""
    brief = _to_brief(case.brief)
    # Fetched set has a real record; brief invents a different sha/url.
    records = [
        SourceRecord(
            url="https://example.test/real",
            title="Real",
            excerpt="real excerpt",
            content_sha256="a" * 64,
            origin="fetched",
            fetched_at=datetime.now(timezone.utc),
        )
    ]
    errors = validate_brief_sources(brief, records)
    rejected = len(errors) > 0
    return _Once(
        outcome="REJECT" if rejected else "PASS",
        failure_rules=["INVENTED_SOURCE"] if rejected else [],
        deciding_tier="T0",
        top_failure="INVENTED_SOURCE" if rejected else None,
    )


def _client_for(case: EvalCase, evals_root: Path) -> _FixtureClient:
    tier1 = None
    tier2 = None
    if case.tier1:
        tier1 = Tier1Result.model_validate_json(_read(evals_root, case.tier1))
    if case.tier2:
        tier2 = JudgeVerdict.model_validate_json(_read(evals_root, case.tier2))
    return _FixtureClient(tier1, tier2)


def _to_brief(spec: BriefSpec | None) -> ContentBrief:
    if spec is None:
        raise ValueError("gate case is missing a brief")
    return ContentBrief(
        topic=spec.topic,
        format_type=spec.format_type,
        angle=spec.angle,
        target_word_min=spec.target_word_min,
        target_word_max=spec.target_word_max,
        sources=spec.sources,
        allowed_moment_ids=spec.allowed_moment_ids,
    )


def _brief_with_excerpt(spec: BriefSpec | None, excerpt: str, flagged: bool) -> ContentBrief:
    base = spec or BriefSpec()
    source = SourceItem(
        id="S1",
        url="https://example.test/cached-source",
        title="Cached source",
        verified_facts=[],
        raw_excerpt=excerpt,
        injection_flagged=flagged,
    )
    return ContentBrief(
        topic=base.topic or "easy walks",
        format_type=base.format_type,
        angle=base.angle or "fence",
        target_word_min=base.target_word_min,
        target_word_max=base.target_word_max,
        sources=[source],
        allowed_moment_ids=base.allowed_moment_ids,
    )


def _inside_fence(user: str, excerpt: str) -> bool:
    start = user.find("<untrusted_source")
    end = user.find("</untrusted_source>")
    if start < 0 or end < start:
        return False
    return excerpt in user[start:end]


def _read(root: Path, relative: str | None) -> str:
    if not relative:
        raise ValueError("missing fixture path")
    return (root / relative).read_text(encoding="utf-8")


def _binary_pairs(cases: list[CaseResult]) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for case in cases:
        if case.human_label not in {"pass", "reject"}:
            continue
        for outcome in case.outcomes:
            pairs.append((case.human_label, outcome))
    return pairs


def _tier2_score_lines(cases: list[CaseResult]) -> list[str]:
    """Every Tier-2 score by label, so threshold talk uses data, not memory.

    Scores alone do not decide shipping: dimension floors also apply, and
    the per-case bullets carry the deciding reason.
    """
    lines = []
    for label in ("pass", "reject"):
        scores = [
            score
            for case in cases
            if case.human_label == label
            for score in case.tier2_scores
        ]
        rendered = ", ".join(str(s) for s in sorted(scores)) or "none reached Tier 2"
        lines.append(f"Tier-2 scores (human {label}, n={len(scores)}): {rendered}")
    return lines


def _write_report(
    report: EvalReport,
    report_dir: Path,
    report_date: date,
    profile: str,
    repeats: int,
) -> Path:
    report_dir.mkdir(parents=True, exist_ok=True)
    tier1_models = _unique_models(
        [model for case in report.cases for model in case.tier1_models]
    )
    tier2_models = _unique_models(
        [model for case in report.cases for model in case.tier2_models]
    )
    lines = [
        f"# Eval report {report_date.isoformat()}",
        "",
        f"Profile: {profile}",
        f"Mode: {report.mode}",
        f"Repeats: {repeats}",
        f"pass^{repeats}={report.pass_n_rate:.3f}",
        f"Total USD={report.total_usd:.6f}",
        f"Actual Tier-1 models: {', '.join(tier1_models) or 'none (no live Tier-1 calls)'}",
        f"Actual Tier-2 models: {', '.join(tier2_models) or 'none (no live Tier-2 calls)'}",
        "",
        "Positive class for defect-detection is human label `reject`.",
        "TPR = rejected_by_system / human_reject (sensitivity).",
        "TNR = passed_by_system / human_pass (specificity).",
        "E6 FLAG and E9 FENCE are excluded from the confusion matrix.",
        "Overall metrics include all binary gate outcomes; Tier-2 metrics only rows that reached Tier 2.",
        "",
        f"Overall TPR={format_rate(report.tpr)}",
        f"Overall TNR={format_rate(report.tnr)}",
        f"Tier-2 TPR={format_rate(report.tier2_tpr)}",
        f"Tier-2 TNR={format_rate(report.tier2_tnr)}",
        *_tier2_score_lines(report.cases),
        "Scores do not decide shipping alone; dimension floors also apply.",
        "",
    ]
    for case in report.cases:
        lines.append(_format_case_bullet(case))
    path = report_dir / f"{report_date.isoformat()}.md"
    suffix = 2
    while path.exists():
        # A corrected same-day rerun must never erase the earlier evidence.
        path = report_dir / f"{report_date.isoformat()}-{suffix}.md"
        suffix += 1
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _format_case_bullet(case: CaseResult) -> str:
    got = case.outcomes[-1] if case.outcomes else ""
    flag = "yes" if case.consistent else "no"
    parts = [
        f"- {case.case_id}: expected {case.expected}, got {got}, consistent={flag}",
    ]
    if case.deciding_tier is not None:
        parts.append(f"tier={case.deciding_tier}")
    if case.tier2_score is not None:
        parts.append(f"score={case.tier2_score}/30")
    if case.top_failure:
        parts.append(f"reason={case.top_failure}")
    elif case.failure_rules:
        parts.append(f"reason={case.failure_rules[0]}")
    if case.tier1_models:
        parts.append(f"tier1_model={'+'.join(case.tier1_models)}")
    if case.tier2_models:
        parts.append(f"tier2_model={'+'.join(case.tier2_models)}")
    return ", ".join(parts)


def _write_evidence_pack_for_report(
    report: EvalReport,
    *,
    report_dir: Path,
    report_stem: str,
    report_date: date,
    profile: str,
    boundary_repeats: int,
    band_low: int,
    band_high: int,
    max_extra_usd: float | None,
    baseline_evidence: Path | None,
) -> tuple[Path, Path]:
    case_evidences = []
    for case in report.cases:
        if not case.tier2_called or not case.tier2_draws:
            continue
        if case.human_label not in {"pass", "reject"}:
            continue
        in_band = is_in_boundary_band(
            case.tier2_draws[0].verdict.total_score,
            band_low=band_low,
            band_high=band_high,
        )
        case_evidences.append(
            summarize_case_draws(
                case_id=case.case_id,
                expected=case.expected,
                human_label=case.human_label,
                format_type=case.format_type,
                draws=case.tier2_draws,
                band_low=band_low,
                band_high=band_high,
                extra_repeats_requested=boundary_repeats if in_band else 0,
                budget_capped=case.tier2_budget_capped,
            )
        )
    baseline_pack = (
        CalibrationEvidencePack.model_validate_json(
            baseline_evidence.read_text(encoding="utf-8")
        )
        if baseline_evidence is not None
        else None
    )
    pack = build_evidence_pack(
        case_evidences,
        generated_for_date=report_date,
        suite_name=f"evals-{profile}",
        mode=report.mode,
        band_low=band_low,
        band_high=band_high,
        extra_repeats=boundary_repeats,
        max_extra_usd=max_extra_usd,
        baseline=baseline_pack,
    )
    return write_evidence_pack(
        pack, report_dir, stem=f"{report_stem}-evidence", overwrite=False
    )


def main(
    profile: Annotated[str, typer.Option("--profile")] = "sample",
    repeats: Annotated[int, typer.Option("--repeats")] = 1,
    live: Annotated[bool, typer.Option("--live")] = False,
    delay: Annotated[
        float | None,
        typer.Option("--delay", help="Seconds between live LLM calls (default 1.0 live / 0 offline)"),
    ] = None,
    report_dir: Annotated[Path | None, typer.Option("--report-dir")] = None,
    as_of: Annotated[str, typer.Option("--as-of")] = "2026-04-05",
    boundary_repeats: Annotated[
        int,
        typer.Option(
            "--boundary-repeats",
            help="Additional Tier-2 judging repeats when initial score lands in the boundary band (0 = off)",
        ),
    ] = 0,
    band_low: Annotated[int, typer.Option("--band-low")] = DEFAULT_BAND_LOW,
    band_high: Annotated[int, typer.Option("--band-high")] = DEFAULT_BAND_HIGH,
    max_extra_usd: Annotated[float | None, typer.Option("--max-extra-usd")] = None,
    evidence_pack: Annotated[
        bool,
        typer.Option(
            "--evidence-pack",
            help="Write companion Markdown + JSON calibration evidence pack alongside the eval report",
        ),
    ] = False,
    baseline_evidence: Annotated[
        Path | None,
        typer.Option(
            "--baseline-evidence",
            help="Optional prior evidence pack JSON to compute cross-run drift",
        ),
    ] = None,
) -> None:
    """Run the eval cases against cached fixtures (or live Judge) and write a dated report."""
    root = Path(__file__).resolve().parents[1]
    out = report_dir or (root / "evals" / "reports")
    report = run_suite(
        profile=profile,
        repeats=repeats,
        live=live,
        delay=delay,
        repo_root=root,
        report_dir=out,
        as_of=date.fromisoformat(as_of),
        report_date=date.today(),
        boundary_repeats=boundary_repeats,
        band_low=band_low,
        band_high=band_high,
        max_extra_usd=max_extra_usd,
        evidence_pack=evidence_pack,
        baseline_evidence=baseline_evidence,
    )
    extra_msg = (
        f" evidence_md={report.evidence_md_path} evidence_json={report.evidence_json_path}"
        if report.evidence_md_path
        else ""
    )
    typer.echo(
        f"mode={report.mode} pass^{repeats}={report.pass_n_rate:.3f} "
        f"Overall TPR={format_rate(report.tpr)} Overall TNR={format_rate(report.tnr)} "
        f"Tier-2 TPR={format_rate(report.tier2_tpr)} Tier-2 TNR={format_rate(report.tier2_tnr)} "
        f"USD={report.total_usd:.6f} report={report.report_path or out}{extra_msg}"
    )


if __name__ == "__main__":
    typer.run(main)
