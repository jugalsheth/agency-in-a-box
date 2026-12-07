export type RunStatus =
  | "INIT"
  | "CURATED"
  | "DRAFTING"
  | "GATED"
  | "PASSED_GATE"
  | "FAILED_MAX_ROUNDS"
  | "FAILED_CIRCUIT_BREAKER"
  | "FAILED_BUDGET"
  | "FAILED_DUPLICATE_TOPIC"
  | "FAILED_INTERNAL"
  | "APPROVED"
  | "REJECTED";

export const IN_FLIGHT_STATUSES: ReadonlySet<string> = new Set([
  "INIT",
  "CURATED",
  "DRAFTING",
  "GATED",
]);

export function isInFlight(status: string): boolean {
  return IN_FLIGHT_STATUSES.has(status);
}

export function isFailed(status: string): boolean {
  return status.startsWith("FAILED_");
}

export type ReasoningEffort = "minimal" | "low" | "medium" | "high";

export interface RoleConfig {
  model: string;
  fallback_model: string;
  reasoning_effort: ReasoningEffort;
  temperature: number;
  max_tokens: number;
}

export interface Budgets {
  max_rounds: number;
  max_usd_per_run: number;
  max_call_seconds: number;
  max_run_seconds: number;
  max_input_tokens_per_run: number;
  max_output_tokens_per_run: number;
}

export interface ConfigResponse {
  profile: string;
  roles: Record<string, RoleConfig>;
  budgets: Budgets;
  profiles: string[];
  formats_enabled: string[];
}

export interface RolePatch {
  model?: string;
  reasoning_effort?: ReasoningEffort;
}

export interface HealthResponse {
  ok: boolean;
}

export interface RunSummary {
  run_id: string;
  status: RunStatus;
  profile: string;
  created_at: string;
  updated_at: string;
  raw_prompt: string;
  termination_reason: string | null;
  exported?: boolean;
  published_logged?: boolean;
}

export type QualityTier = "standard" | "premium";

export interface CreateRunRequest {
  prompt: string;
  profile: string;
  force: boolean;
  as_of: string | null;
  urls?: string[];
  text_sources?: string[];
  build_pack?: boolean;
  formats?: string[];
  quality?: QualityTier;
}

export interface CreateRunResponse {
  run_id: string;
  status: RunStatus;
}

export interface JudgeDimensionScore {
  dimension: string;
  score: number;
  floor: number;
  passed_floor: boolean;
  rationale: string;
}

export interface JudgeVerdict {
  passed: boolean;
  total_score: number;
  ship_threshold: number;
  dimensions: JudgeDimensionScore[];
  actionable_revisions: string[];
  summary: string;
}

export interface Tier0Violation {
  rule_id: string;
  message: string;
  excerpt: string;
}

export interface GateSummary {
  round_num: number;
  tier0: { passed: boolean; word_count: number; violations: Tier0Violation[] };
  tier1: { passed: boolean } | null;
  tier2: JudgeVerdict | null;
  passed: boolean;
}

export interface DraftAttempt {
  round_num: number;
  text: string;
  gate: GateSummary;
}

export interface BudgetState {
  rounds_used: number;
  input_tokens: number;
  cached_tokens: number;
  thinking_tokens: number;
  output_tokens: number;
  usd_spent: number;
  elapsed_seconds: number;
}

export interface RunState {
  run_id: string;
  profile: string;
  status: RunStatus;
  created_at: string;
  updated_at: string;
  raw_prompt: string;
  attempts: DraftAttempt[];
  final_draft: string | null;
  budget: BudgetState;
  termination_reason: string | null;
}

export interface TraceRecord {
  timestamp: string;
  run_id: string;
  step: string;
  role: string;
  model: string;
  reasoning_effort: string;
  input_tokens: number;
  cached_tokens: number;
  thinking_tokens: number;
  output_tokens: number;
  usd_cost: number;
  latency_ms: number;
  ok: boolean;
  error: string | null;
}

export interface HumanFeedback {
  run_id: string;
  verdict: "approved" | "approved_with_edits" | "rejected";
  failure_tags: string[];
  rationale: string;
  unified_diff: string;
  reviewed_at: string;
}

export interface SurfaceHashItem {
  format: string;
  path: string;
  sha256: string;
}

