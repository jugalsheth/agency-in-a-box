"use client";

import { useMemo, useState } from "react";
import { pieceTitle, pipelineStage } from "@/lib/journey";
import { isInFlight } from "@/lib/types";
import type { RunSummary } from "@/lib/types";

interface PastPiecesRailProps {
  runs: RunSummary[];
  selectedRunId: string | null;
  profileFilter: string;
  profiles: string[];
  onSelect: (runId: string) => void;
  onNewPiece: () => void;
  onRequestRemove: (run: RunSummary) => void;
  onProfileFilter: (profile: string) => void;
}

function formatWhen(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

export function PastPiecesRail({
  runs,
  selectedRunId,
  profileFilter,
  profiles,
  onSelect,
  onNewPiece,
  onRequestRemove,
  onProfileFilter,
}: PastPiecesRailProps) {
  const [stageFilter, setStageFilter] = useState<string>("all");

  const filtered = useMemo(() => {
    return runs.filter((run) => {
      if (profileFilter !== "all" && run.profile !== profileFilter) return false;
      if (stageFilter !== "all" && pipelineStage(run) !== stageFilter) return false;
      return true;
    });
  }, [runs, profileFilter, stageFilter]);

  const stages = [
    "all",
    "Drafting",
    "Gated",
    "Approved",
    "Exported",
    "Published-logged",
    "Stopped",
  ];

  return (
    <aside className="past-rail" aria-label="Content queue">
      <div className="past-rail-label">Queue</div>
      <button type="button" className="btn btn-soft btn-sm" onClick={onNewPiece}>
        + New piece
      </button>

      <label className="past-filter">
        <span className="section-label">Profile</span>
        <select
          className="field-input"
          aria-label="Filter by profile"
          value={profileFilter}
          onChange={(e) => onProfileFilter(e.target.value)}
        >
          <option value="all">All profiles</option>
          {profiles.map((p) => (
            <option key={p} value={p}>
              {p}
            </option>
          ))}
        </select>
      </label>

      <label className="past-filter">
        <span className="section-label">Stage</span>
        <select
          className="field-input"
          aria-label="Filter by pipeline stage"
          value={stageFilter}
          onChange={(e) => setStageFilter(e.target.value)}
        >
          {stages.map((s) => (
            <option key={s} value={s}>
              {s === "all" ? "All stages" : s}
            </option>
          ))}
        </select>
      </label>

      <div style={{ display: "grid", gap: 4 }}>
        {filtered.length === 0 ? (
          <p style={{ margin: 0, color: "var(--color-ink-faint)", fontSize: "var(--text-xs)" }}>
            Nothing in this queue yet.
          </p>
        ) : (
          filtered.map((run) => {
            const stage = pipelineStage(run);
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
                  aria-current={selected ? "true" : undefined}
                  onClick={() => onSelect(run.run_id)}
                >
                  <span className="past-piece-title">{pieceTitle(run.raw_prompt)}</span>
                  <span className="past-piece-meta">
                    {stage} · {run.profile} · {formatWhen(run.updated_at)}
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
