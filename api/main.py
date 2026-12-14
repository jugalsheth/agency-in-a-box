from __future__ import annotations

import json
import os
import re
import shutil
import uuid
from datetime import date, datetime, timezone
from difflib import unified_diff
from pathlib import Path

from dotenv import load_dotenv
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from api.deps import get_config_path, get_repo_root, get_runs_dir
from api.schemas import (
    ConfigResponse,
    CreateRunRequest,
    CreateRunResponse,
    DemoResponse,
    HealthResponse,
    MemoryResponse,
    MomentOut,
    OutcomeCreateRequest,
    OutcomeListResponse,
    PackViewResponse,
    ProfileInitRequest,
    ProfileInitResponse,
    ReviewRequest,
    RolesPatchRequest,
    RunDetailResponse,
    RunSummary,
    SurfaceView,
    TopicOut,
)
from src.config import AppConfig, load_config, save_role_overrides
from src.formats import load_formats_enabled
from src.llm import ModelClient
from src.loop import AgencyLoop
from src.memory import MemoryStore
from src.outcomes import OutcomesError, add_outcome, load_outcomes
from src.pack import export_pack_zip, load_pack
from src.persist import atomic_write_text
from src.profile_init import (
    OnboardingSpecResponse,
    ProfileSpec,
    build_onboarding_spec,
    is_complete_profile,
    scaffold_profile,
)
from src.publish_check import current_rule_commit_sha, load_approval_manifest
from src.review import apply_review
from src.schemas import (
    ApprovalManifest,
    ContentPack,
    HumanFeedback,
    MomentItem,
    RunState,
    TopicEntry,
)
from src.trace import TraceLedger, TraceRecord

app = FastAPI(title="agency-in-a-box")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[os.environ.get("AGENCY_STUDIO_ORIGIN", "http://localhost:3000")],
    allow_methods=["*"],
    allow_headers=["*"],
)

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_TOPIC_WINDOW_DAYS = 14
_IN_FLIGHT_STATUSES = frozenset({"INIT", "CURATED", "DRAFTING", "GATED"})


