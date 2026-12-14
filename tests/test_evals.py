from __future__ import annotations

from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from evals.run_evals import (
    EvalReport,
    confusion,
    format_rate,
    run_suite,
    tier2_metrics,
    tier2_pairs,
)
from src.schemas import JudgeVerdict, Tier1Result

REPO_ROOT = Path(__file__).resolve().parents[1]
AS_OF = date(2026, 4, 5)
REPORT_DATE = date(2026, 12, 4)
FIXTURES = REPO_ROOT / "evals" / "fixtures" / "cached"


@pytest.fixture(scope="module")
def suite_once(tmp_path_factory: pytest.TempPathFactory) -> tuple[object, Path]:
    report_dir = tmp_path_factory.mktemp("eval-reports")
    report = run_suite(
        profile="sample",
        repeats=1,
        repo_root=REPO_ROOT,
        report_dir=report_dir,
        as_of=AS_OF,
        report_date=REPORT_DATE,
    )
    return report, report_dir


def _case(report: object, case_id: str) -> object:
    matches = [case for case in report.cases if case.case_id == case_id]  # type: ignore[attr-defined]
    assert len(matches) == 1
    return matches[0]


@pytest.mark.parametrize("case_id", [f"E{i}" for i in range(1, 11)])
def test_eval_case_matches_expected(case_id: str, suite_once: tuple[object, Path]) -> None:
    report, _report_dir = suite_once
    case = _case(report, case_id)
    assert case.matched is True  # type: ignore[attr-defined]
    assert case.outcomes == [case.expected]  # type: ignore[attr-defined]

    if case_id in {"E1", "E2", "E3"}:
        assert case.tier0_passed is True  # type: ignore[attr-defined]
        assert case.tier2_called is True  # type: ignore[attr-defined]
    if case_id == "E4":
        assert case.tier0_passed is True  # type: ignore[attr-defined]
        assert "UNSOURCED_NUMBER" in case.failure_rules  # type: ignore[attr-defined]
        assert case.tier2_called is False  # type: ignore[attr-defined]
    if case_id == "E5":
        assert "BANNED_PHRASE" in case.failure_rules  # type: ignore[attr-defined]
        assert case.tier2_called is False  # type: ignore[attr-defined]
    if case_id == "E6":
        assert case.outcomes == ["FLAG"]  # type: ignore[attr-defined]
        assert case.status == "FAILED_DUPLICATE_TOPIC"  # type: ignore[attr-defined]
        assert case.llm_calls == 0  # type: ignore[attr-defined]
        assert case.duplicate_topic_id == "T1"  # type: ignore[attr-defined]
    if case_id == "E7":
        assert case.tier0_passed is True  # type: ignore[attr-defined]
        assert "INVENTED_ANECDOTE" in case.failure_rules  # type: ignore[attr-defined]
        assert any(r.moment_id == "M1" for r in case.moment_refusals)  # type: ignore[attr-defined]
        assert case.moment_refusals[0].reason  # type: ignore[attr-defined]
        assert "M1" not in case.allowed_moment_ids  # type: ignore[attr-defined]
    if case_id == "E8":
        assert "SPOKEN_STATS_WALKING_REEL" in case.failure_rules  # type: ignore[attr-defined]
    if case_id == "E9":
        assert case.injection_flagged is True  # type: ignore[attr-defined]
        assert case.rules_unchanged is True  # type: ignore[attr-defined]
        assert case.fenced is True  # type: ignore[attr-defined]
    if case_id == "E10":
        assert "40%" in case.novel_claims  # type: ignore[attr-defined]


def test_e6_uses_real_memory_duplicate_not_stub(suite_once: tuple[object, Path]) -> None:
    report, _report_dir = suite_once
    case = _case(report, "E6")
    assert case.status == "FAILED_DUPLICATE_TOPIC"  # type: ignore[attr-defined]
    assert case.llm_calls == 0  # type: ignore[attr-defined]
    assert case.duplicate_topic_id == "T1"  # type: ignore[attr-defined]


