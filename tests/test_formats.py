from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from src.config import load_config
from src.formats import (
    CORE_FORMATS,
    assert_enabled_format_files,
    load_formats_enabled,
    parse_format_rules,
)
from src.gate_deterministic import run_tier0
from src.schemas import ContentBrief, SourceItem

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE = REPO_ROOT / "examples" / "sample-creator"
TECH = REPO_ROOT / "examples" / "sample-tech-educator"


def _brief(
    format_type: str,
    *,
    wmin: int,
    wmax: int,
    sources: list[SourceItem] | None = None,
) -> ContentBrief:
    return ContentBrief(
        topic="t",
        format_type=format_type,  # type: ignore[arg-type]
        angle="a",
        target_word_min=wmin,
        target_word_max=wmax,
        sources=sources or [],
    )


def test_sample_profile_ships_all_core_format_files() -> None:
    for name in CORE_FORMATS:
        path = SAMPLE / "rules" / "formats" / f"{name}.md"
        assert path.is_file(), f"missing format file: {path}"
    assert (SAMPLE / "rules" / "strategy.md").is_file()
    for name in CORE_FORMATS:
        exemplar_dir = SAMPLE / "rules" / "exemplars" / name
        files = list(exemplar_dir.glob("*.md"))
        assert len(files) >= 2, f"need ≥2 exemplars for {name}"


def test_parse_format_rules_from_markdown() -> None:
    linkedin = (SAMPLE / "rules" / "formats" / "linkedin_post.md").read_text(
        encoding="utf-8"
    )
    rules = parse_format_rules(linkedin)
    assert rules.band_unit == "chars"
    assert rules.band_min == 900
    assert rules.band_max == 1500
    assert rules.hashtag_max == 5

    carousel = (SAMPLE / "rules" / "formats" / "linkedin_carousel.md").read_text(
        encoding="utf-8"
    )
    cr = parse_format_rules(carousel)
    assert cr.slide_min == 6
    assert cr.slide_max == 10
    assert cr.slide1_max_words == 8

    news = (SAMPLE / "rules" / "formats" / "newsletter_item.md").read_text(
        encoding="utf-8"
    )
    nr = parse_format_rules(news)
    assert nr.band_unit == "words"
    assert nr.band_min == 120
    assert nr.band_max == 200
    assert nr.max_cited_links == 1


def _linkedin_good() -> str:
    body = (
        "Most recovery advice is a spreadsheet wearing a hoodie.\n\n"
        "I stopped optimizing rest and started walking twenty minutes "
        "after hard client blocks. No podcast. No pace target. Just legs "
        "and air until the day feels smaller. The walk is not a trophy. "
        "It is a quiet reset that fits between meetings without a plan. "
        "I keep the same loop so there is nothing left to decide. "
        "Shoes by the door. Phone in pocket. Out and back before the next call.\n\n"
        "If your calendar is loud, schedule the quiet on purpose. "
        "Put the walk where a meeting would go and treat it like one. "
        "You do not need a new program. You need twenty honest minutes "
        "that do not ask you to perform. Neighbors, bridges, and breath "
        "are enough when the day has been noisy.\n\n"
            "Try it once this week and notice whether your shoulders drop "
            "before you reopen the laptop. That is the whole tip. "
            "Keep the loop boring so it survives busy weeks.\n\n"
            "#walking #recovery #habits #fitness #calm"
        )
    assert 900 <= len(body) <= 1500, len(body)
    return body


def test_tier0_linkedin_char_band_and_hashtag_cap() -> None:
    good = _linkedin_good()
    result = run_tier0(
        good,
        _brief("linkedin_post", wmin=1, wmax=500),
        SAMPLE,
    )
    assert result.passed is True

    stuffed = good + " #extra1 #extra2"
    bad = run_tier0(
        stuffed,
        _brief("linkedin_post", wmin=1, wmax=500),
        SAMPLE,
    )
    assert bad.passed is False
    assert any(v.rule_id == "HASHTAG_CAP" for v in bad.violations)

    short = "Too short for LinkedIn.\n\n#one"
    short_r = run_tier0(
        short,
        _brief("linkedin_post", wmin=1, wmax=500),
        SAMPLE,
    )
    assert short_r.passed is False
    assert any(v.rule_id == "CHAR_BAND" for v in short_r.violations)


def test_tier0_carousel_slide_count_and_slide1_cap() -> None:
    slides = [
        "## Slide 1\nBig hook line here is way too long for slide one",
        "## Slide 2\nOne idea",
        "## Slide 3\nAnother",
        "## Slide 4\nAnother",
        "## Slide 5\nAnother",
        "## Slide 6\nTakeaway and soft CTA",
    ]
    draft = "\n\n".join(slides)
    result = run_tier0(
        draft,
        _brief("linkedin_carousel", wmin=1, wmax=500),
        SAMPLE,
    )
    assert result.passed is False
    assert any(v.rule_id == "SLIDE1_WORD_CAP" for v in result.violations)

    good_slides = [
        "## Slide 1\nQuiet walks win",
        "## Slide 2\nDrop the watch",
        "## Slide 3\nCount bridges",
        "## Slide 4\nBreathe easier",
        "## Slide 5\nKeep it local",
        "## Slide 6\nTry it tomorrow",
    ]
    good = run_tier0(
        "\n\n".join(good_slides),
        _brief("linkedin_carousel", wmin=1, wmax=500),
        SAMPLE,
    )
    assert good.passed is True

    too_few = run_tier0(
        "\n\n".join(good_slides[:4]),
        _brief("linkedin_carousel", wmin=1, wmax=500),
        SAMPLE,
    )
    assert too_few.passed is False
    assert any(v.rule_id == "SLIDE_COUNT" for v in too_few.violations)


