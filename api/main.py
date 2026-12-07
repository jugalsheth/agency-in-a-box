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
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from api.deps import get_config_path, get_repo_root, get_runs_dir
from api.schemas import (
    ConfigResponse,
    CreateRunRequest,
    CreateRunResponse,
    HealthResponse,
    MemoryResponse,
    MomentOut,
    ProfileInitRequest,
    ProfileInitResponse,
    ReviewRequest,
    RolesPatchRequest,
    RunDetailResponse,
    RunSummary,
    TopicOut,
)
from src.config import AppConfig, load_config, save_role_overrides
from src.llm import ModelClient
from src.loop import AgencyLoop
from src.memory import MemoryStore
from src.pack import export_pack_zip, load_pack
from src.persist import atomic_write_text
from src.profile_init import (
    OnboardingSpecResponse,
    ProfileSpec,
    build_onboarding_spec,
    is_complete_profile,
    scaffold_profile,
)
from src.publish_check import current_rule_commit_sha
from src.review import apply_review
from src.schemas import ContentPack, HumanFeedback, MomentItem, RunState, TopicEntry
from src.trace import TraceLedger, TraceRecord

app = FastAPI(title="agency-in-a-box")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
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
    return ConfigResponse(
        profile=cfg.profile,
        roles=cfg.roles,
        budgets=cfg.budgets,
        profiles=_list_profiles(),
    )


# --- health & config ---------------------------------------------------------


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(ok=True)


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
    try:
        spec = ProfileSpec.model_validate(body.model_dump())
        dest = scaffold_profile(spec, repo_root=repo_root, environ=os.environ)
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
    states = [_read_state(p / "state.json") for p in runs_dir.iterdir() if p.is_dir()]
    rows = [
        RunSummary(
            run_id=s.run_id,
            status=s.status,
            profile=s.profile,
            created_at=s.created_at,
            updated_at=s.updated_at,
            raw_prompt=s.raw_prompt,
            termination_reason=s.termination_reason,
        )
        for s in states
        if s is not None
    ]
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
    )


@app.get("/runs/{run_id}/pack", response_model=ContentPack)
def get_pack(run_id: str, runs_dir: Path = Depends(get_runs_dir)) -> ContentPack:
    pack = load_pack(run_id, runs_dir=runs_dir)
    if pack is None:
        raise HTTPException(status_code=404, detail=f"pack not found: {run_id}")
    return pack


@app.get("/runs/{run_id}/pack/export")
def export_pack(run_id: str, runs_dir: Path = Depends(get_runs_dir)) -> FileResponse:
    try:
        zip_path = export_pack_zip(run_id, runs_dir=runs_dir)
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
