"use client";

import { useEffect, useMemo, useState } from "react";
import { ApiError, createOutcome, exportPackUrl, getOutcomes, getPack } from "@/lib/api";
import { surfaceLabel } from "@/lib/journey";
import type { OutcomeRecord, PackView, RunDetail, SurfaceView } from "@/lib/types";
import { CopyButton } from "./CopyButton";

interface PackSurfacesProps {
  detail: RunDetail;
  onNotify: (message: string) => void;
}

function hashState(
  surface: SurfaceView,
  approved: Record<string, string> | null,
): "unreviewed" | "match" | "mismatch" | "failed" {
  if (surface.status === "failed") return "failed";
  if (!approved) return "unreviewed";
  const expected = approved[surface.format];
  if (!expected) return "unreviewed";
  return expected === surface.sha256 ? "match" : "mismatch";
}

function hashLabel(state: ReturnType<typeof hashState>): string {
  switch (state) {
    case "match":
      return "Hash verified";
    case "mismatch":
      return "Hash mismatch";
    case "failed":
      return "Failed";
    default:
      return "Awaiting approval";
  }
}

export function PackSurfaces({ detail, onNotify }: PackSurfacesProps) {
  const [pack, setPack] = useState<PackView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [active, setActive] = useState<string | null>(null);
  const [excluded, setExcluded] = useState<string[]>([]);
  const [exporting, setExporting] = useState(false);
  const [outcomes, setOutcomes] = useState<OutcomeRecord[]>([]);
  const [outcomeUrl, setOutcomeUrl] = useState("");
  const [outcomeViews, setOutcomeViews] = useState("");
  const [outcomeFollows, setOutcomeFollows] = useState("");
  const [savingOutcome, setSavingOutcome] = useState(false);

  const runId = detail.state.run_id;
  const status = detail.state.status;
  const version = `${runId}:${status}:${detail.state.updated_at}`;

  useEffect(() => {
    let cancelled = false;
    getPack(runId)
      .then((p) => {
        if (cancelled) return;
        setPack(p);
        setError(null);
        setActive((prev) => prev ?? p.surfaces[0]?.format ?? null);
        setExcluded(
          p.surfaces.filter((s) => s.status === "failed").map((s) => s.format),
        );
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        if (err instanceof ApiError && err.status === 404) {
          setPack(null);
          setError(null);
          return;
        }
        setPack(null);
        setError(err instanceof Error ? err.message : String(err));
      });
    getOutcomes(runId)
      .then((res) => {
        if (!cancelled) setOutcomes(res.outcomes);
      })
      .catch(() => {
        if (!cancelled) setOutcomes([]);
      });
    return () => {
      cancelled = true;
    };
  }, [runId, version]);

  const approvedHashes = useMemo(() => {
    const items = detail.approval?.surface_hashes;
    if (!items || items.length === 0) return null;
    const map: Record<string, string> = {};
    for (const item of items) map[item.format] = item.sha256;
    return map;
  }, [detail.approval]);

  if (error) {
    return <div className="soft-banner fail">{error}</div>;
  }
  if (!pack) return null;

  const current = pack.surfaces.find((s) => s.format === active) ?? pack.surfaces[0];
  const canExport =
    status === "APPROVED" || status === "PASSED_GATE" || Boolean(detail.feedback);

  const toggleExclude = (fmt: string): void => {
    setExcluded((prev) =>
      prev.includes(fmt) ? prev.filter((f) => f !== fmt) : [...prev, fmt],
    );
  };

  const doExport = async (): Promise<void> => {
    setExporting(true);
    try {
      const url = exportPackUrl(runId, excluded);
      const res = await fetch(url, { cache: "no-store" });
      if (!res.ok) throw new Error(`Export failed (${res.status})`);
      const blob = await res.blob();
      const href = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = href;
      a.download = `${pack.pack_id}.zip`;
      a.click();
      URL.revokeObjectURL(href);
      onNotify("Pack exported");
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "Export failed");
    } finally {
      setExporting(false);
    }
  };

  const saveOutcome = async (): Promise<void> => {
    if (!current) return;
    setSavingOutcome(true);
    try {
      const views = outcomeViews.trim() ? Number(outcomeViews) : null;
      const follows = outcomeFollows.trim() ? Number(outcomeFollows) : null;
      const metrics =
        views !== null || follows !== null
          ? [
              {
                day_offset: 7 as const,
                views: Number.isFinite(views) ? views : null,
                follows_gained: Number.isFinite(follows) ? follows : null,
              },
            ]
          : [];
      const res = await createOutcome(runId, {
        surface: current.format,
        published_url: outcomeUrl.trim() || null,
        metrics,
        profile: detail.state.profile,
      });
      setOutcomes(res.outcomes);
      setOutcomeUrl("");
      setOutcomeViews("");
      setOutcomeFollows("");
      onNotify("Outcome logged");
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "Outcome save failed");
    } finally {
      setSavingOutcome(false);
    }
  };

  return (
    <section className="pack-surfaces fade-in" aria-label="Content pack">
      <div className="pack-surfaces-head">
        <div>
          <div className="section-label">Content pack</div>
          <p className="pack-surfaces-meta">
            {pack.status}
            {pack.costs.total_usd > 0
              ? ` · $${pack.costs.total_usd.toFixed(4)}`
              : ""}
            {detail.exported ? " · Exported" : ""}
          </p>
        </div>
        {canExport ? (
          <button
            type="button"
            className="btn btn-soft btn-sm"
            disabled={exporting}
            onClick={doExport}
          >
            {exporting ? <span className="spinner" aria-hidden /> : null}
            Export zip
          </button>
        ) : null}
      </div>

      <div className="pack-tabs" role="tablist" aria-label="Surfaces">
        {pack.surfaces.map((s) => {
          const state = hashState(s, approvedHashes);
          return (
            <button
              key={s.format}
              type="button"
              role="tab"
              className="pack-tab"
              aria-selected={current?.format === s.format}
              data-failed={s.status === "failed"}
              onClick={() => setActive(s.format)}
            >
              <span>{surfaceLabel(s.format)}</span>
              {s.status === "failed" ? (
                <span className="pack-tab-badge">Failed</span>
              ) : state === "match" ? (
                <span className="pack-tab-badge ok">✓</span>
              ) : null}
            </button>
          );
        })}
      </div>

      {current ? (
        <article className="pack-card" aria-label={surfaceLabel(current.format)}>
          <div className="pack-card-meta">
            <span>
              {current.word_count} words
              {current.sha256 ? ` · ${current.sha256.slice(0, 8)}…` : ""}
            </span>
            <span data-hash={hashState(current, approvedHashes)}>
              {hashLabel(hashState(current, approvedHashes))}
            </span>
          </div>
          {current.status === "failed" ? (
            <div className="soft-banner fail">
              {current.error ?? "This surface failed gate or claim checks."}
            </div>
          ) : null}
          <pre className="pack-card-body">{current.text || "—"}</pre>
          <div className="pack-card-actions">
            <CopyButton
              text={current.text}
              label="Copy"
              ariaLabel={`Copy ${surfaceLabel(current.format)}`}
              toastMessage="Copied"
              onNotify={onNotify}
              disabled={current.status === "failed" || !current.text}
            />
            {current.status === "failed" || canExport ? (
              <label className="pack-exclude">
                <input
                  type="checkbox"
                  checked={excluded.includes(current.format)}
                  onChange={() => toggleExclude(current.format)}
                />
                Exclude from export
              </label>
            ) : null}
          </div>
        </article>
      ) : null}

      {pack.costs.by_surface.length > 0 ? (
        <p className="pack-surfaces-meta" style={{ margin: 0 }}>
          {pack.costs.by_surface.join(" · ")}
        </p>
      ) : null}

      {status === "APPROVED" || detail.feedback ? (
        <div className="pack-outcome-form">
          <div className="section-label">Log published outcome</div>
          <p className="pack-surfaces-meta">
            Manual only — no publishing APIs. Records URL + optional day-7 metrics
            for {current ? surfaceLabel(current.format) : "this surface"}.
          </p>
          <div className="compose-url-list">
            <input
              className="field-input"
              type="url"
              aria-label="Published URL"
              placeholder="https://…"
              value={outcomeUrl}
              onChange={(e) => setOutcomeUrl(e.target.value)}
            />
            <div className="compose-url-row">
              <input
                className="field-input"
                inputMode="numeric"
                aria-label="Day-7 views"
                placeholder="Views (day 7)"
                value={outcomeViews}
                onChange={(e) => setOutcomeViews(e.target.value)}
              />
              <input
                className="field-input"
                inputMode="numeric"
                aria-label="Day-7 follows gained"
                placeholder="Follows gained"
                value={outcomeFollows}
                onChange={(e) => setOutcomeFollows(e.target.value)}
              />
            </div>
          </div>
          <button
            type="button"
            className="btn btn-soft btn-sm"
            disabled={savingOutcome || !current}
            onClick={saveOutcome}
          >
            {savingOutcome ? <span className="spinner" aria-hidden /> : null}
            Save outcome
          </button>
          {outcomes.length > 0 ? (
            <ul className="pack-outcome-list">
              {outcomes.map((o) => (
                <li key={`${o.surface}-${o.published_at}`}>
                  {surfaceLabel(o.surface)} · {o.published_at}
                  {o.published_url ? ` · ${o.published_url}` : ""}
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
