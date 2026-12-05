from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from evals.run_evals import confusion, run_suite

REPO_ROOT = Path(__file__).resolve().parents[1]
AS_OF = date(2026, 4, 5)
REPORT_DATE = date(2026, 12, 4)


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
    assert len(report.cases) == 10
    for case in report.cases:
        assert case.consistent is True
        assert case.matched is True
        assert len(case.outcomes) == 3
        assert set(case.outcomes) == {case.expected}


def test_report_includes_judge_tpr_tnr(suite_once: tuple[object, Path]) -> None:
    report, report_dir = suite_once
    text = (report_dir / "2026-12-04.md").read_text(encoding="utf-8")
    assert "TPR=1.000" in text
    assert "TNR=1.000" in text
    assert "defect-detection" in text.lower()
    assert report.tpr == 1.0  # type: ignore[attr-defined]
    assert report.tnr == 1.0  # type: ignore[attr-defined]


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
