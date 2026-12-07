import type {
  ConfigResponse,
  CreateRunRequest,
  CreateRunResponse,
  DemoResponse,
  HealthResponse,
  HumanFeedback,
  MemoryResponse,
  OnboardingSpecResponse,
  OutcomeCreateRequest,
  OutcomeRecord,
  PackView,
  ProfileInitRequest,
  ProfileInitResponse,
  ReviewRequest,
  RolePatch,
  RunDetail,
  RunSummary,
} from "./types";

export const API_URL: string =
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export class ApiError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function errorMessage(res: Response): Promise<string> {
  try {
    const body = (await res.json()) as { detail?: unknown };
    if (typeof body.detail === "string") return body.detail;
    if (body.detail !== undefined) return JSON.stringify(body.detail);
  } catch {
    // fall through to status text
  }
  return `${res.status} ${res.statusText}`.trim();
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}`, {
      ...init,
      headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
      cache: "no-store",
    });
  } catch (err) {
    const detail = err instanceof Error ? err.message : String(err);
    throw new ApiError(`Network error: ${detail}`, 0);
  }
  if (!res.ok) throw new ApiError(await errorMessage(res), res.status);
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

function qs(params: Record<string, string | null | undefined>): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v) sp.set(k, v);
  }
  const s = sp.toString();
  return s ? `?${s}` : "";
}

export function health(): Promise<HealthResponse> {
  return request<HealthResponse>("/health");
}

export function getConfig(profile: string): Promise<ConfigResponse> {
  return request<ConfigResponse>(`/config${qs({ profile })}`);
}

export function patchRoles(
  profile: string,
  roles: Record<string, RolePatch>,
): Promise<ConfigResponse> {
  return request<ConfigResponse>(`/config/roles${qs({ profile })}`, {
    method: "PATCH",
    body: JSON.stringify({ roles }),
  });
}

export function createRun(body: CreateRunRequest): Promise<CreateRunResponse> {
  return request<CreateRunResponse>("/runs", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function listRuns(): Promise<RunSummary[]> {
  return request<RunSummary[]>("/runs");
}

export function getRun(runId: string): Promise<RunDetail> {
  return request<RunDetail>(`/runs/${encodeURIComponent(runId)}`);
}

export function getPack(runId: string): Promise<PackView> {
  return request<PackView>(`/runs/${encodeURIComponent(runId)}/pack`);
}

export function exportPackUrl(runId: string, exclude: string[] = []): string {
  const sp = new URLSearchParams();
  for (const fmt of exclude) sp.append("exclude", fmt);
  const q = sp.toString();
  return `${API_URL}/runs/${encodeURIComponent(runId)}/pack/export${q ? `?${q}` : ""}`;
}

export function getOutcomes(runId: string): Promise<{ run_id: string; outcomes: OutcomeRecord[] }> {
  return request(`/runs/${encodeURIComponent(runId)}/outcomes`);
}

export function createOutcome(
  runId: string,
  body: OutcomeCreateRequest,
): Promise<{ run_id: string; outcomes: OutcomeRecord[] }> {
  return request(`/runs/${encodeURIComponent(runId)}/outcomes`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function deleteRun(runId: string): Promise<void> {
  return request<void>(`/runs/${encodeURIComponent(runId)}`, {
    method: "DELETE",
  });
}

export function reviewRun(
  runId: string,
  body: ReviewRequest,
): Promise<HumanFeedback> {
  return request<HumanFeedback>(`/runs/${encodeURIComponent(runId)}/review`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function getMemory(
  profile: string,
  asOf?: string | null,
): Promise<MemoryResponse> {
  return request<MemoryResponse>(
    `/memory/${encodeURIComponent(profile)}${qs({ as_of: asOf })}`,
  );
}

export function getOnboardingSpec(): Promise<OnboardingSpecResponse> {
  return request<OnboardingSpecResponse>("/onboarding/spec");
}

export function initProfile(
  body: ProfileInitRequest,
): Promise<ProfileInitResponse> {
  return request<ProfileInitResponse>("/profiles/init", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function runDemo(): Promise<DemoResponse> {
  return request<DemoResponse>("/demo", { method: "POST" });
}
