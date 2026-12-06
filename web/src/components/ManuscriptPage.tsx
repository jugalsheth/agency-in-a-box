"use client";

import { pieceTitle, whisperScore, type StudioPhase } from "@/lib/journey";
import type { MomentOut, RunDetail } from "@/lib/types";

interface ManuscriptPageProps {
  detail: RunDetail;
  phase: StudioPhase;
  moments: MomentOut[];
}

export function ManuscriptPage({ detail, phase, moments }: ManuscriptPageProps) {
  const attempts = detail.state.attempts;
  const draft =
    detail.final_draft ??
    detail.state.final_draft ??
    attempts[attempts.length - 1]?.text ??
    "";
  const title = pieceTitle(detail.state.raw_prompt);
  const score = whisperScore(attempts);
  const writing = phase === "gathering" || phase === "writing" || phase === "checking" || phase === "scoring";
  const showSkeleton = writing && !draft;

  return (
    <div className="manuscript-wrap">
      <article className="manuscript-page" aria-label="Manuscript">
        <div className="manuscript-kicker">
          {phase === "ready"
            ? "Ready for you"
            : phase === "kept"
              ? "Kept"
              : phase === "passed"
                ? "Passed on"
                : phase === "rethink"
                  ? "Needs a rethink"
                  : "In progress"}
        </div>
        <h2 className="manuscript-title">{title}</h2>
        {showSkeleton ? (
          <div className="manuscript-skeleton" aria-hidden>
            <div className="skeleton-line" style={{ width: "92%" }} />
            <div className="skeleton-line" style={{ width: "86%" }} />
            <div className="skeleton-line" style={{ width: "94%" }} />
            <div className="skeleton-line" style={{ width: "70%" }} />
            <div className="skeleton-line" style={{ width: "88%" }} />
            <div className="skeleton-line" style={{ width: "60%" }} />
          </div>
        ) : draft ? (
          <p className="manuscript-body" data-testid="draft-preview">
            {draft}
          </p>
        ) : (
          <p className="manuscript-body" style={{ color: "var(--color-ink-muted)" }}>
            The page is still empty — hang tight.
          </p>
        )}
        {moments.length > 0 ? (
          <div className="moment-chips" aria-label="Stories we drew from">
            {moments.slice(0, 6).map((m) => (
              <span key={m.id} className="moment-chip">
                {m.title}
              </span>
            ))}
          </div>
        ) : null}
      </article>
      {score && (phase === "ready" || phase === "kept" || phase === "scoring") ? (
        <p className="whisper-score" data-testid="judge-total">
          {score}
        </p>
      ) : null}
    </div>
  );
}