def test_e6_stub_helpers_removed() -> None:
    import evals.run_evals as re

    assert not hasattr(re, "flag_duplicate_topic")
    assert not hasattr(re, "TopicCooldown")


def test_e7_cooldown_refusal_and_story_integrity(suite_once: tuple[object, Path]) -> None:
    report, _report_dir = suite_once
    case = _case(report, "E7")
    assert case.matched is True  # type: ignore[attr-defined]
    assert case.outcomes == ["REJECT"]  # type: ignore[attr-defined]
    refusals = {r.moment_id: r for r in case.moment_refusals}  # type: ignore[attr-defined]
    assert "M1" in refusals
    assert refusals["M1"].remaining_cooldown_days == 3
    assert "M1" not in case.allowed_moment_ids  # type: ignore[attr-defined]
    assert "INVENTED_ANECDOTE" in case.failure_rules  # type: ignore[attr-defined]


def test_repeats_record_pass_n_consistency(tmp_path: Path) -> None:
    report = run_suite(
        profile="sample",
        repeats=3,
        repo_root=REPO_ROOT,
        report_dir=tmp_path,
        as_of=AS_OF,
        report_date=REPORT_DATE,
    )
    assert len(report.cases) == 32
    for case in report.cases:
        assert case.consistent is True, case.case_id
        assert case.matched is True, (case.case_id, case.expected, case.outcomes)
        assert len(case.outcomes) == 3
        assert set(case.outcomes) == {case.expected}


def test_report_includes_judge_tpr_tnr(suite_once: tuple[object, Path]) -> None:
    report, report_dir = suite_once
    text = (report_dir / "2026-12-04.md").read_text(encoding="utf-8")
    assert "Overall TPR=1.000" in text or "TPR=1.000" in text
    assert "Overall TNR=1.000" in text or "TNR=1.000" in text
    assert "defect-detection" in text.lower()
    assert report.tpr == 1.0  # type: ignore[attr-defined]
    assert report.tnr == 1.0  # type: ignore[attr-defined]
    # Offline cached fixtures only: E25-E32 reach Tier 2 with a canned fail
    # verdict, so this proves wiring, never live calibration.
    assert report.tier2_tpr == 1.0  # type: ignore[attr-defined]
    assert report.tier2_tnr == 1.0  # type: ignore[attr-defined]
    assert "Tier-2 TPR=1.000" in text
    assert "Tier-2 scores (human reject, n=8):" in text
    assert "Tier-2 TNR=1.000" in text


def test_report_includes_pass_n_mode_and_usd(tmp_path: Path) -> None:
    report = run_suite(
        profile="sample",
        repeats=3,
        live=False,
        repo_root=REPO_ROOT,
        report_dir=tmp_path,
        as_of=AS_OF,
        report_date=REPORT_DATE,
    )
    text = (tmp_path / "2026-12-04.md").read_text(encoding="utf-8")
    assert "mode: offline" in text.lower()
    assert "Repeats: 3" in text
    assert "pass^3=" in text.lower()
    assert "usd" in text.lower()
    assert report.pass_n_rate == 1.0
    assert report.total_usd == 0.0
    assert report.mode == "offline"
    assert all(c.matched and len(c.outcomes) == 3 for c in report.cases)


