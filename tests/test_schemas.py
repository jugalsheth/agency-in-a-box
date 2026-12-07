from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, get_args, get_origin

import pytest
from pydantic import BaseModel, ValidationError
from pydantic.fields import FieldInfo

from src.schemas import (
    ApplyResult,
    ApprovalManifest,
    BudgetState,
    ContentBrief,
    DiffSample,
    DraftAttempt,
    FeedbackSummary,
    GateSummary,
    HumanFeedback,
    JudgeDimensionScore,
    JudgeVerdict,
    RationalePhrase,
    RuleProposal,
    RunState,
    SourceItem,
    SourceRecord,
    StoredProposal,
    TagCount,
    TelemetrySummary,
    Tier0Result,
    Tier0Violation,
    Tier1Check,
    Tier1Result,
    ToolResult,
    VerdictCounts,
)


def test_tool_result_defaults_and_fields() -> None:
    ok = ToolResult(ok=True, data="hello", latency_ms=12)
    assert ok.ok is True
    assert ok.data == "hello"
    assert ok.error is None
    assert ok.latency_ms == 12

    err = ToolResult(ok=False, error="boom")
    assert err.data is None
    assert err.latency_ms == 0


def test_source_item_requires_core_fields() -> None:
    item = SourceItem(
        id="S1",
        url="https://example.com/a",
        title="Example",
        verified_facts=["fact"],
        raw_excerpt="excerpt",
    )
    assert item.injection_flagged is False
    assert item.content_sha256 == ""
    assert item.fetched_at is None
    assert item.origin == "fetched"

    with pytest.raises(ValidationError):
        SourceItem(  # type: ignore[call-arg]
            id="S1",
            url="https://example.com/a",
            title="Example",
            verified_facts=["fact"],
            # raw_excerpt missing
        )


def test_source_record_and_source_item_phase2_fields() -> None:
    now = datetime.now(timezone.utc)
    record = SourceRecord(
        url="https://example.com/a",
        title="Example",
        fetched_at=now,
        content_sha256="abc123",
        excerpt="body text",
        injection_flagged=False,
        origin="fetched",
    )
    assert record.content_sha256 == "abc123"

    user = SourceRecord(
        url="user://pasted-1",
        title="Pasted notes",
        fetched_at=now,
        content_sha256="def456",
        excerpt="my notes",
        origin="user_supplied",
    )
    assert user.origin == "user_supplied"

    item = SourceItem(
        id="S1",
        url=record.url,
        title=record.title,
        verified_facts=["fact"],
        raw_excerpt=record.excerpt,
        fetched_at=record.fetched_at,
        content_sha256=record.content_sha256,
        origin="fetched",
    )
    assert item.content_sha256 == "abc123"


def test_content_brief_format_type_literal() -> None:
    brief = ContentBrief(
        topic="Zone 2",
        format_type="walking_reel",
        angle="keep it simple",
        target_word_min=80,
        target_word_max=140,
        sources=[],
    )
    assert brief.allowed_moment_ids == []
    assert brief.source_hashes == []

    with pytest.raises(ValidationError):
        ContentBrief(
            topic="x",
            format_type="podcast",  # type: ignore[arg-type]
            angle="y",
            target_word_min=1,
            target_word_max=2,
            sources=[],
        )


def test_phase1_source_item_fixture_still_validates() -> None:
    """Phase 1 fixtures omit Phase 2 fields; defaults must keep them loadable."""
    payload = {
        "id": "S1",
        "url": "https://example.com/a",
        "title": "Example",
        "verified_facts": ["fact"],
        "raw_excerpt": "excerpt",
    }
    item = SourceItem.model_validate(payload)
    assert item.content_sha256 == ""
    assert item.origin == "fetched"

    brief = ContentBrief.model_validate(
        {
            "topic": "Zone 2",
            "format_type": "walking_reel",
            "angle": "keep it simple",
            "target_word_min": 80,
            "target_word_max": 140,
            "sources": [payload],
        }
    )
    assert brief.source_hashes == []


def test_tier0_and_tier1_contracts() -> None:
    t0 = Tier0Result(
        passed=False,
        word_count=200,
        violations=[Tier0Violation(rule_id="WORD_BAND", message="too long", excerpt="")],
    )
    assert t0.latency_ms == 0
    assert t0.violations[0].rule_id == "WORD_BAND"

    check = Tier1Check(
        check_id="UNSOURCED_NUMBER",
        passed=False,
        confidence=0.9,
        evidence="42%",
    )
    t1 = Tier1Result(passed=False, checks=[check])
    assert t1.checks[0].check_id == "UNSOURCED_NUMBER"

    with pytest.raises(ValidationError):
        Tier1Check(
            check_id="MADE_UP",  # type: ignore[arg-type]
            passed=True,
            confidence=0.5,
            evidence="x",
        )

    with pytest.raises(ValidationError):
        Tier1Check(
            check_id="UNSOURCED_NUMBER",
            passed=True,
            confidence=1.5,
            evidence="x",
        )


