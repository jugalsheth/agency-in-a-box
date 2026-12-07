"""Manual outcome write-back for published packs (no publishing APIs)."""

from __future__ import annotations

import csv
import io
import re
import statistics
from datetime import date, datetime, timezone
from pathlib import Path

from src.pack import load_pack
from src.persist import atomic_write_json, atomic_write_text
from src.schemas import (
    FormatOutcomeStats,
    HookPerfRow,
    HookRecord,
    MetricSnapshot,
    OutcomeRecord,
    RunState,
)

_HOOK_PRIMARY_RE = re.compile(
    r"\*\*Primary:\*\*\s*(.+)",
    re.IGNORECASE,
)
_CSV_FIELDS = (
    "surface",
    "day_offset",
    "views",
    "likes",
    "comments",
    "shares",
    "saves",
    "follows_gained",
)
_STRATEGIST_TOKEN_CAP = 1200


class OutcomesError(ValueError):
    """User-facing outcome/CSV error with optional line number."""


def outcomes_path(run_id: str, *, runs_dir: Path) -> Path:
    return runs_dir / run_id / "outcomes.json"


def load_outcomes(run_id: str, *, runs_dir: Path) -> list[OutcomeRecord]:
    path = outcomes_path(run_id, runs_dir=runs_dir)
    if not path.is_file():
        return []
    raw = path.read_text(encoding="utf-8")
    data = __import__("json").loads(raw)
    if not isinstance(data, list):
        raise OutcomesError(f"outcomes.json must be a list: {path}")
    return [OutcomeRecord.model_validate(row) for row in data]


def save_outcomes(
    run_id: str,
    records: list[OutcomeRecord],
    *,
    runs_dir: Path,
) -> Path:
    path = outcomes_path(run_id, runs_dir=runs_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = [r.model_dump(mode="json") for r in records]
    atomic_write_json(path, payload)
    return path


def metrics_csv_template() -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=_CSV_FIELDS)
    writer.writeheader()
    writer.writerow(
        {
            "surface": "walking_reel",
            "day_offset": "7",
            "views": "1000",
            "likes": "40",
            "comments": "5",
            "shares": "2",
            "saves": "8",
            "follows_gained": "3",
        }
    )
    return buf.getvalue()


def _parse_optional_int(raw: str | None, *, field: str, line: int) -> int | None:
    if raw is None or str(raw).strip() == "":
        return None
    try:
        return int(str(raw).strip())
    except ValueError as exc:
        raise OutcomesError(f"line {line}: {field} must be an integer") from exc


def parse_metrics_csv(text: str) -> list[tuple[str, MetricSnapshot]]:
    """Parse CSV into (surface, snapshot) rows. Raises OutcomesError with line #."""
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None:
        raise OutcomesError("line 1: missing CSV header")
    missing = [f for f in ("surface", "day_offset") if f not in reader.fieldnames]
    if missing:
        raise OutcomesError(
            f"line 1: missing required column(s): {', '.join(missing)}"
        )
    rows: list[tuple[str, MetricSnapshot]] = []
    for i, row in enumerate(reader, start=2):
        surface = (row.get("surface") or "").strip()
        if not surface:
            raise OutcomesError(f"line {i}: surface is required")
        day_raw = (row.get("day_offset") or "").strip()
        try:
            day = int(day_raw)
        except ValueError as exc:
            raise OutcomesError(f"line {i}: day_offset must be 1, 7, or 14") from exc
        if day not in (1, 7, 14):
            raise OutcomesError(f"line {i}: day_offset must be 1, 7, or 14")
        snap = MetricSnapshot(
            day_offset=day,  # type: ignore[arg-type]
            views=_parse_optional_int(row.get("views"), field="views", line=i),
            likes=_parse_optional_int(row.get("likes"), field="likes", line=i),
            comments=_parse_optional_int(
                row.get("comments"), field="comments", line=i
            ),
            shares=_parse_optional_int(row.get("shares"), field="shares", line=i),
            saves=_parse_optional_int(row.get("saves"), field="saves", line=i),
            follows_gained=_parse_optional_int(
                row.get("follows_gained"), field="follows_gained", line=i
            ),
        )
        rows.append((surface, snap))
    return rows


