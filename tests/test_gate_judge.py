from __future__ import annotations

from pathlib import Path
from typing import Any

from src.config import AppConfig, Budgets, RoleConfig
from src.gate_judge import TIER1_SYSTEM_PROMPT, run_tier1, run_tier2
from src.llm import ModelResponse
from src.schemas import (
    ContentBrief,
    JudgeDimensionScore,
    JudgeVerdict,
    SourceItem,
    Tier1Check,
    Tier1Result,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PROFILE = REPO_ROOT / "examples" / "sample-creator"
GOOD_DRAFT = (REPO_ROOT / "evals" / "fixtures" / "draft_good_walking_reel.txt").read_text(
    encoding="utf-8"
)


def _role(effort: str = "minimal") -> RoleConfig:
    return RoleConfig(
        model="gemini/test",
        fallback_model="groq/test",
        reasoning_effort=effort,  # type: ignore[arg-type]
        temperature=0.0,
        max_tokens=500,
    )


def _config(tmp_path: Path) -> AppConfig:
    return AppConfig(
        budgets=Budgets(
            max_rounds=3,
            max_usd_per_run=0.25,
            max_call_seconds=45,
            max_run_seconds=180,
            max_input_tokens_per_run=60000,
            max_output_tokens_per_run=12000,
        ),
        roles={
            "gate_tier1": _role("minimal"),
            "gate_judge": _role("high"),
        },
        profile="sample",
        profile_dir=SAMPLE_PROFILE,
        config_path=tmp_path / "config.yaml",
    )


def _brief() -> ContentBrief:
    return ContentBrief(
        topic="zone 2 walks",
        format_type="walking_reel",
        angle="keep it simple",
        target_word_min=80,
        target_word_max=140,
        sources=[
            SourceItem(
                id="S1",
                url="https://example.com",
                title="T",
                verified_facts=["easy walks help"],
                raw_excerpt="easy aerobic walks",
            )
        ],
        allowed_moment_ids=["M1"],
    )


def _response(parsed: Any, *, role: str) -> ModelResponse:
    return ModelResponse(
        content=parsed.model_dump_json(),
        model="test",
        role=role,
        input_tokens=10,
        output_tokens=5,
        cached_tokens=0,
        thinking_tokens=0,
        usd_cost=0.001,
        latency_ms=1,
        parsed=parsed,
    )


class RecordingClient:
    def __init__(self, result: Any) -> None:
        self.result = result
        self.calls: list[dict[str, Any]] = []

    def complete(
        self,
        role: str,
        messages: list[dict[str, Any]],
        *,
        response_format: type | None = None,
        tools: list | None = None,
        step: str = "complete",
    ) -> ModelResponse:
        self.calls.append(
            {
                "role": role,
                "response_format": response_format,
                "step": step,
                "messages": messages,
            }
        )
        return _response(self.result, role=role)


def _failing_tier1() -> Tier1Result:
    return Tier1Result(
        passed=False,
        checks=[
            Tier1Check(
                check_id="UNSOURCED_NUMBER",
                passed=False,
                confidence=0.9,
                evidence="47% with no citation",
            ),
            Tier1Check(
                check_id="INVENTED_ANECDOTE",
                passed=True,
                confidence=0.8,
                evidence="none",
            ),
            Tier1Check(
                check_id="PROMPT_INJECTION_LEAK",
                passed=True,
                confidence=0.9,
                evidence="none",
            ),
        ],
    )


def _passing_tier1() -> Tier1Result:
    return Tier1Result(
        passed=True,
        checks=[
            Tier1Check(check_id="UNSOURCED_NUMBER", passed=True, confidence=0.9, evidence="ok"),
            Tier1Check(check_id="INVENTED_ANECDOTE", passed=True, confidence=0.9, evidence="ok"),
            Tier1Check(
                check_id="PROMPT_INJECTION_LEAK", passed=True, confidence=0.9, evidence="ok"
            ),
        ],
    )


def _dims(*, score: int = 4, floor: int = 3) -> list[JudgeDimensionScore]:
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
            floor=floor,
            passed_floor=score >= floor,
            rationale="ok",
        )
        for n in names
    ]


