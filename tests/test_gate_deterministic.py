from __future__ import annotations

import time
from pathlib import Path

from src.gate_deterministic import run_tier0
from src.schemas import ContentBrief, SourceItem

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PROFILE = REPO_ROOT / "examples" / "sample-creator"
FIXTURES = REPO_ROOT / "evals" / "fixtures"


def _load(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _brief(
    *,
    format_type: str = "walking_reel",
    sources: bool = True,
    wmin: int = 80,
    wmax: int = 140,
) -> ContentBrief:
    src: list[SourceItem] = []
    if sources:
        src = [
            SourceItem(
                id="S1",
                url="https://example.com",
                title="T",
                verified_facts=["f"],
                raw_excerpt="e",
            )
        ]
    return ContentBrief(
        topic="zone 2 walks",
        format_type=format_type,  # type: ignore[arg-type]
        angle="keep it simple",
        target_word_min=wmin,
        target_word_max=wmax,
        sources=src,
    )


def _rule_ids(result) -> set[str]:
    return {v.rule_id for v in result.violations}


def test_rejects_word_band_over() -> None:
    draft = _load("draft_word_band_over.txt")
    result = run_tier0(draft, _brief(), SAMPLE_PROFILE)
    assert result.passed is False
    assert "WORD_BAND" in _rule_ids(result)
    assert result.word_count > 140


def test_rejects_word_band_under() -> None:
    draft = _load("draft_word_band_under.txt")
    result = run_tier0(draft, _brief(), SAMPLE_PROFILE)
    assert result.passed is False
    assert "WORD_BAND" in _rule_ids(result)
    assert result.word_count < 80


def test_rejects_banned_phrase_from_brand_md() -> None:
    draft = _load("draft_banned_phrase.txt")
    result = run_tier0(draft, _brief(), SAMPLE_PROFILE)
    assert result.passed is False
    assert "BANNED_PHRASE" in _rule_ids(result)
    banned = [v for v in result.violations if v.rule_id == "BANNED_PHRASE"]
    blob = " ".join(f"{v.message} {v.excerpt}" for v in banned).lower()
    assert "game changer" in blob


def test_rejects_spoken_stats_on_walking_reel_e8() -> None:
    draft = _load("draft_spoken_stats_e8.txt")
    result = run_tier0(draft, _brief(format_type="walking_reel"), SAMPLE_PROFILE)
    assert result.passed is False
    assert "SPOKEN_STATS_WALKING_REEL" in _rule_ids(result)


def test_rejects_missing_source_citation() -> None:
    draft = _load("draft_missing_source.txt")
    result = run_tier0(draft, _brief(sources=True), SAMPLE_PROFILE)
    assert result.passed is False
    assert "MISSING_SOURCE" in _rule_ids(result)


def test_passes_known_good_draft_under_5ms() -> None:
    draft = _load("draft_good_walking_reel.txt")
    brief = _brief()
    start = time.perf_counter()
    result = run_tier0(draft, brief, SAMPLE_PROFILE)
    elapsed = time.perf_counter() - start
    assert result.passed is True
    assert result.violations == []
    assert 80 <= result.word_count <= 140
    assert elapsed < 0.005
    assert result.latency_ms < 5