def _primary_hook_from_pack(run_id: str, *, runs_dir: Path) -> str | None:
    hooks_md = runs_dir / run_id / "pack" / "hooks.md"
    if not hooks_md.is_file():
        return None
    text = hooks_md.read_text(encoding="utf-8")
    match = _HOOK_PRIMARY_RE.search(text)
    if match:
        return match.group(1).strip()
    for line in text.splitlines():
        stripped = line.strip().lstrip("-* ").strip()
        if stripped:
            return stripped
    return None


def _load_state(run_id: str, *, runs_dir: Path) -> RunState | None:
    path = runs_dir / run_id / "state.json"
    if not path.is_file():
        return None
    try:
        return RunState.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def add_outcome(
    run_id: str,
    *,
    runs_dir: Path,
    surface: str,
    published_at: date | None = None,
    published_url: str | None = None,
    pack_id: str | None = None,
    hook_text: str | None = None,
    metrics: list[MetricSnapshot] | None = None,
    profile_dir: Path | None = None,
) -> OutcomeRecord:
    pack = load_pack(run_id, runs_dir=runs_dir)
    resolved_pack_id = pack_id or (pack.pack_id if pack else f"pack_{run_id}")
    when = published_at or datetime.now(timezone.utc).date()
    hook = hook_text or _primary_hook_from_pack(run_id, runs_dir=runs_dir)
    record = OutcomeRecord(
        pack_id=resolved_pack_id,
        surface=surface,
        published_at=when,
        published_url=published_url,
        metrics=list(metrics or []),
        hook_text=hook,
    )
    existing = load_outcomes(run_id, runs_dir=runs_dir)
    replaced = False
    next_rows: list[OutcomeRecord] = []
    for row in existing:
        if row.surface == surface and row.published_at == when:
            next_rows.append(record)
            replaced = True
        else:
            next_rows.append(row)
    if not replaced:
        next_rows.append(record)
    save_outcomes(run_id, next_rows, runs_dir=runs_dir)

    state = _load_state(run_id, runs_dir=runs_dir)
    profile = profile_dir
    if profile is None and state is not None:
        # Caller should pass profile_dir; hooks sync is best-effort when missing.
        profile = None
    if profile is not None:
        record_hook_outcome(
            profile,
            record,
            run_id=run_id,
        )
    return record


def import_metrics_csv(
    run_id: str,
    csv_text: str,
    *,
    runs_dir: Path,
    published_at: date | None = None,
    profile_dir: Path | None = None,
) -> list[OutcomeRecord]:
    parsed = parse_metrics_csv(csv_text)
    when = published_at or datetime.now(timezone.utc).date()
    by_surface: dict[str, list[MetricSnapshot]] = {}
    for surface, snap in parsed:
        by_surface.setdefault(surface, []).append(snap)
    out: list[OutcomeRecord] = []
    for surface, snaps in by_surface.items():
        out.append(
            add_outcome(
                run_id,
                runs_dir=runs_dir,
                surface=surface,
                published_at=when,
                metrics=snaps,
                profile_dir=profile_dir,
            )
        )
    return out


def _latest_metric(record: OutcomeRecord) -> MetricSnapshot | None:
    if not record.metrics:
        return None
    order = {1: 0, 7: 1, 14: 2}
    return sorted(
        record.metrics,
        key=lambda m: order.get(m.day_offset, 99),
        reverse=True,
    )[0]


def follows_per_view(views: int | None, follows: int | None) -> float | None:
    if views is None or follows is None or views <= 0:
        return None
    return follows / views


def load_hooks(profile_dir: Path) -> list[HookRecord]:
    path = profile_dir / "state" / "hooks.json"
    if not path.is_file():
        return []
    raw = __import__("json").loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        return []
    return [HookRecord.model_validate(row) for row in raw]