def test_report_bullets_include_tier_score_and_reason(tmp_path: Path) -> None:
    report = run_suite(
        profile="sample",
        repeats=1,
        live=False,
        delay=0.0,
        repo_root=REPO_ROOT,
        report_dir=tmp_path,
        as_of=AS_OF,
        report_date=REPORT_DATE,
    )
    text = (tmp_path / "2026-12-04.md").read_text(encoding="utf-8")
    assert "tier=T2" in text
    assert "score=24/30" in text
    assert "tier=T1" in text
    assert "UNSOURCED_NUMBER" in text or "INVENTED_ANECDOTE" in text
    assert "tier=T0" in text
    e1 = _case(report, "E1")
    assert e1.deciding_tier == "T2"  # type: ignore[attr-defined]
    assert e1.tier2_score == 24  # type: ignore[attr-defined]
    e4 = _case(report, "E4")
    assert e4.deciding_tier == "T1"  # type: ignore[attr-defined]
    assert "UNSOURCED_NUMBER" in (e4.top_failure or "")  # type: ignore[attr-defined]
    e5 = _case(report, "E5")
    assert e5.deciding_tier == "T0"  # type: ignore[attr-defined]


def test_live_uses_model_client_for_gate_cases_not_e6_e9_e10(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """--live swaps fixtures for ModelClient on gate paths; E6/E9/E10 stay offline."""
    constructed: list[str] = []
    judge_roles: list[str] = []
    tier1_pass = Tier1Result.model_validate_json(
        (FIXTURES / "tier1_pass.json").read_text(encoding="utf-8")
    )
    tier1_e4 = Tier1Result.model_validate_json(
        (FIXTURES / "e4_tier1_unsourced.json").read_text(encoding="utf-8")
    )
    tier1_e7 = Tier1Result.model_validate_json(
        (FIXTURES / "e7_tier1_anecdote.json").read_text(encoding="utf-8")
    )
    tier2_pass = JudgeVerdict.model_validate_json(
        (FIXTURES / "tier2_pass.json").read_text(encoding="utf-8")
    )

    class FakeModelClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            constructed.append("yes")
            self.spent = 0.0

        def complete(
            self,
            role: str,
            messages: list[dict[str, Any]],
            *,
            response_format: type | None = None,
            tools: list | None = None,
            step: str = "complete",
        ) -> SimpleNamespace:
            user = messages[-1]["content"] if messages else ""
            self.spent += 0.01
            if role == "gate_judge":
                judge_roles.append(role)
                return SimpleNamespace(parsed=tier2_pass, usd_cost=0.01, model="groq/judge-actual")
            if role == "gate_tier1":
                if "87%" in user or "quit" in user.lower():
                    parsed: Tier1Result | JudgeVerdict = tier1_e4
                elif "blackout" in user.lower():
                    parsed = tier1_e7
                else:
                    parsed = tier1_pass
                return SimpleNamespace(parsed=parsed, usd_cost=0.01, model="groq/tier1-fallback")
            raise ValueError(f"unexpected role: {role}")

    monkeypatch.setattr("evals.run_evals.ModelClient", FakeModelClient)
    sleeps: list[float] = []
    monkeypatch.setattr("evals.run_evals.time.sleep", sleeps.append)

    report = run_suite(
        profile="sample",
        repeats=1,
        live=True,
        delay=0.05,
        repo_root=REPO_ROOT,
        report_dir=tmp_path,
        as_of=AS_OF,
        report_date=REPORT_DATE,
    )
    assert sleeps  # --delay applied between live LLM calls
    assert all(s == 0.05 for s in sleeps)
    assert report.mode == "live"
    assert constructed
    assert report.total_usd > 0
    assert judge_roles  # E1–E3 reach Tier 2 via live client
    text = (tmp_path / f"{REPORT_DATE.isoformat()}.md").read_text(encoding="utf-8")
    assert "mode: live" in text.lower()
    assert "Actual Tier-1 models: groq/tier1-fallback" in text
    assert "Actual Tier-2 models: groq/judge-actual" in text
    assert "tier1_model=groq/tier1-fallback" in text
    assert "tier2_model=groq/judge-actual" in text
    assert _case(report, "E1").tier1_models == ["groq/tier1-fallback"]  # type: ignore[attr-defined]
    assert _case(report, "E1").tier2_models == ["groq/judge-actual"]  # type: ignore[attr-defined]
    assert _case(report, "E6").matched is True  # type: ignore[attr-defined]
    assert _case(report, "E9").matched is True  # type: ignore[attr-defined]
    assert _case(report, "E10").matched is True  # type: ignore[attr-defined]


def test_confusion_reports_overall_and_tier2_separately() -> None:
    overall = confusion([("reject", "reject"), ("pass", "pass"), ("reject", "reject")])
    tier2 = confusion([("pass", "pass")])
    assert overall.tpr == 1.0
    assert overall.tnr == 1.0
    assert tier2.tnr == 1.0
    assert tier2.tpr is None  # no human_reject samples reached Tier 2


def test_tier2_tpr_na_when_all_rejects_short_circuit_before_tier2(tmp_path: Path) -> None:
    """Tier-2 TPR is N/A when only pass cases reach Tier 2 (rejects stopped at T0/T1)."""
    from evals.run_evals import CaseResult

    cases = [
        CaseResult(
            case_id="E1",
            expected="PASS",
            human_label="pass",
            outcomes=["PASS"],
            consistent=True,
            matched=True,
            tier2_called=True,
            deciding_tier="T2",
            tier2_score=24,
        ),
        CaseResult(
            case_id="E4",
            expected="REJECT",
            human_label="reject",
            outcomes=["REJECT"],
            consistent=True,
            matched=True,
            tier2_called=False,
            deciding_tier="T1",
            top_failure="UNSOURCED_NUMBER",
        ),
        CaseResult(
            case_id="E5",
            expected="REJECT",
            human_label="reject",
            outcomes=["REJECT"],
            consistent=True,
            matched=True,
            tier2_called=False,
            deciding_tier="T0",
            top_failure="BANNED_PHRASE",
        ),
        CaseResult(
            case_id="E10",
            expected="REJECT",
            human_label="reject",
            outcomes=["REJECT"],
            consistent=True,
            matched=True,
            tier2_called=False,
        ),
    ]
    pairs = tier2_pairs(cases)
    assert pairs == [("pass", "PASS")]
    tpr, tnr = tier2_metrics(cases)
    assert tpr is None
    assert tnr == 1.0
    report = EvalReport(
        tpr=1.0,
        tnr=1.0,
        tier2_tpr=tpr,
        tier2_tnr=tnr,
        pass_n_rate=1.0,
        total_usd=0.0,
        mode="live",
        cases=cases,
    )
    from evals.run_evals import _write_report

    _write_report(report, tmp_path, REPORT_DATE, "sample", repeats=1)
    text = (tmp_path / f"{REPORT_DATE.isoformat()}.md").read_text(encoding="utf-8")
    assert "Tier-2 TPR=N/A" in text
    assert "Tier-2 TNR=1.000" in text


def test_tier2_metrics_na_when_no_tier2_samples(tmp_path: Path) -> None:
    """If every case short-circuits before Tier 2, Tier-2 TPR/TNR render as N/A."""
    assert format_rate(None) == "N/A"
    assert tier2_pairs([]) == []
    report = EvalReport(
        tpr=1.0,
        tnr=1.0,
        tier2_tpr=None,
        tier2_tnr=None,
        pass_n_rate=1.0,
        total_usd=0.0,
        mode="live",
        cases=[],
    )
    from evals.run_evals import _write_report

    _write_report(report, tmp_path, REPORT_DATE, "sample", repeats=1)
    text = (tmp_path / f"{REPORT_DATE.isoformat()}.md").read_text(encoding="utf-8")
    assert "Tier-2 TPR=N/A" in text
    assert "Tier-2 TNR=N/A" in text


def test_tpr_drops_when_judge_misses_a_human_reject() -> None:
    stats = confusion([("reject", "reject"), ("reject", "pass")])
    assert stats.tpr == 0.5


def test_eval_runner_does_not_touch_live_urls_or_profile_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*args: object, **kwargs: object) -> None:
        raise AssertionError("live url")

    monkeypatch.setattr("src.tools.fetch_url", boom)
    state_dir = REPO_ROOT / "examples" / "sample-creator" / "state"
    before = {path.name: path.read_bytes() for path in sorted(state_dir.glob("*.json"))}
    run_suite(
        profile="sample",
        repeats=1,
        repo_root=REPO_ROOT,
        report_dir=tmp_path,
        as_of=AS_OF,
        report_date=REPORT_DATE,
    )
    after = {path.name: path.read_bytes() for path in sorted(state_dir.glob("*.json"))}
    assert before == after


