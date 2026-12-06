import type { DraftAttempt, RunStatus } from "./types";

export const JOURNEY_STEPS = [
  "Gathering",
  "Writing",
  "Checking",
  "Scoring",
  "Ready",
] as const;

export type JourneyStep = (typeof JOURNEY_STEPS)[number];

export type StudioPhase =
  | "idle"
  | "gathering"
  | "writing"
  | "checking"
  | "scoring"
  | "ready"
  | "rethink"
  | "kept"
  | "passed";

export function pieceTitle(prompt: string, fallback = "Untitled piece"): string {
  const line = prompt.trim().split(/\n/)[0]?.trim() ?? "";
  if (!line) return fallback;
  return line.length > 72 ? `${line.slice(0, 69)}…` : line;
}

export function plainFailureReason(reason: string | null): string {
  if (!reason) return "Something didn’t land. Try a sharper brief or tweak settings.";
  const r = reason.toLowerCase();
  if (r.includes("duplicate") || r.includes("topic")) {
    return "This topic was covered too recently. Pick a fresh angle or force a rerun in Settings.";
  }
  if (r.includes("budget") || r.includes("usd") || r.includes("token")) {
    return "We hit a budget limit before the draft was ready.";
  }
  if (r.includes("circuit") || r.includes("round")) {
    return "We tried a few rounds and still weren’t happy with the draft.";
  }
  if (r.includes("internal") || r.includes("exception") || r.includes("error")) {
    return "The studio hit an internal snag. Try again in a moment.";
  }
  return reason.length > 160 ? `${reason.slice(0, 157)}…` : reason;
}

/** Map wire status + latest attempt into poetic stage phase. */
export function studioPhase(
  status: RunStatus | null | undefined,
  attempts: DraftAttempt[] = [],
): StudioPhase {
  if (!status) return "idle";
  if (status === "APPROVED") return "kept";
  if (status === "REJECTED") return "passed";
  if (status.startsWith("FAILED_")) return "rethink";
  if (status === "PASSED_GATE") return "ready";
  if (status === "INIT" || status === "CURATED") return "gathering";
  if (status === "DRAFTING") return "writing";
  if (status === "GATED") {
    const latest = attempts[attempts.length - 1];
    if (latest?.gate.tier2) return "scoring";
    return "checking";
  }
  return "idle";
}

export function journeyActiveIndex(phase: StudioPhase): number {
  switch (phase) {
    case "gathering":
      return 0;
    case "writing":
      return 1;
    case "checking":
      return 2;
    case "scoring":
      return 3;
    case "ready":
    case "kept":
    case "passed":
      return 4;
    case "rethink":
      return 3;
    default:
      return -1;
  }
}

export function journeyLiveLabel(phase: StudioPhase): string {
  switch (phase) {
    case "gathering":
      return "Gathering";
    case "writing":
      return "Writing";
    case "checking":
      return "Checking";
    case "scoring":
      return "Scoring";
    case "ready":
      return "Ready for you";
    case "rethink":
      return "Needs a rethink";
    case "kept":
      return "Kept";
    case "passed":
      return "Passed on";
    default:
      return "Ready when you are";
  }
}

export function whisperScore(attempts: DraftAttempt[]): string | null {
  const latest = attempts[attempts.length - 1];
  const judge = latest?.gate.tier2;
  if (!judge) return null;
  const tone =
    judge.passed || judge.total_score >= judge.ship_threshold
      ? "Looks strong"
      : judge.total_score >= judge.ship_threshold - 3
        ? "Almost there"
        : "Needs polish";
  return `${tone} · ${judge.total_score}/30`;
}