export interface ApprovalManifest {
  run_id: string;
  normalized_sha256: string;
  rule_commit_sha: string;
  approved_at: string;
  approved_text: string;
  surface_hashes: SurfaceHashItem[];
}

export interface RunDetail {
  state: RunState;
  trace: TraceRecord[];
  feedback: HumanFeedback | null;
  draft_diff: string;
  final_draft: string | null;
  approval?: ApprovalManifest | null;
  exported?: boolean;
}

export interface PackCosts {
  total_usd: number;
  by_surface: string[];
  notes: string;
}

export interface SurfaceView {
  format: string;
  path: string;
  sha256: string;
  word_count: number;
  status: "ok" | "failed";
  error: string | null;
  text: string;
}

export interface PackView {
  pack_id: string;
  run_id: string;
  profile: string;
  surfaces: SurfaceView[];
  costs: PackCosts;
  status: "complete" | "partial" | "failed";
  primary_format: string;
}

export interface MetricSnapshot {
  day_offset: 1 | 7 | 14;
  views?: number | null;
  likes?: number | null;
  comments?: number | null;
  shares?: number | null;
  saves?: number | null;
  follows_gained?: number | null;
}

export interface OutcomeRecord {
  pack_id: string;
  surface: string;
  published_at: string;
  published_url: string | null;
  metrics: MetricSnapshot[];
  hook_text: string | null;
}

export interface OutcomeCreateRequest {
  surface: string;
  published_url?: string | null;
  published_at?: string | null;
  hook_text?: string | null;
  metrics?: MetricSnapshot[];
  profile?: string;
}

export interface HookPerfRow {
  hook_text: string;
  surface: string;
  views: number;
  follows_gained: number;
  follows_per_view: number;
  run_id: string;
  pack_id: string;
}

export type ReviewAction = "approve" | "edit" | "reject";

export interface ReviewRequest {
  action: ReviewAction;
  rationale: string;
  edited_text?: string | null;
  failure_tags?: string[] | null;
}

export interface MomentOut {
  id: string;
  title: string;
  summary: string;
  tags: string[];
  banked_at: string;
  last_used_at: string | null;
  cooldown_days: number;
  use_count: number;
  status: string;
}

export interface TopicOut {
  id: string;
  topic: string;
  keywords: string[];
  covered_at: string;
  run_id: string;
  days_ago: number;
  window_status: string;
}

export interface MemoryResponse {
  profile: string;
  as_of: string;
  moments: MomentOut[];
  topics: TopicOut[];
}

export type ToneStyle = "calm_practical" | "direct_punchy" | "warm_storyteller";

export interface OnboardingFieldSpec {
  name: string;
  label: string;
  kind: "text" | "textarea" | "number" | "select" | "string_list";
  required: boolean;
  options: string[];
}

export interface OnboardingReadiness {
  gemini_configured: boolean;
  groq_or_openrouter_configured: boolean;
  private_dir_set: boolean;
  private_dir_ok: boolean;
  private_dir_path: string | null;
  existing_profiles: string[];
  sample_ready: boolean;
  suggested_next_step:
    | "set_api_keys"
    | "set_private_dir"
    | "create_profile"
    | "run_sample"
    | "ready";
}

export interface ProfileSpecDefaults {
  slug: string;
  display_name: string;
  persona_summary: string;
  audience: string;
  tone_style: ToneStyle;
  word_min: number;
  word_max: number;
  judge_threshold: number;
  banned_phrases: string[];
  overwrite: boolean;
}

export interface OnboardingSpecResponse {
  fields: OnboardingFieldSpec[];
  tone_presets: Record<string, string>;
  defaults: ProfileSpecDefaults;
  readiness: OnboardingReadiness;
}

export interface ProfileInitRequest {
  slug: string;
  display_name: string;
  persona_summary: string;
  audience: string;
  tone_style: ToneStyle;
  word_min?: number;
  word_max?: number;
  banned_phrases?: string[];
  overwrite?: boolean;
  exemplar_texts?: string[];
  draft_lists?: boolean;
}

export interface ProfileInitResponse {
  slug: string;
  path: string;
  profiles: string[];
}

export interface DemoResponse {
  banner: string;
  run_id: string;
  status: string;
  budget_usd: number;
  trace_usd: number;
  pack_id: string | null;
  pack_status: string | null;
  surfaces: string[];
  export_zip: string | null;
}
