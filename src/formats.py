from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

CORE_FORMATS: tuple[str, ...] = (
    "walking_reel",
    "talking_head",
    "linkedin_post",
    "linkedin_carousel",
    "newsletter_item",
)

_PROFILE_YAML = "profile.yaml"
_BAND_CHARS = re.compile(
    r"Target\s+length:\s*~?\s*(\d+)\s*[–-]\s*(\d+)\s*characters?",
    re.IGNORECASE,
)
_BAND_WORDS = re.compile(
    r"Target\s+length:\s*~?\s*(\d+)\s*[–-]\s*(\d+)\s*(?:spoken\s+)?words?",
    re.IGNORECASE,
)
_HASHTAG_MAX = re.compile(r"Hashtag\s+max:\s*(\d+)", re.IGNORECASE)
_SLIDES = re.compile(r"Slides:\s*(\d+)\s*[–-]\s*(\d+)", re.IGNORECASE)
_SLIDE1 = re.compile(r"Slide\s*1\s+max\s+words:\s*(\d+)", re.IGNORECASE)
_MAX_LINKS = re.compile(r"Max\s+cited\s+links:\s*(\d+)", re.IGNORECASE)
_SLIDE_HEADER = re.compile(r"^##\s+Slide\s+(\d+)\s*$", re.IGNORECASE | re.MULTILINE)
_HASHTAG = re.compile(r"(?<!\w)#([A-Za-z0-9_]+)")
_URL = re.compile(r"https?://[^\s)>\]]+", re.IGNORECASE)


@dataclass(frozen=True)
class FormatRules:
    band_unit: str | None = None  # "words" | "chars" | None
    band_min: int | None = None
    band_max: int | None = None
    hashtag_max: int | None = None
    slide_min: int | None = None
    slide_max: int | None = None
    slide1_max_words: int | None = None
    max_cited_links: int | None = None
    ban_spoken_stats: bool = False
    stats_must_be_sourced: bool = False


def parse_format_rules(format_md: str) -> FormatRules:
    ban_spoken = "no spoken statistics" in format_md.lower()
    stats_sourced = "stats must be sourced" in format_md.lower()

    band_unit: str | None = None
    band_min: int | None = None
    band_max: int | None = None
    char_m = _BAND_CHARS.search(format_md)
    word_m = _BAND_WORDS.search(format_md)
    if char_m:
        band_unit = "chars"
        band_min = int(char_m.group(1))
        band_max = int(char_m.group(2))
    elif word_m:
        band_unit = "words"
        band_min = int(word_m.group(1))
        band_max = int(word_m.group(2))

    ht = _HASHTAG_MAX.search(format_md)
    slides = _SLIDES.search(format_md)
    slide1 = _SLIDE1.search(format_md)
    links = _MAX_LINKS.search(format_md)

    return FormatRules(
        band_unit=band_unit,
        band_min=band_min,
        band_max=band_max,
        hashtag_max=int(ht.group(1)) if ht else None,
        slide_min=int(slides.group(1)) if slides else None,
        slide_max=int(slides.group(2)) if slides else None,
        slide1_max_words=int(slide1.group(1)) if slide1 else None,
        max_cited_links=int(links.group(1)) if links else None,
        ban_spoken_stats=ban_spoken,
        stats_must_be_sourced=stats_sourced,
    )


def load_format_markdown(profile_dir: Path, format_type: str) -> str:
    path = profile_dir / "rules" / "formats" / f"{format_type}.md"
    if not path.is_file():
        return ""
    return path.read_text(encoding="utf-8")


def read_profile_yaml(profile_dir: Path) -> dict:
    path = profile_dir / _PROFILE_YAML
    if not path.is_file():
        return {}
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"{path} must be a mapping")
    return raw


def load_formats_enabled(profile_dir: Path) -> list[str]:
    raw = read_profile_yaml(profile_dir)
    enabled = raw.get("formats_enabled")
    if enabled is None:
        return list(CORE_FORMATS)
    if not isinstance(enabled, list) or not all(isinstance(x, str) for x in enabled):
        raise ValueError(
            f"{profile_dir / _PROFILE_YAML} formats_enabled must be a list of strings"
        )
    if not enabled:
        raise ValueError(
            f"{profile_dir / _PROFILE_YAML} formats_enabled must not be empty"
        )
    return list(enabled)


def formats_enabled_is_explicit(profile_dir: Path) -> bool:
    return "formats_enabled" in read_profile_yaml(profile_dir)


def assert_enabled_format_files(profile_dir: Path, formats: list[str]) -> None:
    missing: list[str] = []
    for name in formats:
        path = profile_dir / "rules" / "formats" / f"{name}.md"
        if not path.is_file():
            missing.append(str(path))
    if missing:
        raise ValueError(
            "enabled format file(s) missing: " + ", ".join(missing)
        )


def split_carousel_slides(draft: str) -> list[str]:
    matches = list(_SLIDE_HEADER.finditer(draft))
    if not matches:
        return []
    slides: list[str] = []
    for i, match in enumerate(matches):
        start = match.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(draft)
        slides.append(draft[start:end].strip())
    return slides


def count_hashtags(text: str) -> int:
    return len(_HASHTAG.findall(text))


def count_urls(text: str) -> int:
    return len(_URL.findall(text))