def test_judge_verdict_bounds_and_dimensions() -> None:
    dim = JudgeDimensionScore(
        dimension="friend_test",
        score=4,
        floor=3,
        passed_floor=True,
        rationale="reads human",
    )
    verdict = JudgeVerdict(
        passed=True,
        total_score=24,
        dimensions=[dim],
        actionable_revisions=[],
        summary="ship",
    )
    assert verdict.ship_threshold == 24

    with pytest.raises(ValidationError):
        JudgeDimensionScore(
            dimension="friend_test",
            score=6,
            floor=0,
            passed_floor=True,
            rationale="x",
        )

    with pytest.raises(ValidationError):
        JudgeVerdict(
            passed=False,
            total_score=31,
            dimensions=[],
            actionable_revisions=[],
            summary="x",
        )


def test_gate_summary_and_run_state_machine() -> None:
    now = datetime.now(timezone.utc)
    gate = GateSummary(
        round_num=1,
        tier0=Tier0Result(passed=True, word_count=100),
        tier1=None,
        tier2=None,
        passed=False,
    )
    attempt = DraftAttempt(round_num=1, text="draft", gate=gate)
    state = RunState(
        run_id="run_1",
        profile="sample",
        created_at=now,
        updated_at=now,
        raw_prompt="brief",
        attempts=[attempt],
    )
    assert state.status == "INIT"
    assert state.brief is None
    assert state.memory is None
    assert state.budget == BudgetState()
    assert state.budget.usd_spent == 0.0

    dup = RunState(
        run_id="run_dup",
        profile="sample",
        status="FAILED_DUPLICATE_TOPIC",
        created_at=now,
        updated_at=now,
        raw_prompt="brief",
    )
    assert dup.status == "FAILED_DUPLICATE_TOPIC"

    internal = RunState(
        run_id="run_internal",
        profile="sample",
        status="FAILED_INTERNAL",
        created_at=now,
        updated_at=now,
        raw_prompt="brief",
    )
    assert internal.status == "FAILED_INTERNAL"

    with pytest.raises(ValidationError):
        RunState(
            run_id="run_1",
            profile="sample",
            status="NOT_A_STATUS",  # type: ignore[arg-type]
            created_at=now,
            updated_at=now,
            raw_prompt="brief",
        )


def test_human_feedback_and_approval_manifest() -> None:
    now = datetime.now(timezone.utc)
    fb = HumanFeedback(
        run_id="run_1",
        verdict="approved_with_edits",
        rationale="tighten hook",
        reviewed_at=now,
    )
    assert fb.failure_tags == []
    assert fb.unified_diff == ""

    manifest = ApprovalManifest(
        run_id="run_1",
        normalized_sha256="a" * 64,
        rule_commit_sha="b" * 40,
        approved_at=now,
        approved_text="final copy",
    )
    assert manifest.approved_text == "final copy"

    with pytest.raises(ValidationError):
        HumanFeedback(
            run_id="run_1",
            verdict="maybe",  # type: ignore[arg-type]
            rationale="x",
            reviewed_at=now,
        )


def _annotation_is_raw_dict(annotation: Any) -> bool:
    origin = get_origin(annotation)
    if origin is dict:
        return True
    args = get_args(annotation)
    return any(_annotation_is_raw_dict(arg) for arg in args)


def test_structured_output_schemas_are_strict_mode_safe() -> None:
    """No raw dict[str, Any] in response_format candidates."""
    for model in (
        ToolResult,
        SourceItem,
        SourceRecord,
        ContentBrief,
        Tier1Result,
        JudgeVerdict,
        RunState,
        VerdictCounts,
        TagCount,
        RationalePhrase,
        DiffSample,
        RuleProposal,
        StoredProposal,
        ApplyResult,
        FeedbackSummary,
        TelemetrySummary,
    ):
        assert issubclass(model, BaseModel)
        for name, field in model.model_fields.items():
            assert isinstance(field, FieldInfo)
            assert not _annotation_is_raw_dict(field.annotation), (
                f"{model.__name__}.{name} uses a raw dict annotation"
            )
