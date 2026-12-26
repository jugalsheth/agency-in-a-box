from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from typer.testing import CliRunner

from evals.calibration_evidence import (
    DEFAULT_BAND_HIGH,
    DEFAULT_BAND_LOW,
    DEFAULT_EXTRA_REPEATS,
    RUBRIC_DIMENSIONS,
    SHIP_THRESHOLD,
    CalibrationEvidencePack,
    JudgeDrawFixture,
    ReplayTraceClient,
    TraceFixtureSuite,
    build_evidence_pack_from_traces,
    compare_evidence_packs,
    is_in_boundary_band,
    render_markdown_report,
    score_case_with_boundary_repeats,
    write_evidence_pack,
)
from evals.calibration_evidence import (
    main as evidence_cli_main,
)
from evals.run_evals import run_suite
from src.schemas import (
    ContentBrief,
    JudgeDimensionScore,
    JudgeVerdict,
    SourceItem,
    Tier1Result,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PROFILE = REPO_ROOT / "examples" / "sample-creator"
EVIDENCE_FIXTURES = REPO_ROOT / "evals" / "fixtures" / "calibration_evidence"
CACHED_FIXTURES = REPO_ROOT / "evals" / "fixtures" / "cached"
ALLOWED_PROVIDER_PREFIXES = ("gemini/", "groq/", "openrouter/")


def _brief(format_type: str = "walking_reel") -> ContentBrief:
    return ContentBrief(
        topic="easy aerobic walks",
        format_type=format_type,  # type: ignore[arg-type]
        angle="keep it simple",
        target_word_min=80,
        target_word_max=140,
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


def _verdict(
    scores: tuple[int, int, int, int, int, int],
    *,
    force_passed_flag: bool | None = None,
) -> JudgeVerdict:
    dims = [
        JudgeDimensionScore(
            dimension=name,  # type: ignore[arg-type]
            score=score,
            floor=3,
            passed_floor=score >= 3,
            rationale="fixture draw",
        )
        for name, score in zip(RUBRIC_DIMENSIONS, scores, strict=True)
    ]
    total = sum(scores)
    passed = total >= 24 and all(d.passed_floor for d in dims)
    return JudgeVerdict(
        passed=passed if force_passed_flag is None else force_passed_flag,
        total_score=total,
        ship_threshold=24,
        dimensions=dims,
        actionable_revisions=[] if passed else ["tighten weak dimension"],
        summary="fixture verdict",
        borderline=23 <= total <= 25,
    )


def _draw_fixture(
    scores: tuple[int, int, int, int, int, int],
    *,
    model: str = "groq/llama-3.3-70b-versatile",
    usd_cost: float = 0.002,
    force_passed_flag: bool | None = None,
) -> JudgeDrawFixture:
    return JudgeDrawFixture(
        verdict=_verdict(scores, force_passed_flag=force_passed_flag),
        model=model,
        usd_cost=usd_cost,
        latency_ms=400,
    )


def test_ship_threshold_remains_24_and_matches_schema() -> None:
    assert SHIP_THRESHOLD == 24
    assert JudgeVerdict.model_fields["ship_threshold"].default == 24
    assert DEFAULT_BAND_LOW == 21
    assert DEFAULT_BAND_HIGH == 27
    assert DEFAULT_EXTRA_REPEATS == 3


@pytest.mark.parametrize(
    ("score", "expected"),
    [
        (20, False),
        (21, True),
        (23, True),
        (24, True),
        (27, True),
        (28, False),
    ],
)
def test_boundary_band_edges_inclusive(score: int, expected: bool) -> None:
    assert is_in_boundary_band(score) is expected


def test_invalid_boundary_config_raises() -> None:
    with pytest.raises(ValueError, match="band_low"):
        is_in_boundary_band(24, band_low=28, band_high=21)

    client = ReplayTraceClient([_draw_fixture((4, 4, 4, 4, 4, 4))])
    with pytest.raises(ValueError, match="extra_repeats"):
        score_case_with_boundary_repeats(
            case_id="E1",
            expected="PASS",
            human_label="pass",
            draft="Easy walks [S1].",
            brief=_brief(),
            profile_dir=SAMPLE_PROFILE,
            client=client,  # type: ignore[arg-type]
            extra_repeats=-1,
        )


def test_out_of_band_cases_skip_extra_repeats() -> None:
    high_client = ReplayTraceClient(
        [
            _draw_fixture((5, 5, 5, 4, 5, 4)),  # 28 > 27
            _draw_fixture((4, 4, 4, 4, 4, 4)),
        ]
    )
    high = score_case_with_boundary_repeats(
        case_id="E11",
        expected="PASS",
        human_label="pass",
        draft="Easy walks [S1].",
        brief=_brief(),
        profile_dir=SAMPLE_PROFILE,
        client=high_client,  # type: ignore[arg-type]
        extra_repeats=3,
    )
    assert high_client.calls == 1
    assert high.in_boundary_band is False
    assert high.extra_repeats_run == 0
    assert high.scores == [28]
    assert high.band_status == "stable_pass"
    assert high.reviewer_signal == "trust_pass"

    low_client = ReplayTraceClient(
        [
            _draw_fixture((3, 3, 3, 4, 4, 3)),  # 20 < 21
            _draw_fixture((4, 4, 4, 4, 4, 4)),
        ]
    )
    low = score_case_with_boundary_repeats(
        case_id="E25",
        expected="REJECT",
        human_label="reject",
        draft="Easy walks [S1].",
        brief=_brief(),
        profile_dir=SAMPLE_PROFILE,
        client=low_client,  # type: ignore[arg-type]
        extra_repeats=3,
    )
    assert low_client.calls == 1
    assert low.in_boundary_band is False
    assert low.extra_repeats_run == 0
    assert low.scores == [20]
    assert low.band_status == "stable_reject"
    assert low.reviewer_signal == "trust_reject_clear"


def test_configurable_extra_repeats_in_boundary_band() -> None:
    draws = [
        _draw_fixture((4, 4, 4, 4, 4, 3)),  # 23 (in band)
        _draw_fixture((4, 4, 4, 4, 4, 4)),  # 24
        _draw_fixture((4, 4, 4, 4, 4, 4)),  # 24
        _draw_fixture((4, 4, 4, 4, 4, 3)),  # 23
        _draw_fixture((4, 4, 4, 4, 4, 4)),  # 24
    ]
    client = ReplayTraceClient(draws)
    evidence = score_case_with_boundary_repeats(
        case_id="E1",
        expected="PASS",
        human_label="pass",
        draft="Easy walks [S1].",
        brief=_brief(),
        profile_dir=SAMPLE_PROFILE,
        client=client,  # type: ignore[arg-type]
        extra_repeats=4,
    )
    assert client.calls == 5
    assert evidence.n_draws == 5
    assert evidence.extra_repeats_run == 4
    assert evidence.scores == [23, 24, 24, 23, 24]
    assert evidence.flipped is True
    assert evidence.band_status == "unstable"
    assert evidence.pass_count == 3
    assert evidence.reject_count == 2
    assert evidence.pass_rate == 0.6
    assert evidence.flip_dimensions == ["hook_strength"]
    assert evidence.reviewer_signal == "override_review_flip"


def test_floor_only_rejection_at_24_enforced_by_run_tier2() -> None:
    # Even if raw judge payload falsely claims passed=True at 24/30 with a floor < 3,
    # run_tier2 normalization must reject it and surface reject_cause="floor_only".
    draws = [
        _draw_fixture((5, 4, 5, 2, 4, 4), force_passed_flag=True),
        _draw_fixture((5, 4, 5, 2, 4, 4), force_passed_flag=True),
        _draw_fixture((5, 4, 5, 2, 4, 4), force_passed_flag=True),
        _draw_fixture((5, 4, 5, 2, 4, 4), force_passed_flag=True),
    ]
    client = ReplayTraceClient(draws)
    evidence = score_case_with_boundary_repeats(
        case_id="E24",
        expected="PASS",
        human_label="pass",
        draft="Easy walks [S1].",
        brief=_brief("talking_head"),
        profile_dir=SAMPLE_PROFILE,
        client=client,  # type: ignore[arg-type]
        extra_repeats=3,
    )
    assert evidence.scores == [24, 24, 24, 24]
    assert evidence.verdicts == ["REJECT", "REJECT", "REJECT", "REJECT"]
    assert evidence.band_status == "stable_reject"
    assert evidence.reject_cause == "floor_only"
    assert [f.dimension for f in evidence.floor_failures] == ["named_artifact"]
    assert evidence.floor_failures[0].fail_count == 4
    assert evidence.reviewer_signal == "inspect_floor_blocker"


def test_committed_trace_fixtures_are_valid_and_provider_compliant() -> None:
    for name in ("boundary_traces.json", "baseline_traces.json"):
        path = EVIDENCE_FIXTURES / name
        raw = path.read_text(encoding="utf-8")
        suite = TraceFixtureSuite.model_validate_json(raw)
        for case in suite.cases:
            for draw in case.draws:
                assert draw.model.startswith(ALLOWED_PROVIDER_PREFIXES), draw.model
                assert draw.verdict.ship_threshold == 24
                assert draw.verdict.total_score == sum(
                    d.score for d in draw.verdict.dimensions
                )
                for dim in draw.verdict.dimensions:
                    assert dim.passed_floor is (dim.score >= dim.floor)


def test_generated_evidence_report_matches_committed_expected_outputs() -> None:
    """Acceptance check: regenerating from committed fixtures matches golden MD + JSON."""
    pack = build_evidence_pack_from_traces(
        EVIDENCE_FIXTURES / "boundary_traces.json",
        profile_dir=SAMPLE_PROFILE,
    )
    rendered_md = render_markdown_report(pack)
    rendered_json = pack.model_dump_json(indent=2) + "\n"

    expected_md = (EVIDENCE_FIXTURES / "expected_report.md").read_text(
        encoding="utf-8"
    )
    expected_json = (EVIDENCE_FIXTURES / "expected_report.json").read_text(
        encoding="utf-8"
    )

    assert rendered_md == expected_md
    assert rendered_json == expected_json

    # Key structural assertions on the golden evidence pack
    assert pack.ship_threshold == 24
    assert pack.band_summary.stable_pass_ids == ["E2", "E3", "E11"]
    assert pack.band_summary.stable_reject_ids == ["E13", "E15", "E24", "E25", "E32"]
    assert pack.band_summary.unstable_ids == ["E1", "E17"]
    assert pack.band_summary.model_mix_ids == ["E17"]
    assert pack.band_summary.in_band_cases == 8
    assert pack.band_summary.out_of_band_cases == 2
    assert pack.cost_summary.initial_calls == 10
    assert pack.cost_summary.extra_calls == 24
    assert pack.cost_summary.total_calls == 34
    assert pack.cost_summary.calls_saved_vs_uniform == 6
    assert len(pack.dimension_summary) == 6

    by_id = {c.case_id: c for c in pack.cases}
    assert by_id["E15"].reject_cause == "floor_and_threshold"
    assert [f.dimension for f in by_id["E15"].floor_failures] == [
        "gate_zero_viewer_rule"
    ]
    assert by_id["E13"].reject_cause == "threshold_only"
    assert by_id["E13"].floor_failures == []
    assert by_id["E17"].model_mix_detected is True
    assert by_id["E1"].flip_dimensions == ["hook_strength"]


def test_max_extra_usd_cap_stops_repeats_and_flags_cases() -> None:
    # Each extra draw costs $0.0018; capping at $0.0050 allows at most 3 extra calls total
    # across the entire suite before capping the remaining boundary cases.
    pack = build_evidence_pack_from_traces(
        EVIDENCE_FIXTURES / "boundary_traces.json",
        profile_dir=SAMPLE_PROFILE,
        max_extra_usd=0.0050,
    )
    assert pack.cost_summary.extra_calls == 3
    assert pack.cost_summary.budget_capped_cases > 0
    assert pack.band_summary.budget_capped_count == pack.cost_summary.budget_capped_cases
    md = render_markdown_report(pack)
    assert "Extra-spend cap reached" in md


def test_cross_run_drift_comparison_detects_regressions_improvements_and_model_change() -> None:
    baseline = build_evidence_pack_from_traces(
        EVIDENCE_FIXTURES / "baseline_traces.json",
        profile_dir=SAMPLE_PROFILE,
    )
    current = build_evidence_pack_from_traces(
        EVIDENCE_FIXTURES / "boundary_traces.json",
        profile_dir=SAMPLE_PROFILE,
        baseline=baseline,
    )
    drift = current.drift
    assert drift is not None
    assert drift.model_changed is True
    assert drift.baseline_models == ["gemini/gemini-2.5-flash"]
    assert drift.matched_cases == 4
    assert "E1" in drift.regression_case_ids
    assert "E2" in drift.improvement_case_ids
    assert set(drift.added_case_ids) == {"E3", "E11", "E13", "E17", "E24", "E25"}

    e1_drift = next(row for row in drift.cases if row.case_id == "E1")
    assert e1_drift.baseline_status == "stable_pass"
    assert e1_drift.current_status == "unstable"
    assert e1_drift.top_shifted_dimension == "hook_strength"
    assert e1_drift.top_dimension_delta == -0.5

    md = render_markdown_report(current)
    assert "## Drift vs. Baseline" in md
    assert "REGRESSION" in md
    assert "IMPROVEMENT" in md

    # Pure function returns identical drift object
    assert compare_evidence_packs(baseline, current) == drift


def test_evidence_cli_and_non_overwrite_writer(tmp_path: Path) -> None:
    runner = CliRunner()
    baseline_pack = build_evidence_pack_from_traces(
        EVIDENCE_FIXTURES / "baseline_traces.json",
        profile_dir=SAMPLE_PROFILE,
    )
    _b_md, b_json = write_evidence_pack(
        baseline_pack, tmp_path / "base", stem="baseline", overwrite=True
    )

    import typer

    app = typer.Typer()
    app.command()(evidence_cli_main)
    out_dir = tmp_path / "out"
    result = runner.invoke(
        app,
        [
            "--traces",
            str(EVIDENCE_FIXTURES / "boundary_traces.json"),
            "--out-dir",
            str(out_dir),
            "--stem",
            "pack",
            "--baseline",
            str(b_json),
        ],
    )
    assert result.exit_code == 0, result.output
    assert "cases=10" in result.output
    assert "unstable=2" in result.output
    assert (out_dir / "pack.md").exists()
    assert (out_dir / "pack.json").exists()

    # Rerun without --overwrite must preserve prior pack and create pack-2.*
    result2 = runner.invoke(
        app,
        [
            "--traces",
            str(EVIDENCE_FIXTURES / "boundary_traces.json"),
            "--out-dir",
            str(out_dir),
            "--stem",
            "pack",
        ],
    )
    assert result2.exit_code == 0, result2.output
    assert (out_dir / "pack-2.md").exists()
    assert (out_dir / "pack-2.json").exists()


def test_run_suite_opt_in_boundary_repeats_and_evidence_pack_offline(
    tmp_path: Path,
) -> None:
    # Default run_suite writes no evidence pack
    default_report = run_suite(
        profile="sample",
        repeats=1,
        repo_root=REPO_ROOT,
        report_dir=tmp_path / "default",
        as_of=date(2026, 4, 5),
        report_date=date(2026, 12, 14),
    )
    assert default_report.evidence_md_path is None
    assert default_report.evidence_json_path is None

    # Opt-in boundary_repeats=3 writes companion Markdown + JSON evidence pack
    report = run_suite(
        profile="sample",
        repeats=1,
        repo_root=REPO_ROOT,
        report_dir=tmp_path / "with_evidence",
        as_of=date(2026, 4, 5),
        report_date=date(2026, 12, 14),
        boundary_repeats=3,
        evidence_pack=True,
    )
    assert report.evidence_md_path is not None
    assert report.evidence_json_path is not None
    md_path = Path(report.evidence_md_path)
    json_path = Path(report.evidence_json_path)
    assert md_path.exists() and json_path.exists()

    pack = CalibrationEvidencePack.model_validate_json(
        json_path.read_text(encoding="utf-8")
    )
    assert pack.ship_threshold == 24
    # In offline cached fixtures, human-pass Tier-2 cases score 24 (in 21-27 -> 4 draws),
    # while E25-E32 cached tier2_fail.json score 18 (< 21 -> 1 draw, 0 extra repeats).
    by_id = {c.case_id: c for c in pack.cases}
    assert by_id["E1"].n_draws == 4
    assert by_id["E1"].extra_repeats_run == 3
    assert by_id["E25"].n_draws == 1
    assert by_id["E25"].extra_repeats_run == 0


def test_run_suite_live_mocked_triggers_boundary_repeats_only_in_band(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Mocked live run verifies boundary_repeats triggers extra calls only for 21-27."""
    tier1_pass = Tier1Result.model_validate_json(
        (CACHED_FIXTURES / "tier1_pass.json").read_text(encoding="utf-8")
    )
    tier1_e4 = Tier1Result.model_validate_json(
        (CACHED_FIXTURES / "e4_tier1_unsourced.json").read_text(encoding="utf-8")
    )
    tier1_e7 = Tier1Result.model_validate_json(
        (CACHED_FIXTURES / "e7_tier1_anecdote.json").read_text(encoding="utf-8")
    )

    in_band_draws = [
        _verdict((4, 4, 4, 4, 4, 3)),  # 23 -> triggers repeats
        _verdict((4, 4, 4, 4, 4, 4)),  # 24 -> flips!
        _verdict((4, 4, 4, 4, 4, 3)),  # 23
    ]
    out_of_band_reject = _verdict((2, 2, 2, 2, 3, 2))  # 13 -> skips repeats
    calls_per_case: dict[str, int] = {}

    class FakeLiveClient:
        def __init__(self, _cfg: Any, *, run_id: str, ledger: Any) -> None:
            self.case_id = run_id.removeprefix("eval_")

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
            if role == "gate_tier1":
                if "87%" in user or "quit" in user.lower():
                    parsed: Any = tier1_e4
                elif "blackout" in user.lower():
                    parsed = tier1_e7
                else:
                    parsed = tier1_pass
                return SimpleNamespace(
                    parsed=parsed,
                    usd_cost=0.0005,
                    latency_ms=100,
                    model="gemini/gemini-2.5-flash",
                )
            if role == "gate_judge":
                idx = calls_per_case.get(self.case_id, 0)
                calls_per_case[self.case_id] = idx + 1
                if self.case_id == "E1":
                    verdict = in_band_draws[min(idx, len(in_band_draws) - 1)]
                else:
                    verdict = out_of_band_reject
                return SimpleNamespace(
                    parsed=verdict,
                    usd_cost=0.002,
                    latency_ms=300,
                    model="groq/llama-3.3-70b-versatile",
                )
            raise ValueError(f"unexpected role: {role}")

    monkeypatch.setattr("evals.run_evals.ModelClient", FakeLiveClient)
    monkeypatch.setattr("evals.run_evals.time.sleep", lambda _s: None)

    report = run_suite(
        profile="sample",
        repeats=1,
        live=True,
        delay=0.0,
        repo_root=REPO_ROOT,
        report_dir=tmp_path,
        as_of=date(2026, 4, 5),
        report_date=date(2026, 12, 14),
        boundary_repeats=2,
        evidence_pack=True,
    )
    assert calls_per_case["E1"] == 3  # 1 initial + 2 extra boundary repeats
    assert calls_per_case["E25"] == 1  # out of band -> 0 extra repeats

    assert report.evidence_json_path is not None
    payload = json.loads(Path(report.evidence_json_path).read_text(encoding="utf-8"))
    assert payload["ship_threshold"] == 24
    e1 = next(c for c in payload["cases"] if c["case_id"] == "E1")
    assert e1["flipped"] is True
    assert e1["scores"] == [23, 24, 23]
    assert e1["flip_dimensions"] == ["hook_strength"]
