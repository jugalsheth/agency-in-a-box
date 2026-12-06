"use client";

import { pieceTitle, studioPhase, journeyLiveLabel } from "@/lib/journey";
import { isInFlight } from "@/lib/types";
import type { RunSummary } from "@/lib/types";

interface PastPiecesRailProps {
  runs: RunSummary[];
  selectedRunId: string | null;
  onSelect: (runId: string) => void;
  onNewPiece: () => void;
  onRequestRemove: (run: RunSummary) => void;
}

function formatWhen(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

export function PastPiecesRail({
  runs,
  selectedRunId,
  onSelect,
  onNewPiece,
  onRequestRemove,
}: PastPiecesRailProps) {
  return (
    <aside className="past-rail" aria-label="Past pieces">
      <div className="past-rail-label">Past pieces</div>
      <button type="button" className="btn btn-soft btn-sm" onClick={onNewPiece}>
        + New piece
      </button>
      <div style={{ display: "grid", gap: 4 }}>
        {runs.length === 0 ? (
          <p style={{ margin: 0, color: "var(--color-ink-faint)", fontSize: "var(--text-xs)" }}>
            Nothing yet — start your first piece.
          </p>
        ) : (
          runs.map((run) => {
            const phase = studioPhase(run.status);
            const selected = selectedRunId === run.run_id;
            const canRemove = !isInFlight(run.status);
            return (
              <div
                key={run.run_id}
                className="past-piece-row"
                data-selected={selected}
              >
                <button
                  type="button"
                  className="past-piece"
                  aria-selected={selected}
                  onClick={() => onSelect(run.run_id)}
                >
                  <span className="past-piece-title">{pieceTitle(run.raw_prompt)}</span>
                  <span className="past-piece-meta">
                    {journeyLiveLabel(phase)} · {formatWhen(run.updated_at)}
                  </span>
                </button>
                {canRemove ? (
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm past-piece-remove"
                    aria-label={`Remove ${pieceTitle(run.raw_prompt)}`}
                    title="Remove piece"
                    onClick={() => onRequestRemove(run)}
                  >
                    Remove
                  </button>
                ) : null}
              </div>
            );
          })
        )}
      </div>
    </aside>
  );
}
