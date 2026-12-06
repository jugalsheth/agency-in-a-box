from __future__ import annotations

import json
import os
import re
from datetime import date
from pathlib import Path

from src.schemas import (
    MemoryLookupResult,
    MomentItem,
    MomentRefusal,
    TopicDuplicateMatch,
    TopicEntry,
    VoiceExemplar,
)

_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "and",
        "or",
        "to",
        "of",
        "in",
        "on",
        "for",
        "with",
        "without",
        "at",
        "is",
        "are",
        "be",
        "by",
        "from",
        "it",
        "this",
        "that",
        "as",
        "your",
        "you",
        "my",
        "me",
        "we",
        "our",
        "their",
        "them",
        "i",
        "into",
        "over",
        "under",
        "near",
        "after",
        "before",
        "about",
        "up",
        "out",
        "so",
        "if",
        "than",
        "then",
        "just",
        "only",
        "also",
        "can",
        "do",
        "does",
        "did",
        "not",
        "no",
        "yes",
    }
)
_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _tokenize(text: str) -> set[str]:
    tokens = _TOKEN_RE.findall(text.casefold())
    return {t for t in tokens if t not in _STOPWORDS and len(t) >= 2}


def _score_overlap(left: set[str], right: set[str]) -> tuple[float, list[str]]:
    if not left or not right:
        return 0.0, []
    shared = sorted(left & right)
    if not shared:
        return 0.0, []
    union = left | right
    jaccard = len(shared) / len(union)
    overlap = len(shared) / min(len(left), len(right))
    return max(jaccard, overlap), shared


def _is_match(score: float, shared: list[str]) -> bool:
    return score >= 0.4 or len(shared) >= 2


def _atomic_write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


class MemoryStore:
    def __init__(self, profile_dir: Path) -> None:
        self.profile_dir = profile_dir
        self._moments_path = profile_dir / "state" / "moments.json"
        self._topics_path = profile_dir / "state" / "topics.json"
        self._exemplars_root = profile_dir / "rules" / "exemplars"

    def check_duplicate_topic(
        self,
        brief_text: str,
        as_of: date,
        window_days: int = 14,
    ) -> TopicDuplicateMatch | None:
        brief_tokens = _tokenize(brief_text)
        best: TopicDuplicateMatch | None = None
        for entry in self._load_topics():
            covered = date.fromisoformat(entry.covered_at)
            days_ago = (as_of - covered).days
            if days_ago < 0 or days_ago > window_days:
                continue
            entry_tokens = set(entry.keywords) | _tokenize(entry.topic)
            entry_tokens = {t.casefold() for t in entry_tokens if t.casefold() not in _STOPWORDS and len(t) >= 2}
            score, shared = _score_overlap(brief_tokens, entry_tokens)
            if not _is_match(score, shared):
                continue
            candidate = TopicDuplicateMatch(
                topic_id=entry.id,
                topic=entry.topic,
                covered_at=entry.covered_at,
                score=score,
                shared_tokens=shared,
                days_ago=days_ago,
            )
            if best is None or self._better_match(candidate, best):
                best = candidate
        return best

    def retrieve_moments(
        self,
        brief_text: str,
        as_of: date,
        max_results: int = 2,
    ) -> tuple[list[MomentItem], list[MomentRefusal]]:
        brief_tokens = _tokenize(brief_text)
        refusals: list[MomentRefusal] = []
        ranked: list[tuple[float, MomentItem]] = []

        for moment in self._load_moments():
            moment_tokens = _tokenize(moment.summary)
            for tag in moment.tags:
                moment_tokens |= _tokenize(tag)
            moment_tokens |= _tokenize(moment.title)
            score, shared = _score_overlap(brief_tokens, moment_tokens)
            if not shared:
                continue
            if moment.last_used_at:
                age_days = (as_of - date.fromisoformat(moment.last_used_at)).days
                if age_days < moment.cooldown_days:
                    remaining = moment.cooldown_days - age_days
                    refusals.append(
                        MomentRefusal(
                            moment_id=moment.id,
                            title=moment.title,
                            last_used_at=moment.last_used_at,
                            remaining_cooldown_days=remaining,
                            reason=(
                                f"Moment {moment.id} on cooldown: last used "
                                f"{moment.last_used_at}, {remaining} days remaining"
                            ),
                        )
                    )
                    continue
            ranked.append((score, moment))

        ranked.sort(key=lambda item: (-item[0], item[1].id))
        selected = [moment for _, moment in ranked[:max_results]]
        return selected, refusals

    def load_exemplars(
        self,
        format_type: str,
        max_results: int = 2,
    ) -> list[VoiceExemplar]:
        folder = self._exemplars_root / format_type
        if not folder.is_dir():
            return []
        paths = sorted(folder.glob("*.md"), key=lambda p: p.name)
        out: list[VoiceExemplar] = []
        for path in paths[:max_results]:
            out.append(
                VoiceExemplar(
                    format_type=format_type,
                    filename=path.name,
                    text=path.read_text(encoding="utf-8"),
                )
            )
        return out

    def list_moments(self) -> list[MomentItem]:
        return self._load_moments()

    def list_topics(self) -> list[TopicEntry]:
        return self._load_topics()

    def lookup(
        self,
        brief_text: str,
        format_type: str,
        as_of: date,
    ) -> MemoryLookupResult:
        moments, refusals = self.retrieve_moments(brief_text, as_of=as_of)
        return MemoryLookupResult(
            duplicate_topic=self.check_duplicate_topic(brief_text, as_of=as_of),
            moments=moments,
            moment_refusals=refusals,
            exemplars=self.load_exemplars(format_type),
        )

    def record_approval(
        self,
        topic: str,
        keywords: list[str],
        used_moment_ids: list[str],
        run_id: str,
        approved_date: date,
    ) -> None:
        moments = self._load_moments()
        used = set(used_moment_ids)
        approved = approved_date.isoformat()
        for moment in moments:
            if moment.id not in used:
                continue
            moment.use_count += 1
            moment.last_used_at = approved

        topics = self._load_topics()
        next_id = f"T{len(topics) + 1}"
        topics.append(
            TopicEntry(
                id=next_id,
                topic=topic,
                keywords=list(keywords),
                covered_at=approved,
                run_id=run_id,
            )
        )
        _atomic_write_json(
            self._moments_path,
            [m.model_dump() for m in moments],
        )
        _atomic_write_json(
            self._topics_path,
            [t.model_dump() for t in topics],
        )

    def remove_topics_for_run(self, run_id: str) -> int:
        """Drop covered-topic rows tied to ``run_id``. Returns count removed."""
        if not self._topics_path.is_file():
            return 0
        topics = self._load_topics()
        kept = [t for t in topics if t.run_id != run_id]
        removed = len(topics) - len(kept)
        if removed == 0:
            return 0
        _atomic_write_json(
            self._topics_path,
            [t.model_dump() for t in kept],
        )
        return removed

    def _load_moments(self) -> list[MomentItem]:
        raw = json.loads(self._moments_path.read_text(encoding="utf-8"))
        return [MomentItem.model_validate(item) for item in raw]

    def _load_topics(self) -> list[TopicEntry]:
        raw = json.loads(self._topics_path.read_text(encoding="utf-8"))
        return [TopicEntry.model_validate(item) for item in raw]

    @staticmethod
    def _better_match(candidate: TopicDuplicateMatch, current: TopicDuplicateMatch) -> bool:
        if candidate.score != current.score:
            return candidate.score > current.score
        if candidate.covered_at != current.covered_at:
            return candidate.covered_at > current.covered_at
        return candidate.topic_id < current.topic_id
