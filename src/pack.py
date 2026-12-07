from __future__ import annotations

import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

from src.derivatives import (
    check_text_claim_fidelity,
    extract_claims,
    generate_derivatives,
    generate_surface_text,
)
from src.formats import load_formats_enabled
from src.gate_deterministic import run_tier0
from src.persist import atomic_write_text
from src.publish_check import content_sha256
from src.schemas import (
    Claim,
    ContentBrief,
    ContentPack,
    PackCosts,
    RunState,
    SurfaceAsset,
    SurfaceDraft,
)


class SupportsComplete(Protocol):
    def complete(
        self,
        role: str,
        messages: list[dict[str, str]],
        *,
        response_format: type | None = None,
        tools: list | None = None,
        step: str = "complete",
    ) -> object: ...


_SURFACE_FILES: dict[str, str] = {
    "walking_reel": "reel_script.txt",
    "talking_head": "reel_script.txt",
    "linkedin_post": "linkedin_post.txt",
    "linkedin_carousel": "carousel/slides.md",
    "newsletter_item": "newsletter_item.md",
}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _brief_for_format(brief: ContentBrief, format_type: str) -> ContentBrief:
    return brief.model_copy(update={"format_type": format_type})


def _write_surface_file(pack_dir: Path, format_type: str, text: str) -> Path:
    rel = _SURFACE_FILES.get(format_type, f"{format_type}.txt")
    path = pack_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.strip() + "\n", encoding="utf-8")
    return path


def _asset_for(
    *,
    format_type: str,
    path: Path,
    pack_dir: Path,
    status: str,
    error: str | None = None,
) -> SurfaceAsset:
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    rel = str(path.relative_to(pack_dir)).replace("\\", "/")
    return SurfaceAsset(
        format=format_type,
        path=f"pack/{rel}",
        sha256=content_sha256(text) if text else "",
        word_count=len(text.split()),
        status=status,  # type: ignore[arg-type]
        error=error,
    )


def assemble_pack(
    state: RunState,
    *,
    profile_dir: Path,
    runs_dir: Path,
    client: SupportsComplete,
    formats: list[str] | None = None,
    primary_usd: float = 0.0,
) -> ContentPack:
    assert state.brief is not None
    assert state.final_draft is not None
    draft = state.final_draft
    brief = state.brief
    enabled = formats or load_formats_enabled(profile_dir)
    primary = brief.format_type
    if primary not in enabled:
        enabled = [primary, *[f for f in enabled if f != primary]]

    source_ids = [s.id for s in brief.sources]
    claims = extract_claims(draft, source_ids=source_ids)
    pack_id = f"pack_{state.run_id}"
    pack_dir = runs_dir / state.run_id / "pack"
    pack_dir.mkdir(parents=True, exist_ok=True)

    surfaces: list[SurfaceAsset] = []
    primary_path = _write_surface_file(pack_dir, primary, draft)
    surfaces.append(
        _asset_for(
            format_type=primary,
            path=primary_path,
            pack_dir=pack_dir,
            status="ok",
        )
    )

    hooks = generate_derivatives(draft, brief, client)
    hooks_path = pack_dir / "hooks.md"
    hooks_path.write_text(
        (
            f"# Hooks\n\n"
            f"- **Primary:** {hooks.hook_1}\n"
            f"- Alt 2: {hooks.hook_2}\n"
            f"- Alt 3: {hooks.hook_3}\n"
            f"\n## LinkedIn stub\n\n{hooks.linkedin_stub}\n"
        ),
        encoding="utf-8",
    )

    for fmt in enabled:
        if fmt == primary:
            continue
        asset = _generate_surface_with_retries(
            draft=draft,
            brief=brief,
            format_type=fmt,
            claims=claims,
            client=client,
            profile_dir=profile_dir,
            pack_dir=pack_dir,
        )
        surfaces.append(asset)

    from src.producer import assemble_producer_artifacts

    present = [s.format for s in surfaces if s.status == "ok"]
    assemble_producer_artifacts(
        state=state,
        pack_dir=pack_dir,
        profile_dir=profile_dir,
        surfaces_present=present,
    )
    # Refresh hashes after teleprompter / render rewrites.
    refreshed: list[SurfaceAsset] = []
    for surface in surfaces:
        if surface.status != "ok":
            refreshed.append(surface)
            continue
        rel = surface.path[len("pack/") :] if surface.path.startswith("pack/") else surface.path
        path = pack_dir / rel
        refreshed.append(
            _asset_for(
                format_type=surface.format,
                path=path,
                pack_dir=pack_dir,
                status="ok",
            )
        )
    surfaces = refreshed

    failed = [s for s in surfaces if s.status == "failed"]
    status: str = "complete"
    if failed and len(failed) == len(surfaces):
        status = "failed"
    elif failed:
        status = "partial"

    pack = ContentPack(
        pack_id=pack_id,
        run_id=state.run_id,
        profile=state.profile,
        claim_set=claims,
        surfaces=surfaces,
        costs=PackCosts(
            total_usd=primary_usd + state.budget.usd_spent,
            by_surface=[f"{s.format}:{s.status}" for s in surfaces],
            notes="roll-up includes run budget at pack assembly time",
        ),
        status=status,  # type: ignore[arg-type]
        primary_format=primary,
    )
    atomic_write_text(pack_dir / "pack.json", pack.model_dump_json(indent=2))
    return pack