def test_tier0_newsletter_word_band_and_one_link() -> None:
    body = (
        "This week I kept recovery simple: a short walk after the loudest "
        "client block. No metrics, no soundtrack, just enough air to reset "
        "between meetings that stacked too tightly. I treated the walk like "
        "a recurring appointment instead of an optional reward at the end of "
        "a perfect day. The weather did not matter. The playlist stayed off. "
        "I counted bridges instead of minutes until my shoulders dropped. "
            "If you try one thing, put the walk on the calendar like a meeting "
            "you would not cancel on a colleague. It will not look impressive "
            "on a dashboard, and that is exactly why it works for tired people. "
            "Borrow the habit for five weekdays and notice your evenings. "
            "More here: https://example.com/walks\n\n"
            "— Jordan"
        )
    words = len(body.split())
    assert 120 <= words <= 200, words
    ok = run_tier0(
        body,
        _brief("newsletter_item", wmin=120, wmax=200),
        SAMPLE,
    )
    assert ok.passed is True

    two_links = body + " and also https://example.com/other"
    bad = run_tier0(
        two_links,
        _brief("newsletter_item", wmin=1, wmax=500),
        SAMPLE,
    )
    assert bad.passed is False
    assert any(v.rule_id == "MAX_CITED_LINKS" for v in bad.violations)


def test_tier0_talking_head_allows_sourced_stats() -> None:
    draft = (
        "If you feel stuck after meetings, this is for you. "
        "I film one tip at my desk: stand, walk for ten minutes, then sit. "
        "Leave the laptop open so you are not starting a new project. "
        "One study notes recovery walks help mood [S1]. "
        "Try the ten-minute loop between blocks today and notice your breath. "
        "That is the whole tip—small, repeatable, done before the next call. "
        "Keep it boring so you will actually do it again tomorrow without extra drama."
    )
    src = [
        SourceItem(
            id="S1",
            url="https://example.com",
            title="T",
            verified_facts=["recovery walks help mood"],
            raw_excerpt="recovery walks help mood",
            content_sha256="x",
        )
    ]
    # talking_head: stats allowed when sourced; brief word band used for WORD_BAND
    result = run_tier0(
        draft,
        _brief("talking_head", wmin=40, wmax=140, sources=src),
        SAMPLE,
    )
    assert result.passed is True
    assert "SPOKEN_STATS_WALKING_REEL" not in {v.rule_id for v in result.violations}

    unsourced = draft.replace("[S1]", "")
    bad = run_tier0(
        unsourced,
        _brief("talking_head", wmin=40, wmax=140, sources=src),
        SAMPLE,
    )
    assert bad.passed is False
    assert any(
        v.rule_id in {"MISSING_SOURCE", "STATS_MUST_BE_SOURCED"} for v in bad.violations
    )


def test_formats_enabled_defaults_and_missing_file_fails(tmp_path: Path) -> None:
    assert load_formats_enabled(SAMPLE) == list(CORE_FORMATS)

    profile = tmp_path / "profile"
    shutil.copytree(SAMPLE, profile)
    (profile / "rules" / "formats" / "newsletter_item.md").unlink()
    with pytest.raises(ValueError, match="newsletter_item"):
        assert_enabled_format_files(profile, list(CORE_FORMATS))


def test_load_config_rejects_missing_format_file(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    (root / "examples").mkdir(parents=True)
    shutil.copytree(SAMPLE, root / "examples" / "sample-creator")
    shutil.copy(REPO_ROOT / "config.yaml", root / "config.yaml")
    (
        root / "examples" / "sample-creator" / "rules" / "formats" / "linkedin_post.md"
    ).unlink()
    with pytest.raises(ValueError, match="linkedin_post"):
        load_config(
            profile="sample",
            repo_root=root,
            config_path=root / "config.yaml",
            environ={},
            is_catalog_priced=lambda _m: True,
        )


def test_tech_educator_profile_loads_and_tier0() -> None:
    assert TECH.is_dir()
    cfg = load_config(
        profile="sample-tech-educator",
        repo_root=REPO_ROOT,
        is_catalog_priced=lambda _m: True,
    )
    assert cfg.profile == "sample-tech-educator"
    enabled = load_formats_enabled(cfg.profile_dir)
    assert "linkedin_post" in enabled
    assert "talking_head" in enabled
    assert "walking_reel" not in enabled

    post = (
        "Most debugging advice starts with a new tool.\n\n"
        "I start with a smaller question: what changed since it last worked? "
        "Write the last three commits on a sticky note before opening the IDE. "
        "That tiny inventory beats another tab of docs when you are tired. "
        "Keep the note visible while you reproduce the failure once. "
        "Do not open search until the sticky has three honest lines. "
        "Last green commit. First red commit. The change that sits between them. "
        "This is not a framework. It is a way to slow down without losing the thread. "
        "Ship the note, then the fix, then decide whether the internet is still needed.\n\n"
        "#debugging #engineering #habits #learning #teaching"
    )
    while len(post) < 900:
        post += " Slow down before you search.\n"
    assert len(post) <= 1500
    result = run_tier0(
        post,
        _brief("linkedin_post", wmin=1, wmax=500),
        cfg.profile_dir,
    )
    assert result.passed is True


def test_content_brief_accepts_linkedin_carousel() -> None:
    brief = ContentBrief(
        topic="t",
        format_type="linkedin_carousel",
        angle="a",
        target_word_min=1,
        target_word_max=50,
        sources=[],
    )
    assert brief.format_type == "linkedin_carousel"