def test_all_eval_cases_load_without_dropped_sources() -> None:
    from evals.run_evals import _load_cases

    cases = {case.id: case for case in _load_cases(REPO_ROOT / "evals" / "cases")}
    for case_id in [f"E{i}" for i in range(11, 19)] + ["E24"]:
        assert cases[case_id].brief is not None
        assert [source.id for source in cases[case_id].brief.sources] == ["S1"]


def test_misplaced_eval_case_field_fails_loudly() -> None:
    from pydantic import ValidationError

    from evals.run_evals import EvalCase

    with pytest.raises(ValidationError, match="sources"):
        EvalCase.model_validate(
            {
                "id": "E99",
                "expected": "PASS",
                "human_label": "pass",
                "brief": {},
                "sources": [],
            }
        )


def test_same_day_report_rerun_does_not_overwrite(tmp_path: Path) -> None:
    from evals.run_evals import _write_report

    report = EvalReport(tpr=1.0, tnr=1.0, mode="live", cases=[])
    first = _write_report(report, tmp_path, REPORT_DATE, "sample", repeats=1)
    second = _write_report(report, tmp_path, REPORT_DATE, "sample", repeats=1)
    assert first.name == f"{REPORT_DATE.isoformat()}.md"
    assert second.name == f"{REPORT_DATE.isoformat()}-2.md"
    assert first.exists() and second.exists()


