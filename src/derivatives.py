from __future__ import annotations

import re
from typing import Protocol

from src.schemas import ClaimFidelityResult, ContentBrief, DerivativePack

_PERCENT = re.compile(r"\d+(?:\.\d+)?%")
_MONEY = re.compile(r"\$\d[\d,]*(?:\.\d+)?")
_INT = re.compile(r"\b\d{2,}\b")

_ONES = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
}
_TEENS = {
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
}
_TENS = {
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
}
_SCALES = {"hundred": 100, "thousand": 1000}
_NUMBER_WORDS = sorted(
    {*_ONES, *_TEENS, *_TENS, *_SCALES},
    key=len,
    reverse=True,
)
_NUMBER_WORD_RE = re.compile(
    r"\b(?:"
    + "|".join(_NUMBER_WORDS)
    + r")(?:[-\s]+(?:"
    + "|".join(_NUMBER_WORDS)
    + r"))*\b",
    re.IGNORECASE,
)


class _Parsed(Protocol):
    parsed: object


class SupportsComplete(Protocol):
    def complete(
        self,
        role: str,
        messages: list[dict[str, str]],
        *,
        response_format: type | None = None,
        tools: list | None = None,
        step: str = "complete",
    ) -> _Parsed: ...


def generate_derivatives(
    draft: str,
    brief: ContentBrief,
    client: SupportsComplete,
) -> DerivativePack:
    response = client.complete(
        "derivatives",
        _messages(draft, brief),
        response_format=DerivativePack,
        tools=None,
        step="derivatives",
    )
    if not isinstance(response.parsed, DerivativePack):
        raise TypeError("derivatives role did not return DerivativePack")
    return response.parsed


def check_claim_fidelity(approved_text: str, pack: DerivativePack) -> ClaimFidelityResult:
    derivative = f"{pack.linkedin_stub}\n{pack.hook_1}\n{pack.hook_2}\n{pack.hook_3}"
    novel = _missing(_claim_tokens(derivative), approved_text)
    missing = _missing(_claim_tokens(approved_text), pack.linkedin_stub)
    return ClaimFidelityResult(
        passed=not novel and not missing,
        novel_claims=novel,
        missing_claims=missing,
    )


def _messages(draft: str, brief: ContentBrief) -> list[dict[str, str]]:
    system = (
        "Write a LinkedIn stub and exactly three hooks from the approved draft. "
        "Preserve every factual claim. Do not add numbers, prices, or percentages "
        "that are not already in the draft. Return DerivativePack JSON."
    )
    user = (
        f"Topic: {brief.topic}\nFormat: {brief.format_type}\n"
        f"Angle: {brief.angle}\n\nApproved draft:\n{draft}"
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _claim_tokens(text: str) -> list[str]:
    normalized = _normalize_number_words(text)
    spans: list[tuple[int, int]] = []
    found: list[str] = []
    for pattern in (_PERCENT, _MONEY):
        for match in pattern.finditer(normalized):
            found.append(match.group(0))
            spans.append(match.span())
    for match in _INT.finditer(normalized):
        if any(start <= match.start() < end for start, end in spans):
            continue
        found.append(match.group(0))
    return _unique(found)


def _normalize_number_words(text: str) -> str:
    def replace(match: re.Match[str]) -> str:
        words = re.split(r"[-\s]+", match.group(0).lower())
        value = _parse_number_words(words)
        return str(value) if value is not None else match.group(0)

    return _NUMBER_WORD_RE.sub(replace, text)


def _parse_number_words(words: list[str]) -> int | None:
    if not words or any(word not in {*_ONES, *_TEENS, *_TENS, *_SCALES} for word in words):
        return None
    total = 0
    current = 0
    for word in words:
        if word in _ONES:
            current += _ONES[word]
        elif word in _TEENS:
            current += _TEENS[word]
        elif word in _TENS:
            current += _TENS[word]
        elif word == "hundred":
            current = (current or 1) * 100
        else:
            total += (current or 1) * 1000
            current = 0
    return total + current


def _missing(tokens: list[str], haystack: str) -> list[str]:
    present = set(_claim_tokens(haystack))
    return [token for token in tokens if token not in present]


def _unique(tokens: list[str]) -> list[str]:
    seen: list[str] = []
    for token in tokens:
        if token not in seen:
            seen.append(token)
    return seen
