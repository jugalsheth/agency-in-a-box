"""Zero-key demo: real loop/gates/pack with recorded model responses."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from src.config import load_config
from src.loop import AgencyLoop
from src.pack import export_pack_zip, load_pack
from src.replay import (
    DEMO_BANNER,
    DEMO_PROMPT,
    ReplayClient,
    build_default_catalog,
    write_demo_catalog,
)
from src.trace import TraceLedger


def demo_dir(repo_root: Path) -> Path:
    return repo_root / "examples" / "demo"


def ensure_demo_fixtures(repo_root: Path) -> Path:
    """Ensure examples/demo/replay.json exists (idempotent)."""
    root = demo_dir(repo_root)
    root.mkdir(parents=True, exist_ok=True)
    catalog_path = root / "replay.json"
    blob = "Easy aerobic walks support a conversational pace for most adults."
    sha = hashlib.sha256(blob.encode("utf-8")).hexdigest()
    url = f"user://paste-1-{sha[:12]}"
    if not catalog_path.is_file():
        write_demo_catalog(catalog_path, source_url=url, source_sha=sha)
    else:
        # Refresh if missing required roles (drift guard for older catalogs).
        data = json.loads(catalog_path.read_text(encoding="utf-8"))
        by_role = data.get("by_role") or {}
        required = {
            "curator",
            "drafter",
            "gate_tier1",
            "gate_judge",
            "derivatives:DerivativePack",
            "derivatives:SurfaceDraft",
        }
        if not required.issubset(by_role):
            write_demo_catalog(catalog_path, source_url=url, source_sha=sha)
    # Mirror source blob for humans inspecting the demo pack. Bundled wheel
    # resources already match, so an installed demo never writes there.
    mirrors = {
        root / "source.txt": blob + "\n",
        root / "README.md": (
            f"# Demo fixtures\n\n{DEMO_BANNER}\n\n"
            "Recorded model responses for `agency demo`. No API keys required.\n"
        ),
    }
    for path, text in mirrors.items():
        if not path.is_file() or path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8")
    return catalog_path


def run_demo(
    *,
    repo_root: Path,
    runs_dir: Path | None = None,
    formats: list[str] | None = None,
) -> dict[str, object]:
    """Run the real AgencyLoop against replay fixtures. Returns summary dict."""
    catalog_path = ensure_demo_fixtures(repo_root)
    cfg = load_config(profile="sample", repo_root=repo_root)
    target_runs = runs_dir if runs_dir is not None else repo_root / "runs"
    run_id = "run_demo"
    run_dir = target_runs / run_id
    if run_dir.exists():
        import shutil

        shutil.rmtree(run_dir)
    run_dir.mkdir(parents=True)
    ledger = TraceLedger(run_dir / "trace.jsonl")
    client = ReplayClient.from_path(catalog_path, ledger=ledger)
    # Bind run_id onto ledger for trace records.
    setattr(ledger, "run_id", run_id)

    blob = json.loads(catalog_path.read_text(encoding="utf-8")).get(
        "source_blob",
        "Easy aerobic walks support a conversational pace for most adults.",
    )
    loop = AgencyLoop(cfg, client, target_runs, ledger=ledger)
    state = loop.start(
        DEMO_PROMPT,
        run_id=run_id,
        force=True,
        text_blobs=[str(blob)],
        build_pack=True,
        formats=formats
        or [
            "walking_reel",
            "linkedin_post",
            "talking_head",
            "newsletter_item",
            "linkedin_carousel",
        ],
        quality="standard",
    )
    pack = load_pack(run_id, runs_dir=target_runs)
    zip_path = None
    if pack is not None and state.status == "PASSED_GATE":
        zip_path = export_pack_zip(run_id, runs_dir=target_runs)

    trace_usd = 0.0
    trace_path = run_dir / "trace.jsonl"
    if trace_path.is_file():
        for line in trace_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            trace_usd += float(row.get("usd_cost") or 0.0)

    return {
        "banner": DEMO_BANNER,
        "run_id": run_id,
        "status": state.status,
        "budget_usd": float(state.budget.usd_spent),
        "trace_usd": trace_usd,
        "pack_id": pack.pack_id if pack else None,
        "pack_status": pack.status if pack else None,
        "surfaces": [s.format for s in pack.surfaces] if pack else [],
        "export_zip": str(zip_path) if zip_path else None,
        "calls": list(client.calls),
    }


def refresh_catalog(repo_root: Path) -> Path:
    """Force-rewrite demo catalog from code defaults."""
    blob = "Easy aerobic walks support a conversational pace for most adults."
    sha = hashlib.sha256(blob.encode("utf-8")).hexdigest()
    url = f"user://paste-1-{sha[:12]}"
    path = demo_dir(repo_root) / "replay.json"
    write_demo_catalog(path, source_url=url, source_sha=sha)
    return path