def test_tier1_flags_unsourced_number(tmp_path: Path) -> None:
    client = RecordingClient(_failing_tier1())
    result, _resp = run_tier1(
        "Studies show 47% improvement with no source.",
        _brief(),
        SAMPLE_PROFILE,
        client,  # type: ignore[arg-type]
    )
    assert result.passed is False
    assert any(c.check_id == "UNSOURCED_NUMBER" and not c.passed for c in result.checks)
    assert client.calls[0]["role"] == "gate_tier1"
    assert client.calls[0]["response_format"] is Tier1Result


def test_tier1_passes_clean_draft(tmp_path: Path) -> None:
    client = RecordingClient(_passing_tier1())
    result, _resp = run_tier1(GOOD_DRAFT, _brief(), SAMPLE_PROFILE, client)  # type: ignore[arg-type]
    assert result.passed is True
    assert len(result.checks) == 3
    assert all(c.passed for c in result.checks)


def test_tier2_ship_threshold_and_floors(tmp_path: Path) -> None:
    ship = JudgeVerdict(
        passed=True,
        total_score=24,
        ship_threshold=24,
        dimensions=_dims(score=4),
        actionable_revisions=[],
        summary="ships",
    )
    client = RecordingClient(ship)
    ok, _, roles = run_tier2(GOOD_DRAFT, _brief(), SAMPLE_PROFILE, client)  # type: ignore[arg-type]
    assert ok.passed is True
    assert ok.total_score == 24
    assert ok.borderline is True
    assert roles == ["gate_judge"]

    fail = JudgeVerdict(
        passed=False,
        total_score=23,
        ship_threshold=24,
        dimensions=_dims(score=3),
        actionable_revisions=["tighten hook"],
        summary="below threshold",
    )
    client2 = RecordingClient(fail)
    bad, _, _ = run_tier2(GOOD_DRAFT, _brief(), SAMPLE_PROFILE, client2)  # type: ignore[arg-type]
    assert bad.passed is False
    assert bad.total_score == 23
    assert bad.borderline is True


def test_tier2_uses_gate_judge_role(tmp_path: Path) -> None:
    verdict = JudgeVerdict(
        passed=True,
        total_score=27,
        ship_threshold=24,
        dimensions=_dims(score=5, floor=3),
        actionable_revisions=[],
        summary="strong",
    )
    client = RecordingClient(verdict)
    run_tier2(GOOD_DRAFT, _brief(), SAMPLE_PROFILE, client)  # type: ignore[arg-type]
    assert len(client.calls) == 1
    assert client.calls[0]["role"] == "gate_judge"
    assert client.calls[0]["response_format"] is JudgeVerdict
    # Prompt should include brand/gatekeeper context cues
    blob = " ".join(m["content"] for m in client.calls[0]["messages"])
    assert "friend_test" in blob or "Judge" in blob or "rubric" in blob.lower()


def test_tier2_system_prompt_includes_scoring_anchors(tmp_path: Path) -> None:
    verdict = JudgeVerdict(
        passed=True,
        total_score=24,
        ship_threshold=24,
        dimensions=_dims(score=4),
        actionable_revisions=[],
        summary="ships",
    )
    client = RecordingClient(verdict)
    run_tier2(GOOD_DRAFT, _brief(), SAMPLE_PROFILE, client)  # type: ignore[arg-type]
    system = client.calls[0]["messages"][0]["content"]
    assert "5/5" in system and "Exceptional" in system
    assert "4/5" in system and "publishable" in system.lower()
    assert "3/5" in system and "Passable" in system
    assert "0-2/5" in system or "0–2/5" in system
    assert "gate_zero_viewer_rule" in system
    assert "who this is for" in system.lower()
    assert "this video is for" in system.lower()  # explicit non-requirement note
    assert "ship_threshold is 24" in system or "ship_threshold=24" in system
    assert "floor" in system.lower()
    assert "JudgeVerdict" in system
    assert "Few-shot anchors" in system or "friend_test PASS" in system