def _generate_surface_with_retries(
    *,
    draft: str,
    brief: ContentBrief,
    format_type: str,
    claims: list[Claim],
    client: SupportsComplete,
    profile_dir: Path,
    pack_dir: Path,
) -> SurfaceAsset:
    last_error = "unknown"
    for _attempt in range(2):
        try:
            surface = generate_surface_text(
                draft,
                brief,
                format_type=format_type,
                claims=claims,
                client=client,
            )
        except (TypeError, ValueError) as exc:
            last_error = str(exc)
            continue
        fidelity = check_text_claim_fidelity(draft, surface.text)
        if not fidelity.passed:
            last_error = (
                "claim_fidelity: novel="
                + ",".join(fidelity.novel_claims)
                + " missing="
                + ",".join(fidelity.missing_claims)
            )
            continue
        fmt_brief = _brief_for_format(brief, format_type)
        # Align brief word band loosely for formats that use char/slide rules
        if format_type in {"linkedin_post", "linkedin_carousel", "newsletter_item"}:
            fmt_brief = fmt_brief.model_copy(
                update={"target_word_min": 1, "target_word_max": 2000}
            )
        tier0 = run_tier0(surface.text, fmt_brief, profile_dir)
        if not tier0.passed:
            last_error = "tier0:" + ",".join(v.rule_id for v in tier0.violations)
            continue
        path = _write_surface_file(pack_dir, format_type, surface.text)
        return _asset_for(
            format_type=format_type,
            path=path,
            pack_dir=pack_dir,
            status="ok",
        )
    fail_path = _write_surface_file(
        pack_dir, format_type, f"[failed surface: {last_error}]\n"
    )
    return _asset_for(
        format_type=format_type,
        path=fail_path,
        pack_dir=pack_dir,
        status="failed",
        error=last_error,
    )


def load_pack(run_id: str, *, runs_dir: Path) -> ContentPack | None:
    path = runs_dir / run_id / "pack" / "pack.json"
    if not path.is_file():
        return None
    return ContentPack.model_validate_json(path.read_text(encoding="utf-8"))


def export_pack_zip(
    run_id: str,
    *,
    runs_dir: Path,
    exclude_formats: list[str] | None = None,
) -> Path:
    pack_dir = runs_dir / run_id / "pack"
    if not pack_dir.is_dir():
        raise FileNotFoundError(f"no pack for run {run_id}")
    pack = load_pack(run_id, runs_dir=runs_dir)
    slug = pack.pack_id if pack else f"pack_{run_id}"
    excluded = set(exclude_formats or [])
    skip_rels: set[str] = set()
    if pack is not None and excluded:
        for surface in pack.surfaces:
            if surface.format not in excluded:
                continue
            rel = surface.path
            if rel.startswith("pack/"):
                rel = rel[len("pack/") :]
            skip_rels.add(rel)
    export_dir = runs_dir / run_id / "export"
    export_dir.mkdir(parents=True, exist_ok=True)
    zip_path = export_dir / f"{slug}.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(pack_dir.rglob("*")):
            if not path.is_file():
                continue
            arc = str(path.relative_to(pack_dir)).replace("\\", "/")
            if arc in skip_rels:
                continue
            zf.write(path, arcname=arc)
    marker = export_dir / "exported.json"
    atomic_write_text(
        marker,
        json.dumps(
            {
                "run_id": run_id,
                "exported_at": _utc_now().isoformat(),
                "excluded_formats": sorted(excluded),
            }
        ),
    )
    return zip_path


def pack_surface_paths(pack: ContentPack, *, runs_dir: Path) -> list[tuple[str, Path]]:
    run_dir = runs_dir / pack.run_id
    out: list[tuple[str, Path]] = []
    for surface in pack.surfaces:
        if surface.status != "ok":
            continue
        # path like pack/reel_script.txt
        rel = surface.path
        if rel.startswith("pack/"):
            rel = rel[len("pack/") :]
        out.append((surface.format, run_dir / "pack" / rel))
    return out
