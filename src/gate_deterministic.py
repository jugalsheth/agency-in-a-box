from __future__ import annotations

import re
import time
from pathlib import Path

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

    if brief.format_type == "walking_reel":
        stats = _find_spoken_stats(draft)
        if stats:
            violations.append(
                Tier0Violation(
                    rule_id="SPOKEN_STATS_WALKING_REEL",
                    message="spoken numeric statistics are not allowed on walking_reel",
                    excerpt=", ".join(stats[:3]),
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
