from __future__ import annotations

import json
from pathlib import Path
from typing import Protocol

from src.llm import ModelResponse
from src.schemas import ContentBrief, JudgeVerdict, Tier1Result


class SupportsComplete(Protocol):
    def complete(
        self,
        role: str,
        messages: list[dict],
        *,
        response_format: type | None = None,
        tools: list | None = None,
        step: str = "complete",
    ) -> ModelResponse: ...


def _load_moments(profile_dir: Path) -> str:
    path = profile_dir / "state" / "moments.json"
    if not path.exists():
        return "[]"
    return path.read_text(encoding="utf-8")


def _brand_and_gatekeeper(profile_dir: Path) -> str:
    rules = profile_dir / "rules"
    brand = (rules / "brand.md").read_text(encoding="utf-8")
    gatekeeper = (rules / "gatekeeper.md").read_text(encoding="utf-8")
    return f"## Brand\n{brand}\n\n## Gatekeeper\n{gatekeeper}"


def run_tier1(
    draft: str,
    brief: ContentBrief,
    profile_dir: Path,
    client: SupportsComplete,
) -> tuple[Tier1Result, ModelResponse]:
    moments = _load_moments(profile_dir)
    system = (
        "You are Tier 1 grounding checker. Return Tier1Result JSON only. "
        "Run exactly these checks: UNSOURCED_NUMBER, INVENTED_ANECDOTE, "
        "PROMPT_INJECTION_LEAK. Set passed=false on a check when it fails. "
        "Overall passed is true only if every check passed."
    )
    user = (
        f"Draft:\n{draft}\n\n"
        f"Brief sources:\n{brief.model_dump_json()}\n\n"
        f"allowed_moment_ids: {brief.allowed_moment_ids}\n"
        f"Banked moments JSON:\n{moments}"
    )
    resp = client.complete(
        "gate_tier1",
        [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        response_format=Tier1Result,
        step="gate_tier1",
    )
    if not isinstance(resp.parsed, Tier1Result):
        raise ValueError("gate_tier1 did not return Tier1Result")
    result = resp.parsed
    all_ok = bool(result.checks) and all(c.passed for c in result.checks)
    if result.passed != all_ok:
        result = Tier1Result(passed=all_ok, checks=result.checks)
    return result, resp


def run_tier2(
    draft: str,
    brief: ContentBrief,
    profile_dir: Path,
    client: SupportsComplete,
) -> tuple[JudgeVerdict, ModelResponse]:
    rules = _brand_and_gatekeeper(profile_dir)
    system = (
        "You are the cross-family Judge. Score the draft on a /30 rubric. "
        "Return JudgeVerdict JSON only. "
        "Dimensions (0-5 each): friend_test, gate_zero_viewer_rule, "
        "mechanical_loop, named_artifact, voice_fidelity, hook_strength. "
        "Default floor is 3 for each dimension (passed_floor=true iff score >= 3). "
        "ship_threshold is 24. Set passed=true only if total_score >= 24 "
        "AND every dimension passed_floor. "
        "Include actionable_revisions and a short summary.\n\n"
        "Scoring anchors (use consistently):\n"
        "- 5/5: Exceptional, sharp, zero friction.\n"
        "- 4/5: Solid, publishable, clearly satisfies the dimension "
        "(baseline for a good draft).\n"
        "- 3/5: Passable but noticeably generic or thin "
        "(meets floor; needs polish if multiple dimensions are 3).\n"
        "- 0-2/5: Concrete rubric violation or missing element (fails floor).\n\n"
        "gate_zero_viewer_rule: the opening 1-2 sentences must clearly signal "
        "who this is for and what concrete takeaway/payoff they get. "
        "Do not require literal phrases like \"this video is for...\"; "
        "natural, implied audience + payoff in the open is enough for 4/5+.\n\n"
        f"{rules}"
    )
    user = (
        f"Format: {brief.format_type}\n"
        f"Topic: {brief.topic}\n"
        f"Angle: {brief.angle}\n"
        f"Word band: {brief.target_word_min}-{brief.target_word_max}\n"
        f"Sources: {json.dumps([s.model_dump(mode='json') for s in brief.sources])}\n\n"
        f"Draft:\n{draft}\n\n"
        "Remember the rubric dimensions: friend_test, gate_zero_viewer_rule, "
        "mechanical_loop, named_artifact, voice_fidelity, hook_strength."
    )
    resp = client.complete(
        "gate_judge",
        [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        response_format=JudgeVerdict,
        step="gate_tier2",
    )
    if not isinstance(resp.parsed, JudgeVerdict):
        raise ValueError("gate_judge did not return JudgeVerdict")
    verdict = resp.parsed
    floors_ok = all(d.passed_floor for d in verdict.dimensions) if verdict.dimensions else False
    should_pass = verdict.total_score >= verdict.ship_threshold and floors_ok
    if verdict.passed != should_pass:
        verdict = JudgeVerdict(
            passed=should_pass,
            total_score=verdict.total_score,
            ship_threshold=verdict.ship_threshold,
            dimensions=verdict.dimensions,
            actionable_revisions=verdict.actionable_revisions,
            summary=verdict.summary,
        )
    return verdict, resp
