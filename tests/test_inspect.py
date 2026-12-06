from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from typer.testing import CliRunner

from src.cli import app
from src.schemas import (
    ContentBrief,
    DraftAttempt,
    GateSummary,
    JudgeDimensionScore,
    JudgeVerdict,
    MemoryLookupResult,
    MomentItem,
    MomentRefusal,
    RunState,
    SourceItem,
    Tier0Result,
    Tier1Check,
    Tier1Result,
    VoiceExemplar,
)


def _verdict() -> JudgeVerdict:
    dims = [
        JudgeDimensionScore(
            dimension=d,  # type: ignore[arg-type]
            score=4,
            floor=3,
            passed_floor=True,
            rationale="ok",
        )
        for d in (
            "friend_test",
            "gate_zero_viewer_rule",
            "mechanical_loop",
            "named_artifact",
            "voice_fidelity",
            "hook_strength",
        )
    ]
    return JudgeVerdict(
        passed=True,
        total_score=24,
        ship_threshold=24,
        dimensions=dims,
        actionable_revisions=[],
        summary="ships",
    )


def test_inspect_renders_timeline_and_scorecard(tmp_path: Path, monkeypatch) -> None:
    run_id = "run_inspect"
    runs = tmp_path / "runs" / run_id
    runs.mkdir(parents=True)
    now = datetime.now(timezone.utc)
    brief = ContentBrief(
        topic="t",
        format_type="walking_reel",
        angle="a",
        target_word_min=80,
        target_word_max=140,
        sources=[
            SourceItem(
                id="S1",
                url="https://example.com",
                title="T",
                verified_facts=["f"],
                raw_excerpt="e",
            )
        ],
    )
    draft1 = "Draft one text about calm walks [S1]."
    final = "Draft two final text about calm walks near home [S1]."
    gate = GateSummary(
        round_num=2,
        tier0=Tier0Result(passed=True, word_count=10, violations=[]),
        tier1=Tier1Result(
            passed=True,
            checks=[
                Tier1Check(
                    check_id="UNSOURCED_NUMBER",
                    passed=True,
                    confidence=1.0,
                    evidence="ok",
                )
            ],
        ),
        tier2=_verdict(),
        passed=True,
    )
    state = RunState(
        run_id=run_id,
        profile="sample",
        status="PASSED_GATE",
        created_at=now,
        updated_at=now,
        raw_prompt="inspect me",
        brief=brief,
        attempts=[
            DraftAttempt(
                round_num=1,
                text=draft1,
                gate=GateSummary(
                    round_num=1,
                    tier0=Tier0Result(passed=True, word_count=8, violations=[]),
                    passed=False,
                ),
            ),
            DraftAttempt(round_num=2, text=final, gate=gate),
        ],
        final_draft=final,
    )
    (runs / "state.json").write_text(state.model_dump_json(), encoding="utf-8")
    trace_line = {
        "timestamp": now.isoformat(),
        "run_id": run_id,
        "step": "draft",
        "role": "drafter",
        "model": "gemini/test",
        "reasoning_effort": "low",
        "input_tokens": 10,
        "cached_tokens": 1,
        "thinking_tokens": 2,
        "output_tokens": 5,
        "usd_cost": 0.001,
        "latency_ms": 12,
        "ok": True,
        "error": None,
    }
    (runs / "trace.jsonl").write_text(json.dumps(trace_line) + "\n", encoding="utf-8")

    monkeypatch.setattr("src.cli._repo_root", lambda: tmp_path)

    runner = CliRunner()
    result = runner.invoke(app, ["inspect", run_id])
    assert result.exit_code == 0, result.stdout + result.stderr
    out = result.stdout
    assert "draft" in out.lower() or "drafter" in out.lower()
    assert "USD" in out or "usd" in out.lower() or "0.001" in out
    assert "friend_test" in out or "Judge" in out or "/30" in out


