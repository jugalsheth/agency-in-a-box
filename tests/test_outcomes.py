"""Outcome write-back (Slice F)."""

from __future__ import annotations

import csv
import io
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from typer.testing import CliRunner

from src.cli import app
from src.outcomes import (
    OutcomesError,
    add_outcome,
    collect_format_outcome_stats,
    collect_hook_performance,
    import_metrics_csv,
    load_hooks,
    load_outcomes,
    metrics_csv_template,
    parse_metrics_csv,
    strategist_hooks_block,
    write_demo_fixture,
)
from src.pack import load_pack
from src.schemas import ContentPack, MetricSnapshot, PackCosts, RunState, SurfaceAsset
from src.telemetry import summarize_telemetry

WHEN = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
def _write_run(
    runs: Path,
    run_id: str,
    *,
    profile: str = "sample",
    status: str = "APPROVED",
    with_pack: bool = True,
) -> None:
    run_dir = runs / run_id
    pack_dir = run_dir / "pack"
    pack_dir.mkdir(parents=True, exist_ok=True)
    state = RunState(
        run_id=run_id,
        profile=profile,
        status=status,  # type: ignore[arg-type]
        created_at=WHEN,
        updated_at=WHEN,
        raw_prompt="walk tip",
    )
    (run_dir / "state.json").write_text(state.model_dump_json(), encoding="utf-8")
    if not with_pack:
        return
    (pack_dir / "hooks.md").write_text(
        "# Hooks\n\n- **Primary:** Stop timing Zone 2. Start noticing breath.\n",
        encoding="utf-8",
    )
    pack = ContentPack(
        pack_id=f"pack_{run_id}",
        run_id=run_id,
        profile=profile,
        surfaces=[
            SurfaceAsset(
                format="walking_reel",
                path="pack/reel_script.txt",
                sha256="b" * 64,
                word_count=12,
                status="ok",
            )
        ],
        costs=PackCosts(),
        status="complete",
        primary_format="walking_reel",
    )
    (pack_dir / "pack.json").write_text(pack.model_dump_json(), encoding="utf-8")


