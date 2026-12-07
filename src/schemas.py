from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field


# --- Tool & Source Contracts ---

class ToolResult(BaseModel):
    ok: bool
    data: str | None = None
    error: str | None = None
    latency_ms: int = 0


class SourceRecord(BaseModel):
    """A source produced by the research layer (fetched or user-supplied)."""

    url: str
    title: str
    fetched_at: datetime
    content_sha256: str
    excerpt: str
    injection_flagged: bool = False
    origin: Literal["fetched", "user_supplied"] = "fetched"


class SourceItem(BaseModel):
    id: str = Field(description="Short citation ID, e.g. S1, S2")
    url: str
    title: str
    verified_facts: list[str]
    raw_excerpt: str
    injection_flagged: bool = False
    fetched_at: datetime | None = None
    content_sha256: str = ""
    origin: Literal["fetched", "user_supplied"] = "fetched"


class ContentBrief(BaseModel):
    topic: str
    format_type: Literal[
        "walking_reel",
        "talking_head",
        "linkedin_post",
        "linkedin_carousel",
        "newsletter_item",
    ]
    angle: str
    target_word_min: int
    target_word_max: int
    sources: list[SourceItem]
    allowed_moment_ids: list[str] = Field(default_factory=list)
    source_hashes: list[str] = Field(default_factory=list)


# --- 3-Tier Gate Contracts ---

class Tier0Violation(BaseModel):
    rule_id: str  # e.g., "WORD_BAND", "BANNED_PHRASE", "SPOKEN_STATS_WALKING_REEL", "MISSING_SOURCE"
    message: str
    excerpt: str = ""


class Tier0Result(BaseModel):
    passed: bool
    word_count: int
    violations: list[Tier0Violation] = Field(default_factory=list)
    latency_ms: int = 0


class Tier1Check(BaseModel):
    check_id: Literal["UNSOURCED_NUMBER", "INVENTED_ANECDOTE", "PROMPT_INJECTION_LEAK"]
    passed: bool
    confidence: float = Field(ge=0.0, le=1.0)
    evidence: str


class Tier1Result(BaseModel):
    passed: bool
    checks: list[Tier1Check]


class JudgeDimensionScore(BaseModel):
    dimension: Literal[
        "friend_test",
        "gate_zero_viewer_rule",
        "mechanical_loop",
        "named_artifact",
        "voice_fidelity",
        "hook_strength",
    ]
    score: int = Field(ge=0, le=5)
    floor: int = Field(ge=0, le=5)
    passed_floor: bool
    rationale: str


class JudgeVerdict(BaseModel):
    passed: bool
    total_score: int = Field(ge=0, le=30)
    ship_threshold: int = 24
    dimensions: list[JudgeDimensionScore]
    actionable_revisions: list[str]
    summary: str
    borderline: bool = False


class GateSummary(BaseModel):
    round_num: int
    tier0: Tier0Result
    tier1: Tier1Result | None = None
    tier2: JudgeVerdict | None = None
    passed: bool


# --- Run State Machine & Observability ---

RunStatus = Literal[
    "INIT",
    "CURATED",
    "DRAFTING",
    "GATED",
    "PASSED_GATE",
    "FAILED_MAX_ROUNDS",
    "FAILED_CIRCUIT_BREAKER",
    "FAILED_BUDGET",
    "FAILED_DUPLICATE_TOPIC",
    "FAILED_INTERNAL",
    "APPROVED",
    "REJECTED",
]


class BudgetState(BaseModel):
    rounds_used: int = 0
    input_tokens: int = 0
    cached_tokens: int = 0
    thinking_tokens: int = 0
    output_tokens: int = 0
    usd_spent: float = 0.0
    elapsed_seconds: float = 0.0


class DraftAttempt(BaseModel):
    round_num: int
    text: str
    gate: GateSummary


# --- Memory Engine Contracts ---

class MomentItem(BaseModel):
    id: str
    title: str
    summary: str
    tags: list[str] = Field(default_factory=list)
    banked_at: str  # ISO date
    last_used_at: str | None = None  # ISO date
    cooldown_days: int = 14
    use_count: int = 0


class MomentRefusal(BaseModel):
    moment_id: str
    title: str
    last_used_at: str  # ISO date of prior use
    remaining_cooldown_days: int
    reason: str


class TopicEntry(BaseModel):
    id: str
    topic: str
    keywords: list[str] = Field(default_factory=list)
    covered_at: str  # ISO date
    run_id: str = ""


class TopicDuplicateMatch(BaseModel):
    topic_id: str
    topic: str
    covered_at: str
    score: float
    shared_tokens: list[str]
    days_ago: int


class VoiceExemplar(BaseModel):
    format_type: str
    filename: str
    text: str


class MemoryLookupResult(BaseModel):
    duplicate_topic: TopicDuplicateMatch | None = None
    moments: list[MomentItem] = Field(default_factory=list)
    moment_refusals: list[MomentRefusal] = Field(default_factory=list)
    exemplars: list[VoiceExemplar] = Field(default_factory=list)


class RunState(BaseModel):
    run_id: str
    profile: str
    status: RunStatus = "INIT"
    created_at: datetime
    updated_at: datetime
    raw_prompt: str
    brief: ContentBrief | None = None
    attempts: list[DraftAttempt] = Field(default_factory=list)
    final_draft: str | None = None
    budget: BudgetState = Field(default_factory=BudgetState)
    termination_reason: str | None = None
    memory: MemoryLookupResult | None = None