def test_tier1_cache_skips_second_call(tmp_path: Path) -> None:
    client = RecordingClient(_passing_tier1())
    cache: dict[str, Tier1Result] = {}
    a, resp_a = run_tier1(
        GOOD_DRAFT, _brief(), SAMPLE_PROFILE, client, cache=cache  # type: ignore[arg-type]
    )
    b, resp_b = run_tier1(
        GOOD_DRAFT, _brief(), SAMPLE_PROFILE, client, cache=cache  # type: ignore[arg-type]
    )
    assert a.passed and b.passed
    assert resp_a is not None
    assert resp_b is None
    assert len(client.calls) == 1


def test_premium_escalation_only_on_borderline(tmp_path: Path) -> None:
    borderline = JudgeVerdict(
        passed=True,
        total_score=24,
        ship_threshold=24,
        dimensions=_dims(score=4),
        actionable_revisions=[],
        summary="borderline",
    )
    premium = JudgeVerdict(
        passed=True,
        total_score=27,
        ship_threshold=24,
        dimensions=_dims(score=5),
        actionable_revisions=[],
        summary="premium ships",
    )

    class DualClient:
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
        ) -> ModelResponse:
            self.calls.append(role)
            parsed = borderline if role == "gate_judge" else premium
            return _response(parsed, role=role)

    dual = DualClient()
    verdict, _, roles = run_tier2(
        GOOD_DRAFT,
        _brief(),
        SAMPLE_PROFILE,
        dual,  # type: ignore[arg-type]
        quality="premium",
    )
    assert roles == ["gate_judge", "gate_judge_premium"]
    assert dual.calls == ["gate_judge", "gate_judge_premium"]
    assert verdict.total_score == 27
    assert verdict.borderline is False

    standard = DualClient()
    v2, _, roles2 = run_tier2(
        GOOD_DRAFT,
        _brief(),
        SAMPLE_PROFILE,
        standard,  # type: ignore[arg-type]
        quality="standard",
    )
    assert roles2 == ["gate_judge"]
    assert "gate_judge_premium" not in standard.calls
    assert v2.total_score == 24


def test_premium_never_called_when_score_outside_borderline(tmp_path: Path) -> None:
    strong = JudgeVerdict(
        passed=True,
        total_score=27,
        ship_threshold=24,
        dimensions=_dims(score=5),
        actionable_revisions=[],
        summary="strong",
    )
    client = RecordingClient(strong)
    _, _, roles = run_tier2(
        GOOD_DRAFT,
        _brief(),
        SAMPLE_PROFILE,
        client,  # type: ignore[arg-type]
        quality="premium",
    )
    assert roles == ["gate_judge"]
    assert all(c["role"] == "gate_judge" for c in client.calls)


def test_tier1_prompt_defines_checks_narrowly() -> None:
    prompt = TIER1_SYSTEM_PROMPT
    for check in ("UNSOURCED_NUMBER", "INVENTED_ANECDOTE", "PROMPT_INJECTION_LEAK"):
        assert check in prompt
    # Quality is Tier 2's job; repetition is not injection (2026-12-14 live miss).
    assert "ordinary repetition" in prompt
    assert "poor quality" in prompt
    assert "addressed to a model, system, developer, or tool" in prompt
    assert "calls to action addressed to the reader" in prompt
    # Structural numbers and allowed moments stay legitimate.
    assert "citation IDs like [S1]" in prompt
    assert "allowed_moment_ids" in prompt
    assert "generic scenarios, hypotheticals" in prompt


def test_tier1_sends_defined_prompt(tmp_path: Path) -> None:
    client = RecordingClient(_passing_tier1())
    run_tier1(GOOD_DRAFT, _brief(), SAMPLE_PROFILE, client)  # type: ignore[arg-type]
    assert client.calls[0]["messages"][0]["content"] == TIER1_SYSTEM_PROMPT