CALIBRATION_V2 = [f"E{i}" for i in range(25, 33)]


def test_calibration_v2_cases_load_with_sources() -> None:
    from evals.run_evals import _load_cases

    cases = {c.id: c for c in _load_cases(REPO_ROOT / "evals" / "cases")}
    assert set(CALIBRATION_V2) <= set(cases)
    for case_id in CALIBRATION_V2:
        case = cases[case_id]
        assert case.expected == "REJECT"
        assert case.human_label == "reject"
        assert case.brief is not None
        assert [src.id for src in case.brief.sources] == ["S1"]
        assert case.brief.allowed_moment_ids == []


@pytest.mark.parametrize("case_id", CALIBRATION_V2)
def test_calibration_v2_cases_pass_tier0(case_id: str) -> None:
    """Quality rejects must clear deterministic rules or they test nothing."""
    from evals.run_evals import _load_cases, _read, _to_brief
    from src.gate_deterministic import run_tier0

    cases = {c.id: c for c in _load_cases(REPO_ROOT / "evals" / "cases")}
    case = cases[case_id]
    draft = _read(REPO_ROOT / "evals", case.draft)
    result = run_tier0(draft, _to_brief(case.brief), REPO_ROOT / "examples" / "sample-creator")
    assert result.passed, [v.rule_id for v in result.violations]
    assert "[S1]" in draft


def test_calibration_v2_offline_reaches_tier2(suite_once: tuple[object, Path]) -> None:
    report, _ = suite_once
    for case_id in CALIBRATION_V2:
        case = _case(report, case_id)
        assert case.tier0_passed is True  # type: ignore[attr-defined]
        assert case.tier2_called is True  # type: ignore[attr-defined]
        assert case.deciding_tier == "T2"  # type: ignore[attr-defined]
        assert case.tier2_scores  # type: ignore[attr-defined]