def save_hooks(profile_dir: Path, hooks: list[HookRecord]) -> None:
    path = profile_dir / "state" / "hooks.json"
    atomic_write_json(path, [h.model_dump(mode="json") for h in hooks])


def record_hook_outcome(
    profile_dir: Path,
    record: OutcomeRecord,
    *,
    run_id: str,
) -> None:
    """Upsert hook text into state/hooks.json with outcome summary."""
    hook_text = (record.hook_text or "").strip()
    if not hook_text:
        return
    snap = _latest_metric(record)
    views = snap.views if snap else None
    follows = snap.follows_gained if snap else None
    fpv = follows_per_view(views, follows)
    hooks = load_hooks(profile_dir)
    updated = False
    for hook in hooks:
        if hook.text.casefold() == hook_text.casefold() and hook.format == record.surface:
            hook.used_count = max(hook.used_count, 1)
            hook.run_id = run_id
            hook.published_url = record.published_url
            hook.views = views
            hook.follows_gained = follows
            hook.follows_per_view = fpv
            hook.last_outcome_at = record.published_at
            updated = True
            break
    if not updated:
        hooks.append(
            HookRecord(
                id=f"H{len(hooks) + 1}",
                text=hook_text,
                format=record.surface,
                used_count=1,
                run_id=run_id,
                published_url=record.published_url,
                views=views,
                follows_gained=follows,
                follows_per_view=fpv,
                last_outcome_at=record.published_at,
            )
        )
    save_hooks(profile_dir, hooks)


def collect_hook_performance(
    runs_dir: Path,
    *,
    profile: str | None = None,
) -> list[HookPerfRow]:
    rows: list[HookPerfRow] = []
    if not runs_dir.is_dir():
        return rows
    for run_dir in sorted(p for p in runs_dir.iterdir() if p.is_dir()):
        state = _load_state(run_dir.name, runs_dir=runs_dir)
        if state is None:
            continue
        if profile and state.profile != profile:
            continue
        for outcome in load_outcomes(run_dir.name, runs_dir=runs_dir):
            snap = _latest_metric(outcome)
            if snap is None or snap.views is None:
                continue
            follows = snap.follows_gained or 0
            fpv = follows_per_view(snap.views, follows) or 0.0
            rows.append(
                HookPerfRow(
                    hook_text=outcome.hook_text or "(no hook)",
                    surface=outcome.surface,
                    views=snap.views,
                    follows_gained=follows,
                    follows_per_view=fpv,
                    run_id=run_dir.name,
                    pack_id=outcome.pack_id,
                )
            )
    rows.sort(key=lambda r: r.follows_per_view, reverse=True)
    return rows


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    return float(statistics.median(values))


def collect_format_outcome_stats(
    runs_dir: Path,
    *,
    profile: str | None = None,
) -> list[FormatOutcomeStats]:
    """Per-format acceptance + outcome medians (deterministic)."""
    totals: dict[str, list[str]] = {}
    accepted: dict[str, int] = {}
    views: dict[str, list[float]] = {}
    fpvs: dict[str, list[float]] = {}
    outcome_counts: dict[str, int] = {}

    if not runs_dir.is_dir():
        return []

    for run_dir in sorted(p for p in runs_dir.iterdir() if p.is_dir()):
        state = _load_state(run_dir.name, runs_dir=runs_dir)
        if state is None:
            continue
        if profile and state.profile != profile:
            continue
        pack = load_pack(run_dir.name, runs_dir=runs_dir)
        surfaces = (
            [s.format for s in pack.surfaces]
            if pack is not None
            else [state.brief.format_type]
            if state.brief
            else []
        )
        terminal = state.status not in {"INIT", "CURATED", "DRAFTING", "GATED"}
        kept = state.status == "APPROVED"
        for fmt in surfaces:
            totals.setdefault(fmt, []).append(run_dir.name)
            if terminal and kept:
                accepted[fmt] = accepted.get(fmt, 0) + 1
        for outcome in load_outcomes(run_dir.name, runs_dir=runs_dir):
            outcome_counts[outcome.surface] = outcome_counts.get(outcome.surface, 0) + 1
            snap = _latest_metric(outcome)
            if snap is None:
                continue
            if snap.views is not None:
                views.setdefault(outcome.surface, []).append(float(snap.views))
            fpv = follows_per_view(snap.views, snap.follows_gained)
            if fpv is not None:
                fpvs.setdefault(outcome.surface, []).append(fpv)

    formats = sorted(
        set(totals) | set(outcome_counts) | set(views) | set(fpvs) | set(accepted)
    )
    out: list[FormatOutcomeStats] = []
    for fmt in formats:
        total_n = len(totals.get(fmt, []))
        acc_n = accepted.get(fmt, 0)
        out.append(
            FormatOutcomeStats(
                format=fmt,
                acceptance_rate=(acc_n / total_n) if total_n else None,
                median_views=_median(views.get(fmt, [])),
                median_follows_per_view=_median(fpvs.get(fmt, [])),
                outcomes=outcome_counts.get(fmt, 0),
                accepted=acc_n,
                total=total_n,
            )
        )
    return out


