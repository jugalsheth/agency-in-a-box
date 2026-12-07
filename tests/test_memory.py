from __future__ import annotations

import json
import shutil
from datetime import date
from pathlib import Path

import pytest

from src.memory import MemoryStore
from src.schemas import TopicDuplicateMatch

REPO = Path(__file__).resolve().parents[1]
SAMPLE = REPO / "examples" / "sample-creator"
AS_OF = date(2026, 4, 5)


@pytest.fixture
def profile(tmp_path: Path) -> Path:
    dest = tmp_path / "sample-creator"
    shutil.copytree(SAMPLE, dest)
    return dest


def test_cooldown_refusal_reports_exact_remaining_days(profile: Path) -> None:
    store = MemoryStore(profile)
    moments, refusals = store.retrieve_moments(
        "Lady Bird dawn bridges walk", as_of=AS_OF, max_results=2
    )
    assert all(m.id != "M1" for m in moments)
    assert any(r.moment_id == "M1" for r in refusals)
    r = next(r for r in refusals if r.moment_id == "M1")
    assert r.last_used_at == "2026-04-01"
    assert r.remaining_cooldown_days == 3
    assert "2026-04-01" in r.reason
    assert "3" in r.reason


def test_duplicate_topic_hit_within_14_days(profile: Path) -> None:
    store = MemoryStore(profile)
    match = store.check_duplicate_topic(
        "Zone 2 training without a watch for heart rate",
        as_of=AS_OF,
        window_days=14,
    )
    assert isinstance(match, TopicDuplicateMatch)
    assert match.topic_id == "T1"
    assert match.days_ago == 5
    assert match.score >= 0.4 or len(match.shared_tokens) >= 2


def test_duplicate_topic_pass_when_only_match_older_than_14_days(profile: Path) -> None:
    store = MemoryStore(profile)
    # Brief overlaps T2 keywords only (pacing), not T1's "watch"/"heart"
    match = store.check_duplicate_topic(
        "Zone 2 pacing cues for easy aerobic work",
        as_of=AS_OF,
        window_days=14,
    )
    assert match is None


def test_exemplars_are_format_isolated_and_sorted(profile: Path) -> None:
    store = MemoryStore(profile)
    walking = store.load_exemplars("walking_reel", max_results=2)
    linkedin = store.load_exemplars("linkedin_post", max_results=2)
    assert [e.filename for e in walking] == sorted(e.filename for e in walking)
    assert all(e.format_type == "walking_reel" for e in walking)
    assert all(e.format_type == "linkedin_post" for e in linkedin)
    assert walking and linkedin
    assert {e.filename for e in walking}.isdisjoint({e.filename for e in linkedin})
    talking = store.load_exemplars("talking_head", max_results=2)
    assert talking
    assert all(e.format_type == "talking_head" for e in talking)
    assert {e.filename for e in talking}.isdisjoint({e.filename for e in walking})
    assert store.load_exemplars("missing_format_xyz") == []


def test_record_approval_updates_tmp_copy_not_repo_fixtures(profile: Path) -> None:
    store = MemoryStore(profile)
    before_moments = json.loads((SAMPLE / "state" / "moments.json").read_text())
    before_topics = json.loads((SAMPLE / "state" / "topics.json").read_text())

    store.record_approval(
        topic="Cold plunge after Zone 2",
        keywords=["cold", "plunge", "zone"],
        used_moment_ids=["M2"],
        run_id="run_test_1",
        approved_date=AS_OF,
    )

    moments = json.loads((profile / "state" / "moments.json").read_text())
    topics = json.loads((profile / "state" / "topics.json").read_text())
    m2 = next(m for m in moments if m["id"] == "M2")
    assert m2["use_count"] == 1
    assert m2["last_used_at"] == "2026-04-05"
    assert topics[-1]["topic"] == "Cold plunge after Zone 2"
    assert topics[-1]["covered_at"] == "2026-04-05"
    assert topics[-1]["run_id"] == "run_test_1"
    assert topics[-1]["keywords"] == ["cold", "plunge", "zone"]

    assert json.loads((SAMPLE / "state" / "moments.json").read_text()) == before_moments
    assert json.loads((SAMPLE / "state" / "topics.json").read_text()) == before_topics


def test_lookup_combines_duplicate_moments_exemplars(profile: Path) -> None:
    store = MemoryStore(profile)
    result = store.lookup(
        brief_text="Zone 2 without a watch near Lady Bird dawn bridges",
        format_type="walking_reel",
        as_of=AS_OF,
    )
    assert result.duplicate_topic is not None
    assert result.duplicate_topic.topic_id == "T1"
    assert any(r.moment_id == "M1" for r in result.moment_refusals)
    assert result.exemplars
    assert all(e.format_type == "walking_reel" for e in result.exemplars)
