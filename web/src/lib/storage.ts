/**
 * Cockpit prefs persisted in localStorage (non-secret, no run payloads).
 * Keeps NEXT_PUBLIC_API_URL default alongside storage so both modules agree.
 */
export const API_URL_DEFAULT: string =
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export const PREFS_KEY = "agency-cockpit-prefs";

export type ActiveTab = "studio" | "memory";

export interface CockpitPrefs {
  v: 2;
  profile: string;
  force: boolean;
  as_of: string | null;
  activeTab: ActiveTab;
  onboardingDismissed: boolean;
}

export const DEFAULT_PREFS: CockpitPrefs = {
  v: 2,
  profile: "sample",
  force: false,
  as_of: null,
  activeTab: "studio",
  onboardingDismissed: false,
};

const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

function parsePrefs(raw: string | null): CockpitPrefs {
  if (!raw) return DEFAULT_PREFS;
  try {
    const p = JSON.parse(raw) as {
      v?: number;
      profile?: string;
      force?: boolean;
      as_of?: string | null;
      activeTab?: ActiveTab;
      onboardingDismissed?: boolean;
    };
    if (p.v !== 1 && p.v !== 2) return DEFAULT_PREFS;
    return {
      v: 2,
      profile:
        typeof p.profile === "string" && /^[A-Za-z0-9_-]+$/.test(p.profile)
          ? p.profile
          : DEFAULT_PREFS.profile,
      force: p.force === true,
      as_of:
        typeof p.as_of === "string" && ISO_DATE_RE.test(p.as_of)
          ? p.as_of
          : null,
      activeTab: p.activeTab === "memory" ? "memory" : "studio",
      onboardingDismissed: p.onboardingDismissed === true,
    };
  } catch {
    return DEFAULT_PREFS;
  }
}

export function loadPrefs(): CockpitPrefs {
  if (typeof window === "undefined") return DEFAULT_PREFS;
  try {
    return parsePrefs(window.localStorage.getItem(PREFS_KEY));
  } catch {
    return DEFAULT_PREFS;
  }
}

export function savePrefs(prefs: CockpitPrefs): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(PREFS_KEY, JSON.stringify(prefs));
  } catch {
    // storage unavailable or full — prefs are best-effort
  }
}