def test_inspect_folds_full_judge_rationale(tmp_path: Path, monkeypatch) -> None:
    long = (
        "This dimension fails because the draft invents a garage kettlebell anecdote "
        "that is not in allowed_moment_ids and never cites a banked moment id. "
        "Revision: remove the personal story or swap to an allowed moment."
    )
    assert len(long) > 80

    run_id = "run_inspect_rationale"
    runs = tmp_path / "runs" / run_id
    runs.mkdir(parents=True)
    now = datetime.now(timezone.utc)
    brief = ContentBrief(
        topic="t",
        format_type="walking_reel",
        angle="a",
        target_word_min=80,
        target_word_max=140,
        sources=[
            SourceItem(
                id="S1",
                url="https://example.com",
                title="T",
                verified_facts=["f"],
                raw_excerpt="e",
            )
        ],
    )
    dims = []
    for i, d in enumerate(
        (
            "friend_test",
            "gate_zero_viewer_rule",
            "mechanical_loop",
            "named_artifact",
            "voice_fidelity",
            "hook_strength",
        )
    ):
        dims.append(
            JudgeDimensionScore(
                dimension=d,  # type: ignore[arg-type]
                score=4,
                floor=3,
                passed_floor=True,
                rationale=long if i == 0 else "ok",
            )
        )
    verdict = JudgeVerdict(
        passed=True,
        total_score=24,
        ship_threshold=24,
        dimensions=dims,
        actionable_revisions=[],
        summary="ships",
    )
    gate = GateSummary(
        round_num=1,
        tier0=Tier0Result(passed=True, word_count=10, violations=[]),
        tier1=Tier1Result(
            passed=True,
            checks=[
                Tier1Check(
                    check_id="UNSOURCED_NUMBER",
                    passed=True,
                    confidence=1.0,
                    evidence="ok",
                )
            ],
        ),
        tier2=verdict,
        passed=True,
    )
    final = "Draft text about calm walks near home [S1]."
    state = RunState(
        run_id=run_id,
        profile="sample",
        status="PASSED_GATE",
        created_at=now,
        updated_at=now,
        raw_prompt="inspect rationale",
        brief=brief,
        attempts=[DraftAttempt(round_num=1, text=final, gate=gate)],
        final_draft=final,
    )
    (runs / "state.json").write_text(state.model_dump_json(), encoding="utf-8")
    (runs / "trace.jsonl").write_text("", encoding="utf-8")

    monkeypatch.setattr("src.cli._repo_root", lambda: tmp_path)

    import re

    runner = CliRunner()
    result = runner.invoke(
        app, ["inspect", run_id], env={"COLUMNS": "200", "TERM": "dumb"}
    )
    assert result.exit_code == 0, result.stdout + result.stderr
    # Collapse Rich wrap/ANSI so mid-line folds still match phrases.
    out = re.sub(r"\x1b\[[0-9;]*m", "", result.stdout or "")
    out = re.sub(r"\s+", " ", out)
    # Assert phrases from both halves of `long` so we prove rationale[:80]
    # truncation is gone.
    assert "garage kettlebell" in out
    assert "anecdote that is not in" in out
    assert "allowed_moment_ids" in out
    assert "never cites a banked" in out
    assert "swap to an allowed" in out
    assert len(long) > 80


def test_inspect_renders_memory_panel_when_present(tmp_path: Path, monkeypatch) -> None:
    run_id = "run_mem_inspect"
    runs = tmp_path / "runs" / run_id
    runs.mkdir(parents=True)
    now = datetime.now(timezone.utc)
    brief = ContentBrief(
        topic="t",
        format_type="walking_reel",
        angle="a",
        target_word_min=80,
        target_word_max=140,
        sources=[
            SourceItem(
                id="S1",
                url="https://example.com",
                title="T",
                verified_facts=["f"],
                raw_excerpt="e",
            )
        ],
        allowed_moment_ids=["M2"],
    )
    memory = MemoryLookupResult(
        duplicate_topic=None,
        moments=[
            MomentItem(
                id="M2",
                title="Garage kettlebell Tuesday",
                summary="Twenty minutes, open door.",
                tags=["kettlebell"],
                banked_at="2026-02-03",
                last_used_at=None,
                cooldown_days=14,
                use_count=0,
            )
        ],
        moment_refusals=[
            MomentRefusal(
                moment_id="M1",
                title="Lady Bird Lake dawn loop",
                last_used_at="2026-04-01",
                remaining_cooldown_days=3,
                reason="Moment M1 on cooldown: last used 2026-04-01, 3 days remaining",
            )
        ],
        exemplars=[
            VoiceExemplar(
                format_type="walking_reel",
                filename="01-bridge-count.md",
                text="bridge exemplar body",
            )
        ],
    )
    state = RunState(
        run_id=run_id,
        profile="sample",
        status="PASSED_GATE",
        created_at=now,
        updated_at=now,
        raw_prompt="inspect memory",
        brief=brief,
        attempts=[],
        final_draft="final draft",
        memory=memory,
    )
    (runs / "state.json").write_text(state.model_dump_json(), encoding="utf-8")
    (runs / "trace.jsonl").write_text("", encoding="utf-8")

    monkeypatch.setattr("src.cli._repo_root", lambda: tmp_path)

    runner = CliRunner()
    result = runner.invoke(app, ["inspect", run_id])
    assert result.exit_code == 0, result.stdout + result.stderr
    out = result.stdout
    assert "memory" in out.lower()
    assert "M2" in out
    assert "M1" in out
    assert "cooldown" in out.lower() or "3 days" in out or "remaining" in out.lower()
    assert "01-bridge-count.md" in out
    assert "duplicate" in out.lower() or "no duplicate" in out.lower() or "clear" in out.lower()
