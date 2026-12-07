"use client";

import { SoftSheet } from "./SoftSheet";
import { CopyButton } from "./CopyButton";
import { surfaceLabel } from "@/lib/journey";
import type { HookPerfRow, PackView, RunDetail, RunSummary } from "@/lib/types";

export interface PackAcceptanceStats {
  acceptedPacks: number;
  totalPacks: number;
  costPerAccepted: number | null;
  bySurface: { format: string; ok: number; failed: number }[];
  hooks: HookPerfRow[];
}

interface InsightsSheetProps {
  open: boolean;
  onClose: () => void;
  detail: RunDetail | null;
  pack: PackView | null;
  runs: RunSummary[];
  packStats: PackAcceptanceStats | null;
  onNotify: (message: string) => void;
}

function diffLineClass(line: string): string {
  if (line.startsWith("+++") || line.startsWith("---") || line.startsWith("@@")) {
    return "diff-line-hunk";
  }
  if (line.startsWith("+")) return "diff-line-add";
  if (line.startsWith("-")) return "diff-line-del";
  return "";
}

export function InsightsSheet({
  open,
  onClose,
  detail,
  pack,
  runs,
  packStats,
  onNotify,
}: InsightsSheetProps) {
  const attempts = detail?.state.attempts ?? [];
  const latest = attempts.length > 0 ? attempts[attempts.length - 1] : null;
  const judge = latest?.gate.tier2 ?? null;
  const budget = detail?.state.budget;
  const draft =
    detail?.final_draft ?? detail?.state.final_draft ?? latest?.text ?? "";
  const accepted = runs.filter((r) => r.status === "APPROVED").length;
  const acceptanceRate =
    runs.length > 0 ? Math.round((accepted / runs.length) * 100) : null;

  return (
    <SoftSheet open={open} title="Insights" onClose={onClose}>
      {!detail ? (
        <p style={{ margin: 0, color: "var(--color-ink-muted)" }}>
          Open a piece to see quality notes, costs, and the revision trail.
        </p>
      ) : (
        <>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <span style={{ color: "var(--color-ink-muted)", fontSize: "var(--text-xs)" }}>
              Quiet QC — only when you ask
            </span>
            <CopyButton
              text={draft}
              label="Copy draft"
              ariaLabel="Copy draft"
              toastMessage="Copied draft"
              onNotify={onNotify}
            />
          </div>

          <div className="panel">
            <div className="section-label" style={{ marginBottom: 8 }}>
              Pack acceptance
            </div>
            <div className="mono panel-muted" style={{ display: "grid", gap: 4 }}>
              <span>
                Acceptance {acceptanceRate !== null ? `${acceptanceRate}%` : "—"}
                {" · "}
                {accepted}/{runs.length} kept
              </span>
              {packStats?.costPerAccepted !== null && packStats?.costPerAccepted !== undefined ? (
                <span>
                  ${packStats.costPerAccepted.toFixed(4)} per accepted pack
                  {packStats.acceptedPacks > 0
                    ? ` (${packStats.acceptedPacks} packs)`
                    : ""}
                </span>
              ) : (
                <span>Cost per accepted pack — awaiting pack cost data</span>
              )}
              {packStats?.bySurface.map((row) => (
                <span key={row.format}>
                  {surfaceLabel(row.format)}: {row.ok} ok
                  {row.failed ? ` · ${row.failed} failed` : ""}
                </span>
              ))}
            </div>
            {packStats?.hooks && packStats.hooks.length > 0 ? (
              <div style={{ marginTop: 12, display: "grid", gap: 4 }}>
                <div className="section-label">Hook performance</div>
                {packStats.hooks.slice(0, 8).map((h) => (
                  <span key={`${h.run_id}-${h.hook_text}`} className="mono panel-muted">
                    {surfaceLabel(h.surface)} · {h.hook_text.slice(0, 42)}
                    {h.hook_text.length > 42 ? "…" : ""} · {h.views} views ·{" "}
                    {h.follows_per_view.toFixed(4)} f/v
                  </span>
                ))}
              </div>
            ) : (
              <p className="panel-muted" style={{ margin: "8px 0 0", fontSize: "var(--text-xs)" }}>
                Log a published outcome on an approved pack to see hook performance.
              </p>
            )}
          </div>

          {pack ? (
            <div className="panel">
              <div className="section-label" style={{ marginBottom: 8 }}>
                This pack
              </div>
              <div className="mono panel-muted" style={{ display: "grid", gap: 4 }}>
                <span>
                  Status {pack.status} · ${pack.costs.total_usd.toFixed(4)}
                </span>
                {pack.costs.by_surface.map((line) => (
                  <span key={line}>{line}</span>
                ))}
              </div>
            </div>
          ) : null}

          <div className="panel">
            <div className="section-label" style={{ marginBottom: 8 }}>
              Draft diff
            </div>
            {detail.draft_diff.trim() ? (
              <pre
                className="mono"
                style={{ margin: 0, whiteSpace: "pre-wrap", wordBreak: "break-word", maxHeight: 220, overflow: "auto" }}
              >
                {detail.draft_diff.split("\n").map((line, i) => (
                  <span key={i} className={diffLineClass(line)} style={{ display: "block" }}>
                    {line || " "}
                  </span>
                ))}
              </pre>
            ) : (
              <p className="panel-muted" style={{ margin: 0 }}>
                No diff yet.
              </p>
            )}
          </div>

          <div className="panel">
            <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 8 }}>
              <span className="section-label">Score</span>
              {judge ? (
                <span className="mono">
                  {judge.total_score}/30
                  <span className="panel-muted"> · ship ≥ {judge.ship_threshold}</span>
                </span>
              ) : null}
            </div>
            {judge ? (
              <>
                <div
                  className={`judge-bar${judge.passed ? "" : " fail"}`}
                  role="meter"
                  aria-valuenow={judge.total_score}
                  aria-valuemin={0}
                  aria-valuemax={30}
                  style={{ marginBottom: 12 }}
                >
                  <span style={{ width: `${Math.min(100, (judge.total_score / 30) * 100)}%` }} />
                </div>
                <div style={{ display: "grid", gap: 8 }}>
                  {judge.dimensions.map((d) => (
                    <div key={d.dimension}>
                      <div style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
                        <span>{d.dimension.replace(/_/g, " ")}</span>
                        <span className="mono">{d.score}</span>
                      </div>
                      <p className="panel-muted" style={{ margin: "2px 0 0", fontSize: "var(--text-xs)" }}>
                        {d.rationale}
                      </p>
                    </div>
                  ))}
                </div>
                {judge.actionable_revisions.length > 0 ? (
                  <ul style={{ margin: "12px 0 0", paddingLeft: 18 }} className="panel-muted">
                    {judge.actionable_revisions.map((r) => (
                      <li key={r}>{r}</li>
                    ))}
                  </ul>
                ) : null}
              </>
            ) : (
              <p className="panel-muted" style={{ margin: 0 }}>
                Scoring hasn’t finished yet.
              </p>
            )}
          </div>

          {budget ? (
            <div className="panel">
              <div className="section-label" style={{ marginBottom: 8 }}>
                Effort
              </div>
              <div className="mono panel-muted" style={{ display: "grid", gap: 4 }}>
                <span>Rounds {budget.rounds_used}</span>
                <span>
                  Tokens in {budget.input_tokens} · out {budget.output_tokens}
                </span>
                <span>
                  ${budget.usd_spent.toFixed(4)} · {budget.elapsed_seconds.toFixed(1)}s
                </span>
              </div>
            </div>
          ) : null}

          <div className="panel">
            <div className="section-label" style={{ marginBottom: 8 }}>
              Trace
            </div>
            {detail.trace.length === 0 ? (
              <p className="panel-muted" style={{ margin: 0 }}>
                No steps yet.
              </p>
            ) : (
              <div style={{ display: "grid", gap: 6, maxHeight: 200, overflow: "auto" }}>
                {detail.trace.map((t, i) => (
                  <div key={`${t.timestamp}-${i}`} className="mono" style={{ fontSize: "var(--text-xs)" }}>
                    <span className={t.ok ? "" : "diff-line-del"}>
                      {t.step} · {t.role}
                    </span>
                    <span className="panel-muted">
                      {" "}
                      · {t.latency_ms}ms · ${t.usd_cost.toFixed(4)}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </>
      )}
    </SoftSheet>
  );
}
