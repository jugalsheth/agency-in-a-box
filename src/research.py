from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

from src.persist import atomic_write_text
from src.schemas import ContentBrief, SourceRecord
from src.tools import fetch_url

CACHE_TTL = timedelta(days=7)
_URL_RE = re.compile(r"https?://[^\s<>\"')\]]+", re.IGNORECASE)
_EXCERPT_MAX = 4000


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def extract_urls_from_text(text: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for match in _URL_RE.finditer(text):
        url = match.group(0).rstrip(".,;:")
        if url not in seen:
            seen.add(url)
            found.append(url)
    return found


def load_profile_source_urls(profile_dir: Path) -> list[str]:
    path = profile_dir / "rules" / "sources.md"
    if not path.is_file():
        return []
    urls: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("http://") or stripped.startswith("https://"):
            urls.append(stripped.split()[0])
    return urls


class FetchOutcome:
    def __init__(
        self,
        *,
        record: SourceRecord | None,
        cache_hit: bool,
        error: str | None = None,
    ) -> None:
        self.record = record
        self.cache_hit = cache_hit
        self.error = error


def _read_index(profile_cache_dir: Path) -> dict[str, dict]:
    path = profile_cache_dir / "index.json"
    if not path.is_file():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    return raw if isinstance(raw, dict) else {}


def _write_index(profile_cache_dir: Path, index: dict[str, dict]) -> None:
    profile_cache_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_text(profile_cache_dir / "index.json", json.dumps(index, indent=2))


def _copy_cached_blob(sha: str, src_dir: Path, dest_dir: Path) -> None:
    src = src_dir / f"{sha}.txt"
    if not src.is_file():
        return
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{sha}.txt"
    if not dest.exists():
        dest.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")


def _store_blob(text: str, sha: str, *dirs: Path) -> None:
    for d in dirs:
        d.mkdir(parents=True, exist_ok=True)
        path = d / f"{sha}.txt"
        if not path.exists():
            path.write_text(text, encoding="utf-8")


def _parse_fetched_at(value: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


def fetch_and_cache(
    url: str,
    *,
    profile_cache_dir: Path,
    run_cache_dir: Path,
    client: httpx.Client | None = None,
    now: datetime | None = None,
    timeout: float = 10.0,
) -> FetchOutcome:
    effective_now = now or _utc_now()
    index = _read_index(profile_cache_dir)
    entry = index.get(url)
    if entry:
        fetched_at = _parse_fetched_at(str(entry.get("fetched_at", "")))
        sha = str(entry.get("content_sha256", ""))
        blob = profile_cache_dir / f"{sha}.txt"
        if (
            fetched_at is not None
            and sha
            and blob.is_file()
            and effective_now - fetched_at <= CACHE_TTL
        ):
            excerpt = blob.read_text(encoding="utf-8")[:_EXCERPT_MAX]
            _copy_cached_blob(sha, profile_cache_dir, run_cache_dir)
            record = SourceRecord(
                url=url,
                title=str(entry.get("title") or url),
                fetched_at=fetched_at,
                content_sha256=sha,
                excerpt=excerpt,
                injection_flagged=bool(entry.get("injection_flagged", False)),
                origin="fetched",
            )
            return FetchOutcome(record=record, cache_hit=True)

    result = fetch_url(url, timeout=timeout, client=client)
    if not result.ok or not result.data:
        err = result.error or "fetch failed"
        return FetchOutcome(record=None, cache_hit=False, error=err)

    payload = json.loads(result.data)
    text = str(payload.get("text") or "")
    title = str(payload.get("title") or "") or url
    flagged = bool(payload.get("injection_flagged", False))
    sha = _sha256_text(text)
    _store_blob(text, sha, profile_cache_dir, run_cache_dir)

    record = SourceRecord(
        url=url,
        title=title,
        fetched_at=effective_now,
        content_sha256=sha,
        excerpt=text[:_EXCERPT_MAX],
        injection_flagged=flagged,
        origin="fetched",
    )
    index[url] = {
        "title": title,
        "fetched_at": effective_now.isoformat(),
        "content_sha256": sha,
        "injection_flagged": flagged,
    }
    _write_index(profile_cache_dir, index)
    return FetchOutcome(record=record, cache_hit=False)


def record_user_supplied_text(
    text: str,
    *,
    run_cache_dir: Path,
    label: str = "text",
    now: datetime | None = None,
) -> SourceRecord:
    effective_now = now or _utc_now()
    cleaned = text.strip()
    sha = _sha256_text(cleaned)
    _store_blob(cleaned, sha, run_cache_dir)
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", label).strip("-") or "text"
    return SourceRecord(
        url=f"user://{slug}-{sha[:12]}",
        title=f"User supplied ({slug})",
        fetched_at=effective_now,
        content_sha256=sha,
        excerpt=cleaned[:_EXCERPT_MAX],
        injection_flagged=False,
        origin="user_supplied",
    )


def write_sources_json(path: Path, records: list[SourceRecord]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = [r.model_dump(mode="json") for r in records]
    atomic_write_text(path, json.dumps(payload, indent=2))


class ResearchResult:
    def __init__(
        self,
        *,
        records: list[SourceRecord],
        cache_hits: int,
        fetch_errors: list[str],
    ) -> None:
        self.records = records
        self.cache_hits = cache_hits
        self.fetch_errors = fetch_errors


def run_research(
    *,
    prompt: str,
    urls: list[str] | None = None,
    text_blobs: list[str] | None = None,
    profile_dir: Path,
    run_dir: Path,
    profile_cache_dir: Path | None = None,
    client: httpx.Client | None = None,
    now: datetime | None = None,
) -> ResearchResult:
    run_research_dir = run_dir / "research"
    run_cache_dir = run_research_dir / "cache"
    durable = profile_cache_dir or (profile_dir / "state" / "research_cache")

    ordered: list[str] = []
    seen: set[str] = set()
    for candidate in [
        *(urls or []),
        *extract_urls_from_text(prompt),
        *load_profile_source_urls(profile_dir),
    ]:
        if candidate not in seen:
            seen.add(candidate)
            ordered.append(candidate)

    records: list[SourceRecord] = []
    cache_hits = 0
    errors: list[str] = []

    for i, blob in enumerate(text_blobs or [], start=1):
        if blob.strip():
            records.append(
                record_user_supplied_text(
                    blob,
                    run_cache_dir=run_cache_dir,
                    label=f"paste-{i}",
                    now=now,
                )
            )

    for url in ordered:
        outcome = fetch_and_cache(
            url,
            profile_cache_dir=durable,
            run_cache_dir=run_cache_dir,
            client=client,
            now=now,
        )
        if outcome.cache_hit:
            cache_hits += 1
        if outcome.record is not None:
            records.append(outcome.record)
        elif outcome.error:
            errors.append(f"{url}: {outcome.error}")

    write_sources_json(run_research_dir / "sources.json", records)
    return ResearchResult(records=records, cache_hits=cache_hits, fetch_errors=errors)


def _record_key(url: str, content_sha256: str) -> tuple[str, str]:
    return (url, content_sha256)


def validate_brief_sources(
    brief: ContentBrief,
    records: list[SourceRecord],
) -> list[str]:
    allowed = {_record_key(r.url, r.content_sha256) for r in records}
    errors: list[str] = []
    for src in brief.sources:
        key = _record_key(src.url, src.content_sha256)
        if key not in allowed:
            errors.append(
                f"source {src.id} url={src.url} sha={src.content_sha256 or '(empty)'} "
                "was not fetched this run"
            )
        if not src.content_sha256:
            errors.append(f"source {src.id} missing content_sha256")
    if brief.sources and flagged_source_sole_support(brief, records):
        errors.append("flagged injection source cannot be the sole support for claims")
    return errors


def flagged_source_sole_support(
    brief: ContentBrief,
    records: list[SourceRecord] | None = None,
) -> bool:
    """True when every brief source is injection-flagged (or the only one is)."""
    if not brief.sources:
        return False
    flagged_urls = set()
    if records:
        flagged_urls = {r.url for r in records if r.injection_flagged}
    all_flagged = all(
        src.injection_flagged or src.url in flagged_urls for src in brief.sources
    )
    return all_flagged