def test_add_outcome_round_trip(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    profile = tmp_path / "profile"
    (profile / "state").mkdir(parents=True)
    (profile / "state" / "hooks.json").write_text("[]\n", encoding="utf-8")
    _write_run(runs, "run_out")
    rec = add_outcome(
        "run_out",
        runs_dir=runs,
        surface="walking_reel",
        published_url="https://example.com/r/1",
        published_at=date(2026, 12, 1),
        metrics=[MetricSnapshot(day_offset=7, views=500, follows_gained=5)],
        profile_dir=profile,
    )
    assert rec.pack_id == "pack_run_out"
    assert rec.hook_text and "Zone 2" in rec.hook_text
    loaded = load_outcomes("run_out", runs_dir=runs)
    assert len(loaded) == 1
    assert loaded[0].published_url == "https://example.com/r/1"
    hooks = load_hooks(profile)
    assert len(hooks) == 1
    assert hooks[0].views == 500
    assert hooks[0].follows_per_view == pytest.approx(0.01)


def test_metrics_csv_rejects_bad_rows_with_line_numbers() -> None:
    bad = "surface,day_offset,views\nwalking_reel,3,10\n"
    with pytest.raises(OutcomesError, match="line 2"):
        parse_metrics_csv(bad)
    bad2 = "surface,day_offset,views\n,7,10\n"
    with pytest.raises(OutcomesError, match="line 2: surface"):
        parse_metrics_csv(bad2)
    bad3 = "surface,day_offset,views\nwalking_reel,7,nope\n"
    with pytest.raises(OutcomesError, match="line 2: views"):
        parse_metrics_csv(bad3)


def test_import_metrics_csv_round_trip(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    profile = tmp_path / "profile"
    (profile / "state").mkdir(parents=True)
    (profile / "state" / "hooks.json").write_text("[]\n", encoding="utf-8")
    _write_run(runs, "run_csv")
    text = metrics_csv_template()
    rows = import_metrics_csv(
        "run_csv",
        text,
        runs_dir=runs,
        published_at=date(2026, 12, 2),
        profile_dir=profile,
    )
    assert len(rows) == 1
    assert rows[0].metrics[0].day_offset == 7
    assert rows[0].metrics[0].views == 1000


def test_telemetry_outcome_aggregates_match_fixture(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    profile = tmp_path / "profile"
    (profile / "state").mkdir(parents=True)
    (profile / "state" / "hooks.json").write_text("[]\n", encoding="utf-8")
    _write_run(runs, "run_a")
    _write_run(runs, "run_b", status="REJECTED")
    add_outcome(
        "run_a",
        runs_dir=runs,
        surface="walking_reel",
        published_at=date(2026, 12, 1),
        metrics=[MetricSnapshot(day_offset=7, views=100, follows_gained=10)],
        hook_text="Hook A wins",
        profile_dir=profile,
    )
    add_outcome(
        "run_b",
        runs_dir=runs,
        surface="walking_reel",
        published_at=date(2026, 12, 1),
        metrics=[MetricSnapshot(day_offset=7, views=1000, follows_gained=1)],
        hook_text="Hook B loses",
        profile_dir=profile,
    )
    perf = collect_hook_performance(runs, profile="sample")
    assert perf[0].hook_text == "Hook A wins"
    assert perf[0].follows_per_view == pytest.approx(0.1)
    assert perf[-1].hook_text == "Hook B loses"
    stats = collect_format_outcome_stats(runs, profile="sample")
    reel = next(s for s in stats if s.format == "walking_reel")
    assert reel.accepted == 1
    assert reel.total == 2
    assert reel.acceptance_rate == pytest.approx(0.5)
    assert reel.median_views == pytest.approx(550.0)
    summary = summarize_telemetry(runs, profile="sample")
    assert len(summary.hook_performance) == 2
    assert summary.format_outcome_stats[0].format == "walking_reel"


def test_strategist_block_only_when_outcomes_and_capped(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    assert strategist_hooks_block(runs) == ""
    profile = tmp_path / "profile"
    (profile / "state").mkdir(parents=True)
    (profile / "state" / "hooks.json").write_text("[]\n", encoding="utf-8")
    _write_run(runs, "run_s")
    add_outcome(
        "run_s",
        runs_dir=runs,
        surface="walking_reel",
        published_at=date(2026, 12, 1),
        metrics=[MetricSnapshot(day_offset=14, views=50, follows_gained=2)],
        hook_text="Short hook",
        profile_dir=profile,
    )
    block = strategist_hooks_block(runs, profile="sample", max_chars=80)
    assert "Hook performance" in block or block.endswith("…")
    assert len(block) <= 80


def test_demo_fixture_hook_to_telemetry(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    profile = tmp_path / "profile"
    (profile / "state").mkdir(parents=True)
    (profile / "state" / "hooks.json").write_text("[]\n", encoding="utf-8")
    path = write_demo_fixture(runs, profile)
    assert path.is_file()
    assert load_pack("run_outcome_demo", runs_dir=runs) is not None
    hooks = load_hooks(profile)
    assert hooks[0].text.startswith("If your walk")
    summary = summarize_telemetry(runs, profile="sample")
    assert summary.hook_performance[0].views == 2000


def test_cli_outcome_add_and_template(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runs = tmp_path / "runs"
    _write_run(runs, "run_cli")
    monkeypatch.chdir(tmp_path)
    # Point CLI repo root via copying structure isn't easy; invoke functions via CLI
    # with --runs-dir after we wire it.
    runner = CliRunner()
    result = runner.invoke(app, ["outcome", "template"])
    assert result.exit_code == 0
    assert "day_offset" in result.stdout
    reader = csv.DictReader(io.StringIO(result.stdout))
    assert "surface" in (reader.fieldnames or [])
