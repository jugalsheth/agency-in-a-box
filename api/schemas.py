from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

from src.config import Budgets, ReasoningEffort, RoleConfig
from src.profile_init import StarterMoment, ToneStyle
from src.schemas import (
    ApprovalManifest,
    Claim,
    HumanFeedback,
    MetricSnapshot,
    OutcomeRecord,
    PackCosts,
    RunState,
    RunStatus,
)
from src.trace import TraceRecord


class HealthResponse(BaseModel):
    ok: bool = True


class ConfigResponse(BaseModel):
    profile: str
    roles: dict[str, RoleConfig]
    budgets: Budgets
    profiles: list[str]
    formats_enabled: list[str] = Field(default_factory=list)


class RolePatch(BaseModel):
    model: str | None = None
    reasoning_effort: ReasoningEffort | None = None


class RolesPatchRequest(BaseModel):
    roles: dict[str, RolePatch]


class CreateRunRequest(BaseModel):
    prompt: str = Field(min_length=1)
    profile: str = "sample"
    force: bool = False
    as_of: date | None = None
    urls: list[str] = Field(default_factory=list)
    text_sources: list[str] = Field(default_factory=list)
    build_pack: bool = True
    formats: list[str] = Field(default_factory=list)
    quality: Literal["standard", "premium"] = "standard"


class CreateRunResponse(BaseModel):
    run_id: str
    status: RunStatus


class RunSummary(BaseModel):
    run_id: str
    status: RunStatus
    profile: str
    created_at: datetime
    updated_at: datetime
    raw_prompt: str
    termination_reason: str | None = None
    exported: bool = False
    published_logged: bool = False


class RunDetailResponse(BaseModel):
    state: RunState
    trace: list[TraceRecord]
    feedback: HumanFeedback | None = None
    draft_diff: str
    final_draft: str | None = None
    approval: ApprovalManifest | None = None
    exported: bool = False


class ReviewRequest(BaseModel):
    action: Literal["approve", "edit", "reject"]
    rationale: str
    edited_text: str | None = None
    failure_tags: list[str] | None = None


class SurfaceView(BaseModel):
    format: str
    path: str
    sha256: str
    word_count: int = 0
    status: Literal["ok", "failed"] = "ok"
    error: str | None = None
    text: str = ""


class PackViewResponse(BaseModel):
    pack_id: str
    run_id: str
    profile: str
    claim_set: list[Claim] = Field(default_factory=list)
    surfaces: list[SurfaceView] = Field(default_factory=list)
    costs: PackCosts = Field(default_factory=PackCosts)
    status: Literal["complete", "partial", "failed"] = "complete"
    primary_format: str = "walking_reel"


class OutcomeCreateRequest(BaseModel):
    surface: str = Field(min_length=1)
    published_url: str | None = None
    published_at: date | None = None
    hook_text: str | None = None
    metrics: list[MetricSnapshot] = Field(default_factory=list)
    profile: str = "sample"


class OutcomeListResponse(BaseModel):
    run_id: str
    outcomes: list[OutcomeRecord]


class MomentOut(BaseModel):
    id: str
    title: str
    summary: str
    tags: list[str]
    banked_at: str
    last_used_at: str | None
    cooldown_days: int
    use_count: int
    status: str


class TopicOut(BaseModel):
    id: str
    topic: str
    keywords: list[str]
    covered_at: str
    run_id: str
    days_ago: int
    window_status: str


class MemoryResponse(BaseModel):
    profile: str
    as_of: date
    moments: list[MomentOut]
    topics: list[TopicOut]


class ProfileInitRequest(BaseModel):
    slug: str
    display_name: str
    persona_summary: str
    audience: str
    tone_style: ToneStyle = "calm_practical"
    word_min: int = 80
    word_max: int = 140
    judge_threshold: int = 24
    banned_phrases: list[str] = Field(default_factory=list)
    starter_moments: list[StarterMoment] = Field(default_factory=list)
    overwrite: bool = False
    exemplar_texts: list[str] = Field(
        default_factory=list,
        description="3–5 past posts (same as CLI --from-exemplars)",
    )
    draft_lists: bool = False


class ProfileInitResponse(BaseModel):
    slug: str
    path: str
    profiles: list[str]


class DemoResponse(BaseModel):
    banner: str
    run_id: str
    status: str
    budget_usd: float
    trace_usd: float
    pack_id: str | None = None
    pack_status: str | None = None
    surfaces: list[str] = Field(default_factory=list)
    export_zip: str | None = None