# --- Human Moat & Two-Gate Publish Boundary ---

class HumanFeedback(BaseModel):
    run_id: str
    verdict: Literal["approved", "approved_with_edits", "rejected"]
    failure_tags: list[str] = Field(default_factory=list)
    rationale: str
    unified_diff: str = ""
    reviewed_at: datetime


class SurfaceHashItem(BaseModel):
    format: str
    path: str
    sha256: str


class ApprovalManifest(BaseModel):
    run_id: str
    normalized_sha256: str
    rule_commit_sha: str
    approved_at: datetime
    approved_text: str
    surface_hashes: list[SurfaceHashItem] = Field(default_factory=list)


class DerivativePack(BaseModel):
    linkedin_stub: str
    hook_1: str
    hook_2: str
    hook_3: str


class SurfaceDraft(BaseModel):
    """LLM output for one pack surface (claims locked)."""

    text: str


class ClaimFidelityResult(BaseModel):
    passed: bool
    novel_claims: list[str] = Field(default_factory=list)
    missing_claims: list[str] = Field(default_factory=list)
    ambiguous: bool = False


class Claim(BaseModel):
    id: str
    text: str
    source_ids: list[str] = Field(default_factory=list)
    moment_ids: list[str] = Field(default_factory=list)


class SurfaceAsset(BaseModel):
    format: str
    path: str
    sha256: str
    word_count: int = 0
    status: Literal["ok", "failed"] = "ok"
    error: str | None = None


class PackCosts(BaseModel):
    total_usd: float = 0.0
    by_surface: list[str] = Field(default_factory=list)
    notes: str = ""


class ContentPack(BaseModel):
    pack_id: str
    run_id: str
    profile: str
    claim_set: list[Claim] = Field(default_factory=list)
    surfaces: list[SurfaceAsset] = Field(default_factory=list)
    costs: PackCosts = Field(default_factory=PackCosts)
    status: Literal["complete", "partial", "failed"] = "complete"
    primary_format: str = "walking_reel"


# --- Feedback Loop / Rule Proposals ---

class VerdictCounts(BaseModel):
    approved: int = 0
    approved_with_edits: int = 0
    rejected: int = 0


class TagCount(BaseModel):
    tag: str
    count: int


class RationalePhrase(BaseModel):
    phrase: str
    count: int


class DiffSample(BaseModel):
    run_id: str
    unified_diff: str


class RuleProposal(BaseModel):
    failure_tag: str
    occurrences: int
    target: Literal["brand.md", "gatekeeper.md", "tier0"]
    suggested_addition: str
    sample_rationales: list[str]
    sample_run_ids: list[str]


class StoredProposal(BaseModel):
    proposal_id: str
    created_at: datetime
    status: Literal["pending", "applied", "skipped"]
    profile: str
    failure_tag: str
    occurrences: int
    target: Literal["brand.md", "gatekeeper.md", "tier0"]
    suggested_addition: str
    sample_rationales: list[str]
    sample_run_ids: list[str]
    applied_at: datetime | None = None
    backup_path: str | None = None


class ApplyResult(BaseModel):
    proposal_id: str
    status: Literal["applied", "skipped"]
    target_path: str | None = None
    backup_path: str | None = None
    unified_diff: str = ""


class FeedbackSummary(BaseModel):
    profile_filter: str | None = None
    runs_scanned: int
    feedback_files_found: int
    verdict_counts: VerdictCounts
    failure_tag_counts: list[TagCount]
    top_rationale_phrases: list[RationalePhrase]
    sample_diffs: list[DiffSample]
    proposals: list[RuleProposal]


class MetricSnapshot(BaseModel):
    day_offset: Literal[1, 7, 14]
    views: int | None = None
    likes: int | None = None
    comments: int | None = None
    shares: int | None = None
    saves: int | None = None
    follows_gained: int | None = None


class OutcomeRecord(BaseModel):
    pack_id: str
    surface: str
    published_at: date
    published_url: str | None = None
    metrics: list[MetricSnapshot] = Field(default_factory=list)
    hook_text: str | None = None


class HookRecord(BaseModel):
    id: str
    text: str
    format: str
    used_count: int = 0
    run_id: str | None = None
    published_url: str | None = None
    views: int | None = None
    follows_gained: int | None = None
    follows_per_view: float | None = None
    last_outcome_at: date | None = None


class HookPerfRow(BaseModel):
    hook_text: str
    surface: str
    views: int
    follows_gained: int
    follows_per_view: float
    run_id: str = ""
    pack_id: str = ""


class FormatOutcomeStats(BaseModel):
    format: str
    acceptance_rate: float | None = None
    median_views: float | None = None
    median_follows_per_view: float | None = None
    outcomes: int = 0
    accepted: int = 0
    total: int = 0


class TelemetrySummary(BaseModel):
    profile_filter: str | None = None
    runs_scanned: int
    status_counts: list[TagCount]
    failure_modes: list[TagCount]
    terminal_runs: int
    terminal_passes: int
    terminal_pass_rate: float | None = None
    total_budget_usd: float
    total_trace_usd: float
    silent_cost_zero_runs: int
    silent_cost_zero_run_ids: list[str]
    undercounted_cost_calls: int
    undercounted_cost_run_ids: list[str]
    hook_performance: list[HookPerfRow] = Field(default_factory=list)
    format_outcome_stats: list[FormatOutcomeStats] = Field(default_factory=list)
