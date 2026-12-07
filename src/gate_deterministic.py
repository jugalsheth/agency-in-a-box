from __future__ import annotations

import re
import time
from pathlib import Path

from src.formats import (
    count_hashtags,
    count_urls,
    load_format_markdown,
    parse_format_rules,
    split_carousel_slides,
)
from src.schemas import ContentBrief, Tier0Result, Tier0Violation

_BANNED_SECTION = re.compile(
    r"^##\s+Banned phrases\s*$",
    re.IGNORECASE | re.MULTILINE,
)
_BANNED_BULLET = re.compile(r"""^-\s*["'](.+?)["']\s*$""")
_SPOKEN_STAT = re.compile(
    r"""(?:\$\d+(?:\.\d+)?)|(?:\d+%)|(?:\b\d{2,}\b)"""
)
_CITATION = re.compile(r"\[(S\d+)\]", re.IGNORECASE)


def _parse_banned_phrases(brand_md: str) -> list[str]:
    match = _BANNED_SECTION.search(brand_md)
    if not match:
        return []

    rest = brand_md[match.end() :]
    next_heading = re.search(r"^##\s+", rest, re.MULTILINE)
    section = rest[: next_heading.start()] if next_heading else rest

    phrases: list[str] = []
    for line in section.splitlines():
        bullet = _BANNED_BULLET.match(line.strip())
        if bullet:
            phrases.append(bullet.group(1).strip())
    return phrases


def _word_count(text: str) -> int:
    return len(text.split())


def _find_spoken_stats(text: str) -> list[str]:
    return _SPOKEN_STAT.findall(text)


def _has_citation(text: str, source_ids: list[str]) -> bool:
    found = {m.group(1).upper() for m in _CITATION.finditer(text)}
    wanted = {sid.upper() for sid in source_ids}
    return bool(found & wanted) if wanted else bool(found)


def run_tier0(draft: str, brief: ContentBrief, profile_dir: Path) -> Tier0Result:
    started = time.perf_counter()
    violations: list[Tier0Violation] = []
    count = _word_count(draft)
    format_md = load_format_markdown(profile_dir, brief.format_type)
    rules = parse_format_rules(format_md) if format_md else None

    use_brief_word_band = True
    if rules and rules.band_unit == "chars" and rules.band_min is not None:
        use_brief_word_band = False
        char_count = len(draft)
        if char_count < rules.band_min or char_count > (rules.band_max or char_count):
            violations.append(
                Tier0Violation(
                    rule_id="CHAR_BAND",
                    message=(
                        f"character count {char_count} outside "
                        f"[{rules.band_min}, {rules.band_max}]"
                    ),
                    excerpt="",
                )
            )
    elif rules and rules.band_unit == "words" and rules.band_min is not None:
        # Prefer format-file word band when present (newsletter, etc.)
        use_brief_word_band = False
        lo, hi = rules.band_min, rules.band_max or rules.band_min
        if count < lo or count > hi:
            violations.append(
                Tier0Violation(
                    rule_id="WORD_BAND",
                    message=f"word count {count} outside [{lo}, {hi}]",
                    excerpt="",
                )
            )

    if use_brief_word_band:
        if count < brief.target_word_min or count > brief.target_word_max:
            violations.append(
                Tier0Violation(
                    rule_id="WORD_BAND",
                    message=(
                        f"word count {count} outside "
                        f"[{brief.target_word_min}, {brief.target_word_max}]"
                    ),
                    excerpt="",
                )
            )

    brand_path = profile_dir / "rules" / "brand.md"
    brand_md = brand_path.read_text(encoding="utf-8")
    draft_lower = draft.lower()
    for phrase in _parse_banned_phrases(brand_md):
        if phrase.lower() in draft_lower:
            violations.append(
                Tier0Violation(
                    rule_id="BANNED_PHRASE",
                    message=f"banned phrase: {phrase}",
                    excerpt=phrase,
                )
            )

    ban_spoken = brief.format_type == "walking_reel" or (
        rules.ban_spoken_stats if rules else False
    )
    if ban_spoken:
        stats = _find_spoken_stats(draft)
        if stats:
            violations.append(
                Tier0Violation(
                    rule_id="SPOKEN_STATS_WALKING_REEL",
                    message="spoken numeric statistics are not allowed on walking_reel",
                    excerpt=", ".join(stats[:3]),
                )
            )

    stats_need_source = (
        rules.stats_must_be_sourced if rules else False
    ) or brief.format_type == "talking_head"
    if stats_need_source and not ban_spoken:
        stats = _find_spoken_stats(draft)
        if stats and brief.sources:
            source_ids = [s.id for s in brief.sources]
            if not _has_citation(draft, source_ids):
                violations.append(
                    Tier0Violation(
                        rule_id="STATS_MUST_BE_SOURCED",
                        message="numeric stats require a source citation like [S1]",
                        excerpt=", ".join(stats[:3]),
                    )
                )

    if rules and rules.hashtag_max is not None:
        tags = count_hashtags(draft)
        if tags > rules.hashtag_max:
            violations.append(
                Tier0Violation(
                    rule_id="HASHTAG_CAP",
                    message=(
                        f"hashtag count {tags} exceeds max {rules.hashtag_max}"
                    ),
                    excerpt="",
                )
            )

    if rules and rules.slide_min is not None and rules.slide_max is not None:
        slides = split_carousel_slides(draft)
        n = len(slides)
        if n < rules.slide_min or n > rules.slide_max:
            violations.append(
                Tier0Violation(
                    rule_id="SLIDE_COUNT",
                    message=(
                        f"slide count {n} outside "
                        f"[{rules.slide_min}, {rules.slide_max}]"
                    ),
                    excerpt="",
                )
            )
        if slides and rules.slide1_max_words is not None:
            s1_words = _word_count(slides[0])
            if s1_words > rules.slide1_max_words:
                violations.append(
                    Tier0Violation(
                        rule_id="SLIDE1_WORD_CAP",
                        message=(
                            f"slide 1 word count {s1_words} exceeds "
                            f"max {rules.slide1_max_words}"
                        ),
                        excerpt=slides[0][:80],
                    )
                )

    if rules and rules.max_cited_links is not None:
        urls = count_urls(draft)
        if urls > rules.max_cited_links:
            violations.append(
                Tier0Violation(
                    rule_id="MAX_CITED_LINKS",
                    message=(
                        f"cited link count {urls} exceeds "
                        f"max {rules.max_cited_links}"
                    ),
                    excerpt="",
                )
            )

    if brief.sources:
        source_ids = [s.id for s in brief.sources]
        if not _has_citation(draft, source_ids):
            violations.append(
                Tier0Violation(
                    rule_id="MISSING_SOURCE",
                    message="expected at least one source citation like [S1]",
                    excerpt="",
                )
            )

    elapsed_ms = int((time.perf_counter() - started) * 1000)
    return Tier0Result(
        passed=not violations,
        word_count=count,
        violations=violations,
        latency_ms=elapsed_ms,
    )
