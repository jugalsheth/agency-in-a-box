"""Offline cost-shape assertions for a fully mocked pack run (Slice G)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import hashlib

from src.config import AppConfig, Budgets, RoleConfig
from src.loop import AgencyLoop
from src.llm import ModelResponse
from src.schemas import (
    ContentBrief,
    ContentPack,
    DerivativePack,
    JudgeDimensionScore,
    JudgeVerdict,
    PackCosts,
    SourceItem,
    SurfaceDraft,
    Tier1Check,
    Tier1Result,
)

_BLOB = "Easy aerobic walks support a conversational pace."
_BLOB_SHA = hashlib.sha256(_BLOB.encode("utf-8")).hexdigest()
_BLOB_URL = f"user://paste-1-{_BLOB_SHA[:12]}"

REPO = Path(__file__).resolve().parents[1]
SAMPLE = REPO / "examples" / "sample-creator"
WHEN = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)


def _role() -> RoleConfig:
    return RoleConfig(
        model="gemini/test",
        fallback_model="groq/test",
        reasoning_effort="minimal",
        temperature=0.0,
        max_tokens=500,
    )


def _cfg(tmp: Path) -> AppConfig:
    return AppConfig(
        budgets=Budgets(
            max_rounds=3,
            max_usd_per_run=1.0,
            max_call_seconds=45,
            max_run_seconds=180,
            max_input_tokens_per_run=60000,
            max_output_tokens_per_run=12000,
        ),
        roles={
            "curator": _role(),
            "drafter": _role(),
            "gate_tier1": _role(),
            "gate_judge": _role(),
            "gate_judge_premium": _role(),
            "derivatives": _role(),
        },
        profile="sample",
        profile_dir=SAMPLE,
        config_path=tmp / "config.yaml",
    )


def _resp(parsed: Any, *, role: str) -> ModelResponse:
    content = parsed if isinstance(parsed, str) else parsed.model_dump_json()
    return ModelResponse(
        content=content if isinstance(content, str) else str(content),
        model="test",
        role=role,
        input_tokens=10,
        output_tokens=5,
        cached_tokens=0,
        thinking_tokens=0,
        usd_cost=0.01,
        latency_ms=1,
        parsed=None if isinstance(parsed, str) else parsed,
    )


def _dims(score: int = 4) -> list[JudgeDimensionScore]:
    names = [
        "friend_test",
        "gate_zero_viewer_rule",
        "mechanical_loop",
        "named_artifact",
        "voice_fidelity",
        "hook_strength",
    ]
    return [
        JudgeDimensionScore(
            dimension=n,  # type: ignore[arg-type]
            score=score,
            floor=3,
            passed_floor=score >= 3,
            rationale="ok",
        )
        for n in names
    ]


class PackShapeClient:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.draft = (
            "If you want an easier evening walk without turning it into a workout, "
            "try The Full-Sentence Loop. Keep a pace where you can say a whole sentence "
            "out loud without gasping. Research on easy aerobic walks backs a "
            "conversational pace [S1]. Start at your front steps, walk one quiet block, "
            "and turn around when your shoulders drop. Name the loop, repeat it tomorrow, "
            "and leave the fancy training plans alone for a week. Soft ask: walk The "
            "Full-Sentence Loop once tonight and notice whether talking still feels easy "
            "at the corner before you check your phone again."
        )

    def complete(
        self,
        role: str,
        messages: list[dict[str, Any]],
        *,
        response_format: type | None = None,
        tools: list | None = None,
        step: str = "complete",
    ) -> ModelResponse:
        self.calls.append(role)
        if role == "curator":
            brief = ContentBrief(
                topic="easy walks",
                format_type="walking_reel",
                angle="simple",
                target_word_min=80,
                target_word_max=140,
                sources=[
                    SourceItem(
                        id="S1",
                        url=_BLOB_URL,
                        title="User supplied (paste-1)",
                        verified_facts=[_BLOB],
                        raw_excerpt=_BLOB,
                        content_sha256=_BLOB_SHA,
                        origin="user_supplied",
                    )
                ],
                source_hashes=[_BLOB_SHA],
            )
            return _resp(brief, role=role)
        if role == "drafter":
            return _resp(self.draft, role=role)
        if role == "gate_tier1":
            return _resp(
                Tier1Result(
                    passed=True,
                    checks=[
                        Tier1Check(
                            check_id="UNSOURCED_NUMBER",
                            passed=True,
                            confidence=0.9,
                            evidence="ok",
                        ),
                        Tier1Check(
                            check_id="INVENTED_ANECDOTE",
                            passed=True,
                            confidence=0.9,
                            evidence="ok",
                        ),
                        Tier1Check(
                            check_id="PROMPT_INJECTION_LEAK",
                            passed=True,
                            confidence=0.9,
                            evidence="ok",
                        ),
                    ],
                ),
                role=role,
            )
        if role in {"gate_judge", "gate_judge_premium"}:
            return _resp(
                JudgeVerdict(
                    passed=True,
                    total_score=27,
                    ship_threshold=24,
                    dimensions=_dims(5),
                    actionable_revisions=[],
                    summary="ships",
                    borderline=False,
                ),
                role=role,
            )
        if role == "derivatives":
            if response_format is DerivativePack:
                return _resp(
                    DerivativePack(
                        linkedin_stub="Easy walk stub.",
                        hook_1="Try the loop.",
                        hook_2="Talk while you walk.",
                        hook_3="One block is enough.",
                    ),
                    role=role,
                )
            return _resp(SurfaceDraft(text=self.draft + " LinkedIn cut."), role=role)
        raise AssertionError(f"unexpected role {role}")


def test_pack_cost_shape_call_counts(tmp_path: Path) -> None:
    """Call budget for a pack: curator 1, drafter ≤3, tier1/judge ≤1 per round,
    derivatives ≤1 per surface (+ hooks), research 0 LLM, no premium on standard.
    """
    runs = tmp_path / "runs"
    client = PackShapeClient()
    # Supply a pasted source so research needs no fetch LLM.
    loop = AgencyLoop(_cfg(tmp_path), client, runs)
    state = loop.start(
        "easy evening walk tip",
        text_blobs=[_BLOB],
        build_pack=True,
        formats=["walking_reel", "linkedin_post"],
        quality="standard",
    )
    assert state.status == "PASSED_GATE"
    counts: dict[str, int] = {}
    for role in client.calls:
        counts[role] = counts.get(role, 0) + 1

    assert counts.get("curator", 0) == 1
    assert counts.get("drafter", 0) <= 3
    assert counts.get("drafter", 0) >= 1
    assert counts.get("gate_tier1", 0) <= counts.get("drafter", 0)
    assert counts.get("gate_judge", 0) <= counts.get("drafter", 0)
    assert "gate_judge_premium" not in counts
    # hooks (1) + ≤1 call per extra surface (allow one fidelity retry each)
    extra_surfaces = 1  # linkedin_post; walking_reel is primary (no LLM)
    assert 1 <= counts.get("derivatives", 0) <= 1 + extra_surfaces * 2
    pack = ContentPack.model_validate_json(
        (runs / state.run_id / "pack" / "pack.json").read_text(encoding="utf-8")
    )
    assert isinstance(pack.costs, PackCosts)
    assert state.budget.usd_spent > 0
    # Cost report artifact from the pack run
    report = {
        "roles": counts,
        "usd_spent": state.budget.usd_spent,
        "pack_status": pack.status,
    }
    assert report["roles"]["curator"] == 1
    assert "gate_judge_premium" not in report["roles"]
