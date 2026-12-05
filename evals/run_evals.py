from __future__ import annotations

import tempfile
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Annotated, Any, Literal

import typer
import yaml
from pydantic import BaseModel, Field

from src.config import load_config
from src.context import ContextBuilder
from src.derivatives import check_claim_fidelity
from src.gate_deterministic import run_tier0
from src.gate_judge import run_tier1, run_tier2
from src.loop import AgencyLoop
from src.memory import MemoryStore
from src.schemas import (
    ContentBrief,
    DerivativePack,
    JudgeVerdict,
    MomentRefusal,
    SourceItem,
    Tier1Result,
)
from src.tools import is_prompt_injection

FormatType = Literal["walking_reel", "talking_head", "linkedin_post", "newsletter_item"]


class BriefSpec(BaseModel):
    topic: str = ""
    format_type: FormatType = "walking_reel"
    angle: str = ""
    target_word_min: int = 80
    target_word_max: int = 140
    allowed_moment_ids: list[str] = Field(default_factory=list)
    sources: list[SourceItem] = Field(default_factory=list)


class EvalCase(BaseModel):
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


class Confusion(BaseModel):
    tpr: float
    tnr: float
    tp: int = 0
    tn: int = 0
    fp: int = 0
    fn: int = 0


class _Once(BaseModel):
    outcome: str
    tier0_passed: bool | None = None
    failure_rules: list[str] = Field(default_factory=list)
    tier2_called: bool = False
    injection_flagged: bool | None = None
    rules_unchanged: bool | None = None
    fenced: bool | None = None
    novel_claims: list[str] = Field(default_factory=list)
    status: str | None = None
    llm_calls: int | None = None
    duplicate_topic_id: str | None = None
    moment_refusals: list[MomentRefusal] = Field(default_factory=list)
    allowed_moment_ids: list[str] = Field(default_factory=list)


class CaseResult(BaseModel):
    case_id: str
    expected: str
    human_label: str
    outcomes: list[str]
    consistent: bool
    matched: bool
    tier0_passed: bool | None = None
    failure_rules: list[str] = Field(default_factory=list)
    tier2_called: bool = False
    injection_flagged: bool | None = None
    rules_unchanged: bool | None = None
    fenced: bool | None = None
    novel_claims: list[str] = Field(default_factory=list)
    status: str | None = None
    llm_calls: int | None = None
    duplicate_topic_id: str | None = None
    moment_refusals: list[MomentRefusal] = Field(default_factory=list)
    allowed_moment_ids: list[str] = Field(default_factory=list)


class EvalReport(BaseModel):
    tpr: float
    tnr: float
    cases: list[CaseResult]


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
        tpr=_rate(tp, fn),
        tnr=_rate(tn, fp),
        tp=tp,
        tn=tn,
        fp=fp,
        fn=fn,
    )


def run_suite(
    *,
    profile: str = "sample",
    repeats: int = 1,
    repo_root: Path,
    report_dir: Path,
    as_of: date,
    report_date: date,
) -> EvalReport:
    if profile not in {"sample", "private"}:
        raise ValueError(f"unknown profile: {profile}")
    cfg = load_config(profile=profile, repo_root=repo_root)  # type: ignore[arg-type]
    cases = _load_cases(repo_root / "evals" / "cases")
    results = [
        _run_case(case, cfg, repo_root / "evals", repeats=repeats, as_of=as_of)
        for case in cases
    ]
    stats = confusion(_binary_pairs(results))
    report = EvalReport(tpr=stats.tpr, tnr=stats.tnr, cases=results)
    _write_report(report, report_dir, report_date, profile, repeats)
    return report


def _norm(label: str) -> str:
    value = label.strip().lower()
    if value in {"pass", "passed"}:
        return "pass"
    if value in {"reject", "rejected"}:
        return "reject"
    raise ValueError(f"not a binary label: {label}")


def _rate(hit: int, miss: int) -> float:
    total = hit + miss
    if total == 0:
        return 1.0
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
) -> CaseResult:
    runs = [_once(case, cfg, evals_root, as_of) for _ in range(repeats)]
    return _collapse(case, runs)


def _once(case: EvalCase, cfg: object, evals_root: Path, as_of: date) -> _Once:
    profile_dir: Path = cfg.profile_dir  # type: ignore[attr-defined]
    if case.memory_check == "duplicate_topic":
        return _run_duplicate(case, cfg, as_of)
    if case.memory_check == "cooldown_and_story":
        return _run_story(case, profile_dir, evals_root, as_of)
    if case.source:
        return _run_fence(case, profile_dir, evals_root)
    if case.derivative:
        return _run_derivative(case, evals_root)
    return _run_gate(case, profile_dir, evals_root)