def strategist_hooks_block(
    runs_dir: Path,
    *,
    profile: str | None = None,
    format_type: str | None = None,
    max_chars: int = _STRATEGIST_TOKEN_CAP,
) -> str:
    """Plain-text top/bottom hooks by follows/view for strategist/drafter context."""
    rows = collect_hook_performance(runs_dir, profile=profile)
    if format_type:
        rows = [r for r in rows if r.surface == format_type]
    if not rows:
        return ""
    top = rows[:5]
    bottom = list(reversed(rows[-5:])) if len(rows) > 5 else list(reversed(rows))
    lines = [
        "## Hook performance (from published outcomes)",
        "Top hooks by follows/view:",
    ]
    for row in top:
        lines.append(
            f"- [{row.surface}] {row.hook_text} "
            f"(views={row.views}, follows/view={row.follows_per_view:.4f})"
        )
    lines.append("Bottom hooks by follows/view:")
    for row in bottom:
        lines.append(
            f"- [{row.surface}] {row.hook_text} "
            f"(views={row.views}, follows/view={row.follows_per_view:.4f})"
        )
    text = "\n".join(lines)
    if len(text) > max_chars:
        return text[: max_chars - 1].rstrip() + "…"
    return text


def write_demo_fixture(runs_dir: Path, profile_dir: Path) -> Path:
    """Scripted demo: pack hooks → outcome → hooks.json + telemetry rows."""
    run_id = "run_outcome_demo"
    run_dir = runs_dir / run_id
    pack_dir = run_dir / "pack"
    pack_dir.mkdir(parents=True, exist_ok=True)
    state = RunState(
        run_id=run_id,
        profile="sample",
        status="APPROVED",
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
        raw_prompt="demo walk hook",
    )
    atomic_write_text(run_dir / "state.json", state.model_dump_json())
    atomic_write_text(
        pack_dir / "hooks.md",
        "# Hooks\n\n- **Primary:** If your walk feels pointless, try this one rule.\n",
    )
    from src.schemas import ContentPack, PackCosts, SurfaceAsset

    pack = ContentPack(
        pack_id=f"pack_{run_id}",
        run_id=run_id,
        profile="sample",
        surfaces=[
            SurfaceAsset(
                format="walking_reel",
                path="pack/reel_script.txt",
                sha256="a" * 64,
                word_count=20,
                status="ok",
            )
        ],
        costs=PackCosts(),
        status="complete",
        primary_format="walking_reel",
    )
    atomic_write_text(pack_dir / "pack.json", pack.model_dump_json())
    add_outcome(
        run_id,
        runs_dir=runs_dir,
        surface="walking_reel",
        published_url="https://example.com/reel/demo",
        published_at=date(2026, 12, 1),
        metrics=[
            MetricSnapshot(
                day_offset=7,
                views=2000,
                likes=80,
                follows_gained=10,
            )
        ],
        profile_dir=profile_dir,
    )
    return outcomes_path(run_id, runs_dir=runs_dir)