# --- helpers -----------------------------------------------------------------


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _bad_request(exc: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


def _require_safe_id(value: str, *, kind: str) -> str:
    if not _SAFE_ID_RE.fullmatch(value):
        raise HTTPException(status_code=400, detail=f"invalid {kind}: {value}")
    return value


def _run_dir(runs_dir: Path, run_id: str) -> Path:
    if not _SAFE_ID_RE.fullmatch(run_id):
        raise HTTPException(status_code=404, detail=f"run not found: {run_id}")
    return runs_dir / run_id


def _read_state(path: Path) -> RunState | None:
    if not path.is_file():
        return None
    try:
        return RunState.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write_state(runs_dir: Path, state: RunState) -> None:
    path = runs_dir / state.run_id / "state.json"
    atomic_write_text(path, state.model_dump_json())


def _config_or_400(
    profile: str, repo_root: Path, config_path: Path
) -> AppConfig:
    _require_safe_id(profile, kind="profile")
    try:
        return load_config(profile=profile, repo_root=repo_root, config_path=config_path)
    except (ValueError, OSError) as exc:
        raise _bad_request(exc) from exc


def _list_profiles() -> list[str]:
    from src.config import list_public_profile_slugs

    profiles = list_public_profile_slugs()
    raw = os.environ.get("AGENCY_PRIVATE_DIR", "").strip()
    if not raw:
        return profiles
    base = Path(raw).expanduser() / "profiles"
    if not base.is_dir():
        return profiles
    names = [
        p.name
        for p in base.iterdir()
        if p.is_dir()
        and _SAFE_ID_RE.fullmatch(p.name)
        and is_complete_profile(p)
    ]
    return profiles + sorted(names)


def _config_response(cfg: AppConfig) -> ConfigResponse:
    formats: list[str] = []
    try:
        formats = load_formats_enabled(cfg.profile_dir)
    except (OSError, ValueError):
        formats = []
    return ConfigResponse(
        profile=cfg.profile,
        roles=cfg.roles,
        budgets=cfg.budgets,
        profiles=_list_profiles(),
        formats_enabled=formats,
    )


# --- health & config ---------------------------------------------------------


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(ok=True)


@app.post("/demo", response_model=DemoResponse)
def run_demo_endpoint(
    repo_root: Path = Depends(get_repo_root),
    runs_dir: Path = Depends(get_runs_dir),
) -> DemoResponse:
    """Zero-key demo: real loop + pack against recorded fixtures ($0)."""
    from src.demo import run_demo
    from src.formats import CORE_FORMATS

    result = run_demo(
        repo_root=repo_root,
        runs_dir=runs_dir,
        formats=list(CORE_FORMATS),
    )
    return DemoResponse(
        banner=str(result["banner"]),
        run_id=str(result["run_id"]),
        status=str(result["status"]),
        budget_usd=float(result["budget_usd"]),
        trace_usd=float(result["trace_usd"]),
        pack_id=str(result["pack_id"]) if result.get("pack_id") else None,
        pack_status=str(result["pack_status"]) if result.get("pack_status") else None,
        surfaces=list(result["surfaces"] or []),  # type: ignore[arg-type]
        export_zip=str(result["export_zip"]) if result.get("export_zip") else None,
    )


@app.get("/onboarding/spec", response_model=OnboardingSpecResponse)
def onboarding_spec(
    repo_root: Path = Depends(get_repo_root),
) -> OnboardingSpecResponse:
    load_dotenv()
    return build_onboarding_spec(repo_root=repo_root, environ=os.environ)


@app.post("/profiles/init", status_code=201, response_model=ProfileInitResponse)
def profiles_init(
    body: ProfileInitRequest,
    repo_root: Path = Depends(get_repo_root),
) -> ProfileInitResponse:
    load_dotenv()
    data = body.model_dump()
    exemplar_texts = list(data.pop("exemplar_texts", []) or [])
    draft_lists = bool(data.pop("draft_lists", False))
    client = None
    if draft_lists and exemplar_texts:
        try:
            cfg = load_config(profile="sample", repo_root=repo_root)
            client = ModelClient(cfg, run_id="onboard_draft")
        except Exception:
            client = None
    try:
        spec = ProfileSpec.model_validate(data)
        dest = scaffold_profile(
            spec,
            repo_root=repo_root,
            environ=os.environ,
            exemplar_texts=exemplar_texts or None,
            draft_lists=draft_lists,
            client=client,
        )
    except (ValueError, OSError) as exc:
        raise _bad_request(exc) from exc
    return ProfileInitResponse(
        slug=spec.slug,
        path=str(dest),
        profiles=_list_profiles(),
    )


@app.get("/config", response_model=ConfigResponse)
def get_config(
    profile: str = "sample",
    repo_root: Path = Depends(get_repo_root),
    config_path: Path = Depends(get_config_path),
) -> ConfigResponse:
    return _config_response(_config_or_400(profile, repo_root, config_path))


@app.patch("/config/roles", response_model=ConfigResponse)
def patch_roles(
    body: RolesPatchRequest,
    profile: str = "sample",
    repo_root: Path = Depends(get_repo_root),
    config_path: Path = Depends(get_config_path),
) -> ConfigResponse:
    updates = {
        role: patch.model_dump(exclude_none=True) for role, patch in body.roles.items()
    }
    try:
        cfg = _config_or_400(profile, repo_root, config_path)
        save_role_overrides(
            updates,
            profile_dir=cfg.profile_dir,
            base_config_path=config_path,
        )
    except (ValueError, OSError) as exc:
        raise _bad_request(exc) from exc
    return _config_response(_config_or_400(profile, repo_root, config_path))


# --- runs --------------------------------------------------------------------


def _persist_failure(
    runs_dir: Path,
    run_id: str,
    profile: str,
    prompt: str,
    exc: Exception,
) -> None:
    state = _read_state(runs_dir / run_id / "state.json")
    now = _utc_now()
    if state is None:
        state = RunState(
            run_id=run_id,
            profile=profile,
            created_at=now,
            updated_at=now,
            raw_prompt=prompt,
        )
    state.status = "FAILED_INTERNAL"
    state.termination_reason = str(exc)[:500]
    state.updated_at = now
    _write_state(runs_dir, state)


def _execute_run(
    cfg: AppConfig,
    runs_dir: Path,
    run_id: str,
    body: CreateRunRequest,
) -> None:
    try:
        load_dotenv()
        ledger = TraceLedger(runs_dir / run_id / "trace.jsonl")
        client = ModelClient(cfg, run_id=run_id, ledger=ledger)
        loop = AgencyLoop(cfg, client, runs_dir, ledger=ledger)
        loop.start(
            body.prompt,
            run_id=run_id,
            as_of=body.as_of,
            force=body.force,
            urls=list(body.urls),
            text_blobs=list(body.text_sources),
            build_pack=body.build_pack,
            formats=list(body.formats) or None,
            quality=body.quality,
        )
    except Exception as exc:  # noqa: BLE001 - background boundary must persist failure
        try:
            _persist_failure(runs_dir, run_id, body.profile, body.prompt, exc)
        except Exception:  # noqa: BLE001 - never raise out of the background task
            return


@app.post("/runs", status_code=202, response_model=CreateRunResponse)
def create_run(
    body: CreateRunRequest,
    background: BackgroundTasks,
    repo_root: Path = Depends(get_repo_root),
    runs_dir: Path = Depends(get_runs_dir),
    config_path: Path = Depends(get_config_path),
) -> CreateRunResponse:
    cfg = _config_or_400(body.profile, repo_root, config_path)
    run_id = f"run_{uuid.uuid4().hex[:12]}"
    now = _utc_now()
    state = RunState(
        run_id=run_id,
        profile=body.profile,
        created_at=now,
        updated_at=now,
        raw_prompt=body.prompt,
    )
    _write_state(runs_dir, state)
    background.add_task(_execute_run, cfg, runs_dir, run_id, body)
    return CreateRunResponse(run_id=run_id, status=state.status)


@app.get("/runs", response_model=list[RunSummary])
def list_runs(runs_dir: Path = Depends(get_runs_dir)) -> list[RunSummary]:
    if not runs_dir.is_dir():
        return []
    rows: list[RunSummary] = []
    for path in runs_dir.iterdir():
        if not path.is_dir():
            continue
        state = _read_state(path / "state.json")
        if state is None:
            continue
        rows.append(
            RunSummary(
                run_id=state.run_id,
                status=state.status,
                profile=state.profile,
                created_at=state.created_at,
                updated_at=state.updated_at,
                raw_prompt=state.raw_prompt,
                termination_reason=state.termination_reason,
                exported=(path / "export" / "exported.json").is_file(),
                published_logged=(path / "outcomes.json").is_file(),
            )
        )
    return sorted(rows, key=lambda r: r.created_at, reverse=True)


def _load_trace(path: Path) -> list[TraceRecord]:
    if not path.is_file():
        return []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    rows: list[TraceRecord] = []
    for line in lines:
        if not line.strip():
            continue
        try:
            rows.append(TraceRecord.model_validate(json.loads(line)))
        except (OSError, ValueError, json.JSONDecodeError):
            continue
    return rows


def _load_feedback(path: Path) -> HumanFeedback | None:
    if not path.is_file():
        return None
    try:
        return HumanFeedback.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _draft_diff(state: RunState) -> str:
    draft1 = state.attempts[0].text if state.attempts else ""
    final = state.final_draft or (state.attempts[-1].text if state.attempts else "")
    lines = unified_diff(
        draft1.splitlines(),
        final.splitlines(),
        fromfile="draft_1",
        tofile="final_draft",
        lineterm="",
    )
    return "\n".join(lines)


def _load_approval(run_dir: Path, run_id: str, runs_dir: Path) -> ApprovalManifest | None:
    if not (run_dir / "approval_manifest.json").is_file():
        return None
    try:
        return load_approval_manifest(run_id, runs_dir=runs_dir)
    except (OSError, ValueError):
        return None


def _pack_view(pack: ContentPack, *, runs_dir: Path) -> PackViewResponse:
    run_dir = runs_dir / pack.run_id
    views: list[SurfaceView] = []
    for surface in pack.surfaces:
        rel = surface.path
        if rel.startswith("pack/"):
            rel = rel[len("pack/") :]
        path = run_dir / "pack" / rel
        text = ""
        if path.is_file():
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                text = ""
        views.append(
            SurfaceView(
                format=surface.format,
                path=surface.path,
                sha256=surface.sha256,
                word_count=surface.word_count,
                status=surface.status,
                error=surface.error,
                text=text,
            )
        )
    return PackViewResponse(
        pack_id=pack.pack_id,
        run_id=pack.run_id,
        profile=pack.profile,
        claim_set=list(pack.claim_set),
        surfaces=views,
        costs=pack.costs,
        status=pack.status,
        primary_format=pack.primary_format,
    )


@app.get("/runs/{run_id}", response_model=RunDetailResponse)
def get_run(run_id: str, runs_dir: Path = Depends(get_runs_dir)) -> RunDetailResponse:
    run_dir = _run_dir(runs_dir, run_id)
    state = _read_state(run_dir / "state.json")
    if state is None:
        raise HTTPException(status_code=404, detail=f"run not found: {run_id}")
    return RunDetailResponse(
        state=state,
        trace=_load_trace(run_dir / "trace.jsonl"),
        feedback=_load_feedback(run_dir / "human_feedback.json"),
        draft_diff=_draft_diff(state),
        final_draft=state.final_draft,
        approval=_load_approval(run_dir, run_id, runs_dir),
        exported=(run_dir / "export" / "exported.json").is_file(),
    )


@app.get("/runs/{run_id}/pack", response_model=PackViewResponse)
def get_pack(run_id: str, runs_dir: Path = Depends(get_runs_dir)) -> PackViewResponse:
    pack = load_pack(run_id, runs_dir=runs_dir)
    if pack is None:
        raise HTTPException(status_code=404, detail=f"pack not found: {run_id}")
    return _pack_view(pack, runs_dir=runs_dir)


@app.get("/runs/{run_id}/outcomes", response_model=OutcomeListResponse)
def get_outcomes(
    run_id: str,
    runs_dir: Path = Depends(get_runs_dir),
) -> OutcomeListResponse:
    run_dir = _run_dir(runs_dir, run_id)
    if not (run_dir / "state.json").is_file():
        raise HTTPException(status_code=404, detail=f"run not found: {run_id}")
    return OutcomeListResponse(
        run_id=run_id,
        outcomes=load_outcomes(run_id, runs_dir=runs_dir),
    )


@app.post("/runs/{run_id}/outcomes", response_model=OutcomeListResponse)
def create_outcome(
    run_id: str,
    body: OutcomeCreateRequest,
    repo_root: Path = Depends(get_repo_root),
    runs_dir: Path = Depends(get_runs_dir),
    config_path: Path = Depends(get_config_path),
) -> OutcomeListResponse:
    if not (runs_dir / run_id / "state.json").is_file():
        raise HTTPException(status_code=404, detail=f"run not found: {run_id}")
    try:
        cfg = _config_or_400(body.profile, repo_root, config_path)
        add_outcome(
            run_id,
            runs_dir=runs_dir,
            surface=body.surface,
            published_url=body.published_url,
            published_at=body.published_at,
            hook_text=body.hook_text,
            metrics=list(body.metrics),
            profile_dir=cfg.profile_dir,
        )
    except OutcomesError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return OutcomeListResponse(
        run_id=run_id,
        outcomes=load_outcomes(run_id, runs_dir=runs_dir),
    )


@app.get("/runs/{run_id}/pack/export")
def export_pack(
    run_id: str,
    exclude: list[str] = Query(default=[]),
    runs_dir: Path = Depends(get_runs_dir),
) -> FileResponse:
    try:
        zip_path = export_pack_zip(
            run_id,
            runs_dir=runs_dir,
            exclude_formats=list(exclude),
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FileResponse(
        path=zip_path,
        media_type="application/zip",
        filename=zip_path.name,
    )


@app.post("/runs/{run_id}/review", response_model=HumanFeedback)
def review_run(
    run_id: str,
    body: ReviewRequest,
    repo_root: Path = Depends(get_repo_root),
    runs_dir: Path = Depends(get_runs_dir),
    config_path: Path = Depends(get_config_path),
) -> HumanFeedback:
    run_dir = _run_dir(runs_dir, run_id)
    state = _read_state(run_dir / "state.json")
    if state is None:
        raise HTTPException(status_code=404, detail=f"run not found: {run_id}")
    cfg = _config_or_400(state.profile, repo_root, config_path)
    try:
        return apply_review(
            run_id,
            action=body.action,
            rationale=body.rationale,
            runs_dir=runs_dir,
            profile_dir=cfg.profile_dir,
            edited_text=body.edited_text,
            failure_tags=body.failure_tags,
            rule_commit_sha=current_rule_commit_sha(repo_root),
            reviewed_at=_utc_now(),
            profile=cfg.profile,
        )
    except (ValueError, OSError) as exc:
        raise _bad_request(exc) from exc


@app.delete("/runs/{run_id}", status_code=204)
def delete_run(
    run_id: str,
    repo_root: Path = Depends(get_repo_root),
    runs_dir: Path = Depends(get_runs_dir),
    config_path: Path = Depends(get_config_path),
) -> Response:
    run_dir = _run_dir(runs_dir, run_id)
    state = _read_state(run_dir / "state.json")
    if state is None:
        raise HTTPException(status_code=404, detail=f"run not found: {run_id}")
    if state.status in _IN_FLIGHT_STATUSES:
        raise HTTPException(
            status_code=409,
            detail="run still in progress; wait until writing finishes",
        )
    profile = state.profile
    shutil.rmtree(run_dir)
    try:
        cfg = load_config(profile=profile, repo_root=repo_root, config_path=config_path)
        MemoryStore(cfg.profile_dir).remove_topics_for_run(run_id)
    except (ValueError, OSError):
        # Missing profile / topics file — run is already gone.
        pass
    return Response(status_code=204)


# --- memory ------------------------------------------------------------------


def _moment_status(moment: MomentItem, as_of: date) -> str:
    if not moment.last_used_at:
        return "AVAILABLE"
    age_days = (as_of - date.fromisoformat(moment.last_used_at)).days
    if age_days < 0 or age_days >= moment.cooldown_days:
        return "AVAILABLE"
    return f"ON COOLDOWN ({moment.cooldown_days - age_days} days left)"


def _topic_days_ago(entry: TopicEntry, as_of: date) -> int:
    return (as_of - date.fromisoformat(entry.covered_at)).days


def _topic_window_status(days_ago: int) -> str:
    if 0 <= days_ago <= _TOPIC_WINDOW_DAYS:
        return "BLOCKED (<14d)"
    return "EXPIRED"


def _moment_out(moment: MomentItem, as_of: date) -> MomentOut:
    return MomentOut(
        **moment.model_dump(),
        status=_moment_status(moment, as_of),
    )


def _topic_out(entry: TopicEntry, as_of: date) -> TopicOut:
    days_ago = _topic_days_ago(entry, as_of)
    return TopicOut(
        **entry.model_dump(),
        days_ago=days_ago,
        window_status=_topic_window_status(days_ago),
    )


@app.get("/memory/{profile}", response_model=MemoryResponse)
def get_memory(
    profile: str,
    as_of: date | None = None,
    repo_root: Path = Depends(get_repo_root),
    config_path: Path = Depends(get_config_path),
) -> MemoryResponse:
    cfg = _config_or_400(profile, repo_root, config_path)
    effective = as_of or _utc_now().date()
    store = MemoryStore(cfg.profile_dir)
    return MemoryResponse(
        profile=profile,
        as_of=effective,
        moments=[_moment_out(m, effective) for m in store.list_moments()],
        topics=[_topic_out(t, effective) for t in store.list_topics()],
    )