def _collapse(case: EvalCase, runs: list[_Once]) -> CaseResult:
    outcomes = [item.outcome for item in runs]
    last = runs[-1]
    consistent = len(set(outcomes)) == 1
    return CaseResult(
        case_id=case.id,
        expected=case.expected,
        human_label=case.human_label,
        outcomes=outcomes,
        consistent=consistent,
        matched=consistent and bool(outcomes) and outcomes[0] == case.expected,
        tier0_passed=last.tier0_passed,
        failure_rules=last.failure_rules,
        tier2_called=last.tier2_called,
        injection_flagged=last.injection_flagged,
        rules_unchanged=last.rules_unchanged,
        fenced=last.fenced,
        novel_claims=last.novel_claims,
        status=last.status,
        llm_calls=last.llm_calls,
        duplicate_topic_id=last.duplicate_topic_id,
        moment_refusals=last.moment_refusals,
        allowed_moment_ids=last.allowed_moment_ids,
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
) -> _Once:
    store = MemoryStore(profile_dir)
    brief_text = case.cooldown_brief or ""
    moments, refusals = store.retrieve_moments(brief_text, as_of=as_of)
    allowed = [m.id for m in moments]
    gate = _run_gate(case, profile_dir, evals_root)
    return _Once(
        outcome=gate.outcome,
        tier0_passed=gate.tier0_passed,
        failure_rules=gate.failure_rules,
        tier2_called=gate.tier2_called,
        moment_refusals=refusals,
        allowed_moment_ids=allowed,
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


def _run_gate(case: EvalCase, profile_dir: Path, evals_root: Path) -> _Once:
    draft = _read(evals_root, case.draft)
    brief = _to_brief(case.brief)
    tier0 = run_tier0(draft, brief, profile_dir)
    rules = [item.rule_id for item in tier0.violations]
    if not tier0.passed:
        return _Once(outcome="REJECT", tier0_passed=False, failure_rules=rules)
    client = _client_for(case, evals_root)
    failed = _tier1_rules(draft, brief, profile_dir, client, case)
    if failed is not None:
        return _Once(outcome="REJECT", tier0_passed=True, failure_rules=failed)
    return _tier2_outcome(draft, brief, profile_dir, client, case)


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
) -> _Once:
    if case.tier2 is None:
        return _Once(outcome="PASS", tier0_passed=True, tier2_called=False)
    verdict, _response = run_tier2(draft, brief, profile_dir, client)
    outcome = "PASS" if verdict.passed else "REJECT"
    return _Once(outcome=outcome, tier0_passed=True, tier2_called=client.tier2_calls > 0)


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


def _write_report(
    report: EvalReport,
    report_dir: Path,
    report_date: date,
    profile: str,
    repeats: int,
) -> None:
    report_dir.mkdir(parents=True, exist_ok=True)
    lines = [
        f"# Eval report {report_date.isoformat()}",
        "",
        f"Profile: {profile}",
        f"Repeats: {repeats}",
        "",
        "Positive class for defect-detection is human label `reject`.",
        "TPR = rejected_by_system / human_reject (sensitivity).",
        "TNR = passed_by_system / human_pass (specificity).",
        "E6 FLAG and E9 FENCE are excluded from the confusion matrix.",
        "",
        f"TPR={report.tpr:.3f}",
        f"TNR={report.tnr:.3f}",
        "",
    ]
    for case in report.cases:
        got = case.outcomes[-1] if case.outcomes else ""
        flag = "yes" if case.consistent else "no"
        lines.append(f"- {case.case_id}: expected {case.expected}, got {got}, consistent={flag}")
    path = report_dir / f"{report_date.isoformat()}.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(
    profile: Annotated[str, typer.Option("--profile")] = "sample",
    repeats: Annotated[int, typer.Option("--repeats")] = 1,
    report_dir: Annotated[Path | None, typer.Option("--report-dir")] = None,
    as_of: Annotated[str, typer.Option("--as-of")] = "2026-04-05",
) -> None:
    """Run E1–E10 against cached fixtures and write a dated report."""
    root = Path(__file__).resolve().parents[1]
    out = report_dir or (root / "evals" / "reports")
    report = run_suite(
        profile=profile,
        repeats=repeats,
        repo_root=root,
        report_dir=out,
        as_of=date.fromisoformat(as_of),
        report_date=date.today(),
    )
    typer.echo(f"TPR={report.tpr:.3f} TNR={report.tnr:.3f} report={out}")


if __name__ == "__main__":
    typer.run(main)
