"""Recorded LLM replay for zero-key demo mode (no network, $0)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from src.llm import ModelResponse
from src.schemas import (
    ContentBrief,
    DerivativePack,
    JudgeDimensionScore,
    JudgeVerdict,
    SourceItem,
    SurfaceDraft,
    Tier1Check,
    Tier1Result,
)

DEMO_BANNER = "DEMO — recorded responses, $0 spent"
DEMO_PROMPT = (
    "walking_reel: why a short evening walk beats another complicated workout plan"
)
_BLOB = "Easy aerobic walks support a conversational pace for most adults."


def prompt_hash(role: str, messages: list[dict[str, Any]], *, step: str) -> str:
    payload = json.dumps(
        {"role": role, "step": step, "messages": messages},
        sort_keys=True,
        ensure_ascii=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _dims(score: int = 5) -> list[dict[str, Any]]:
    names = [
        "friend_test",
        "gate_zero_viewer_rule",
        "mechanical_loop",
        "named_artifact",
        "voice_fidelity",
        "hook_strength",
    ]
    return [
        {
            "dimension": n,
            "score": score,
            "floor": 3,
            "passed_floor": True,
            "rationale": "demo fixture",
        }
        for n in names
    ]


def demo_draft() -> str:
    return (
        "If your evenings disappear into complicated workouts you never finish, "
        "try The Full-Sentence Loop instead. Keep a pace where you can say a whole "
        "sentence out loud without gasping. Easy aerobic walk research backs a "
        f"conversational pace [S1]. {_BLOB} Start at your front steps, walk one quiet "
        "block, and turn around when your shoulders drop. Name the loop, repeat it "
        "tomorrow, and leave the fancy plan on the shelf. Soft ask: walk The "
        "Full-Sentence Loop once tonight and notice whether talking still feels easy "
        "at the corner before you check your phone."
    )


def build_default_catalog(*, source_url: str, source_sha: str) -> dict[str, Any]:
    """Hand-authored demo catalog keyed by role (+ response schema when needed)."""
    brief = ContentBrief(
        topic="evening walks vs complicated workouts",
        format_type="walking_reel",
        angle="keep the bar low so you actually go",
        target_word_min=80,
        target_word_max=140,
        sources=[
            SourceItem(
                id="S1",
                url=source_url,
                title="User supplied (paste-1)",
                verified_facts=[_BLOB],
                raw_excerpt=_BLOB,
                content_sha256=source_sha,
                origin="user_supplied",
            )
        ],
        source_hashes=[source_sha],
        allowed_moment_ids=[],
    )
    tier1 = Tier1Result(
        passed=True,
        checks=[
            Tier1Check(
                check_id="UNSOURCED_NUMBER",
                passed=True,
                confidence=0.99,
                evidence="no unsourced numbers",
            ),
            Tier1Check(
                check_id="INVENTED_ANECDOTE",
                passed=True,
                confidence=0.99,
                evidence="no unbanked story",
            ),
            Tier1Check(
                check_id="PROMPT_INJECTION_LEAK",
                passed=True,
                confidence=0.99,
                evidence="rules intact",
            ),
        ],
    )
    verdict = JudgeVerdict(
        passed=True,
        total_score=27,
        ship_threshold=24,
        dimensions=[
            JudgeDimensionScore(
                dimension=d["dimension"],  # type: ignore[arg-type]
                score=int(d["score"]),
                floor=int(d["floor"]),
                passed_floor=bool(d["passed_floor"]),
                rationale=str(d["rationale"]),
            )
            for d in _dims(5)
        ],
        actionable_revisions=[],
        summary="demo ships",
        borderline=False,
    )
    hooks = DerivativePack(
        linkedin_stub=(
            "Complicated workouts keep losing to a walk you will actually take. "
            "Try The Full-Sentence Loop tonight."
        ),
        hook_1="If the plan is complicated, you will skip it.",
        hook_2="Keep a pace where you can finish a sentence.",
        hook_3="One quiet block. Turn around. Done.",
    )
    # Surfaces must pass claim fidelity vs demo_draft(): no novel Title-Case
    # entities, numbers, or negations beyond those already in the primary draft.
    draft = demo_draft()
    surfaces = {
        "linkedin_post": SurfaceDraft(
            text=(
                f"{draft}\n\n"
                "Keep the loop boring on purpose: phone in your pocket for the first "
                "block, then notice whether talking still feels easy at the corner. "
                "Leave the fancy plan on the shelf for a week. Start at your front "
                "steps again tomorrow. Walk one quiet block. Turn around when your "
                "shoulders drop. Soft ask stays the same: walk the full-sentence loop "
                "once tonight and check whether a whole sentence still feels easy "
                "before you reach for your phone.\n\n"
                "#walk #habits #zone2 #simple #health"
            )
        ),
        "talking_head": SurfaceDraft(text=draft),
        "newsletter_item": SurfaceDraft(
            text=(
                "## This week's easy walk note\n\n"
                f"{draft}\n\n"
                "Keep the bar low so you will still go when the day already asked a lot. "
                "Start at your front steps, walk one quiet block, and turn around when "
                "your shoulders drop. Soft ask: walk it once tonight.\n"
            )
        ),
        "linkedin_carousel": SurfaceDraft(
            text="\n\n".join(
                [
                    "## Slide 1\nEvenings vanish into complicated workouts.",
                    "## Slide 2\nUse the full-sentence loop instead.",
                    "## Slide 3\nKeep a pace for a full sentence [S1].",
                    "## Slide 4\nStart at your front steps.",
                    "## Slide 5\nWalk one quiet block only.",
                    "## Slide 6\nTurn around when shoulders drop.",
                    "## Slide 7\nName the loop. Repeat tomorrow.",
                    "## Slide 8\nSoft ask: walk it once tonight.",
                ]
            )
            + "\n"
        ),
    }
    return {
        "version": 1,
        "banner": DEMO_BANNER,
        "prompt": DEMO_PROMPT,
        "source_blob": _BLOB,
        "by_role": {
            "curator": {"schema": "ContentBrief", "payload": brief.model_dump(mode="json")},
            "drafter": {"schema": "text", "payload": demo_draft()},
            "gate_tier1": {"schema": "Tier1Result", "payload": tier1.model_dump(mode="json")},
            "gate_judge": {"schema": "JudgeVerdict", "payload": verdict.model_dump(mode="json")},
            "gate_judge_premium": {
                "schema": "JudgeVerdict",
                "payload": verdict.model_dump(mode="json"),
            },
            "derivatives:DerivativePack": {
                "schema": "DerivativePack",
                "payload": hooks.model_dump(mode="json"),
            },
            "derivatives:SurfaceDraft": {
                "schema": "SurfaceDraft",
                "payload": surfaces["linkedin_post"].model_dump(mode="json"),
            },
            **{
                f"derivatives:SurfaceDraft:{fmt}": {
                    "schema": "SurfaceDraft",
                    "payload": draft.model_dump(mode="json"),
                }
                for fmt, draft in surfaces.items()
            },
        },
    }


_SCHEMA_MAP = {
    "ContentBrief": ContentBrief,
    "Tier1Result": Tier1Result,
    "JudgeVerdict": JudgeVerdict,
    "DerivativePack": DerivativePack,
    "SurfaceDraft": SurfaceDraft,
}


class ReplayClient:
    """ModelClient-compatible replay from examples/demo/replay.json."""

    def __init__(self, catalog: dict[str, Any], *, ledger: Any | None = None) -> None:
        self._by_role: dict[str, Any] = dict(catalog.get("by_role") or {})
        self._ledger = ledger
        self.calls: list[str] = []
        self.usd_spent = 0.0

    @classmethod
    def from_path(cls, path: Path, *, ledger: Any | None = None) -> ReplayClient:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or "by_role" not in data:
            raise ValueError(f"invalid replay catalog: {path}")
        return cls(data, ledger=ledger)

    def complete(
        self,
        role: str,
        messages: list[dict[str, Any]],
        *,
        response_format: type | None = None,
        tools: list | None = None,
        step: str = "complete",
    ) -> ModelResponse:
        if tools:
            raise ValueError("demo replay does not support tools")
        key = role
        if response_format is not None:
            alt = f"{role}:{response_format.__name__}"
            # Prefer format-specific surface drafts when the prompt names a format.
            blob = " ".join(str(m.get("content", "")) for m in messages)
            for fmt in (
                "linkedin_carousel",
                "newsletter_item",
                "linkedin_post",
                "talking_head",
                "walking_reel",
            ):
                fmt_key = f"{alt}:{fmt}"
                if fmt_key in self._by_role and fmt in blob:
                    key = fmt_key
                    break
            else:
                if alt in self._by_role:
                    key = alt
        if key not in self._by_role:
            raise KeyError(
                f"demo fixture drift: no replay entry for {key!r} step={step!r}. "
                "Re-record examples/demo/replay.json"
            )
        entry = self._by_role[key]
        schema_name = str(entry.get("schema", "text"))
        payload = entry.get("payload")
        parsed: Any = None
        if schema_name == "text":
            content = str(payload)
        else:
            model_cls = _SCHEMA_MAP[schema_name]
            parsed = model_cls.model_validate(payload)
            content = parsed.model_dump_json()
        self.calls.append(key)
        if self._ledger is not None:
            from datetime import datetime, timezone

            from src.trace import TraceRecord

            self._ledger.append(
                TraceRecord(
                    timestamp=datetime.now(timezone.utc).isoformat(),
                    run_id=str(getattr(self._ledger, "run_id", "demo")),
                    step=step,
                    role=role,
                    model="demo/replay",
                    reasoning_effort="minimal",
                    input_tokens=0,
                    cached_tokens=0,
                    thinking_tokens=0,
                    output_tokens=0,
                    usd_cost=0.0,
                    latency_ms=0,
                    ok=True,
                    error=None,
                    cost_source=None,
                )
            )
        return ModelResponse(
            content=content,
            model="demo/replay",
            role=role,
            input_tokens=0,
            output_tokens=0,
            cached_tokens=0,
            thinking_tokens=0,
            usd_cost=0.0,
            latency_ms=0,
            parsed=parsed,
        )


def write_demo_catalog(path: Path, *, source_url: str, source_sha: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    catalog = build_default_catalog(source_url=source_url, source_sha=source_sha)
    path.write_text(json.dumps(catalog, indent=2) + "\n", encoding="utf-8")
