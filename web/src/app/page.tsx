"use client";

import { startTransition, useCallback, useEffect, useMemo, useState } from "react";
import { ComposeRitual } from "@/components/ComposeRitual";
import {
  InsightsSheet,
  type PackAcceptanceStats,
} from "@/components/InsightsSheet";
import { JourneyRail } from "@/components/JourneyRail";
import { ManuscriptPage } from "@/components/ManuscriptPage";
import { MemoryGallery } from "@/components/MemoryGallery";
import { OnboardingModal } from "@/components/OnboardingModal";
import { PackSurfaces } from "@/components/PackSurfaces";
import { PastPiecesRail } from "@/components/PastPiecesRail";
import { RemovePieceConfirm } from "@/components/RemovePieceConfirm";
import { ReviewActions } from "@/components/ReviewActions";
import { SettingsSheet } from "@/components/SettingsSheet";
import { StudioChrome } from "@/components/StudioChrome";
import {
  ApiError,
  createRun,
  deleteRun,
  getConfig,
  getMemory,
  getOutcomes,
  getPack,
  listRuns,
} from "@/lib/api";
import { useHealth, useRunPolling, useToast } from "@/lib/hooks";
import { plainFailureReason, studioPhase } from "@/lib/journey";
import { DEFAULT_PREFS, loadPrefs, savePrefs } from "@/lib/storage";
import type { CockpitPrefs } from "@/lib/storage";
import { isInFlight } from "@/lib/types";
import type {
  HookPerfRow,
  MomentOut,
  PackView,
  QualityTier,
  RunSummary,
} from "@/lib/types";

const PERSIST_DEBOUNCE_MS = 300;
const DEFAULT_FORMATS = [
  "walking_reel",
  "talking_head",
  "linkedin_post",
  "linkedin_carousel",
  "newsletter_item",
];

export default function Home() {
  const [prefs, setPrefs] = useState<CockpitPrefs>(DEFAULT_PREFS);
  const [hydrated, setHydrated] = useState(false);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [composing, setComposing] = useState(true);
  const [brief, setBrief] = useState("");
  const [urls, setUrls] = useState<string[]>([]);
  const [formats, setFormats] = useState<string[]>(DEFAULT_FORMATS);
  const [availableFormats, setAvailableFormats] = useState<string[]>(DEFAULT_FORMATS);
  const [quality, setQuality] = useState<QualityTier>("standard");
  const [profiles, setProfiles] = useState<string[]>(["sample"]);
  const [queueProfile, setQueueProfile] = useState<string>("all");
  const [launching, setLaunching] = useState(false);
  const [launchError, setLaunchError] = useState<string | null>(null);
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [listError, setListError] = useState<string | null>(null);
  const [reloadTick, setReloadTick] = useState(0);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [insightsOpen, setInsightsOpen] = useState(false);
  const [onboardingOpen, setOnboardingOpen] = useState(false);
  const [moments, setMoments] = useState<MomentOut[]>([]);
  const [pendingRemove, setPendingRemove] = useState<RunSummary | null>(null);
  const [removing, setRemoving] = useState(false);
  const [removeError, setRemoveError] = useState<string | null>(null);
  const [insightPack, setInsightPack] = useState<PackView | null>(null);
  const [packStats, setPackStats] = useState<PackAcceptanceStats | null>(null);

  const health = useHealth();
  const { message: toast, notify } = useToast();
  const { detail, error: pollError, refresh } = useRunPolling(selectedRunId);

  useEffect(() => {
    // One-time client-only hydration; SSR renders defaults to avoid mismatch.
    const loaded = loadPrefs();
    startTransition(() => {
      setPrefs(loaded);
      setHydrated(true);
      if (!loaded.onboardingDismissed) {
        setOnboardingOpen(true);
      }
    });
  }, []);

  useEffect(() => {
    if (!hydrated) return;
    const id = setTimeout(() => savePrefs(prefs), PERSIST_DEBOUNCE_MS);
    return () => clearTimeout(id);
  }, [prefs, hydrated]);

  const updatePrefs = useCallback((patch: Partial<CockpitPrefs>) => {
    setPrefs((prev) => ({ ...prev, ...patch }));
  }, []);

  const unreachable = health === "bad";
  const listVersion = detail
    ? `${detail.state.run_id}:${detail.state.status}:${detail.state.updated_at}:${detail.exported ? "1" : "0"}`
    : "";

  useEffect(() => {
    let cancelled = false;
    getConfig(prefs.profile)
      .then((cfg) => {
        if (cancelled) return;
        const enabled =
          cfg.formats_enabled?.length > 0 ? cfg.formats_enabled : DEFAULT_FORMATS;
        setAvailableFormats(enabled);
        setFormats((prev) => {
          const kept = prev.filter((f) => enabled.includes(f));
          return kept.length > 0 ? kept : enabled;
        });
        setProfiles(cfg.profiles.length > 0 ? cfg.profiles : ["sample"]);
      })
      .catch(() => {
        if (!cancelled) setAvailableFormats(DEFAULT_FORMATS);
      });
    return () => {
      cancelled = true;
    };
  }, [prefs.profile, unreachable]);

  useEffect(() => {
    let cancelled = false;
    listRuns()
      .then((rows) => {
        if (cancelled) return;
        setRuns(rows);
        setListError(null);
      })
      .catch((err: unknown) => {
        if (!cancelled) setListError(err instanceof Error ? err.message : String(err));
      });
    return () => {
      cancelled = true;
    };
  }, [listVersion, reloadTick, unreachable]);

  useEffect(() => {
    let cancelled = false;
    getMemory(prefs.profile, prefs.as_of)
      .then((mem) => {
        if (!cancelled) setMoments(mem.moments.filter((m) => m.status === "AVAILABLE"));
      })
      .catch(() => {
        if (!cancelled) setMoments([]);
      });
    return () => {
      cancelled = true;
    };
  }, [prefs.profile, prefs.as_of, listVersion, reloadTick]);

  useEffect(() => {
    if (!insightsOpen || !selectedRunId) return;
    let cancelled = false;
    getPack(selectedRunId)
      .then((p) => {
        if (!cancelled) setInsightPack(p);
      })
      .catch(() => {
        if (!cancelled) setInsightPack(null);
      });
    return () => {
      cancelled = true;
    };
  }, [insightsOpen, selectedRunId, listVersion]);

  useEffect(() => {
    if (!insightsOpen) return;
    const approved = runs.filter((r) => r.status === "APPROVED").slice(0, 12);
    let cancelled = false;
    const apply = (stats: PackAcceptanceStats): void => {
      if (!cancelled) setPackStats(stats);
    };
    if (approved.length === 0) {
      queueMicrotask(() =>
        apply({
          acceptedPacks: 0,
          totalPacks: 0,
          costPerAccepted: null,
          bySurface: [],
          hooks: [],
        }),
      );
      return () => {
        cancelled = true;
      };
    }
    Promise.all(
      approved.map(async (r) => {
        const [pack, outcomes] = await Promise.all([
          getPack(r.run_id).catch(() => null),
          getOutcomes(r.run_id).catch(() => ({ outcomes: [] })),
        ]);
        return { pack, outcomes: outcomes.outcomes, runId: r.run_id };
      }),
    ).then((rows) => {
        const present = rows
          .map((r) => r.pack)
          .filter((p): p is PackView => p !== null);
        const totalUsd = present.reduce(
          (sum, p) => sum + (p.costs.total_usd || 0),
          0,
        );
        const byFormat = new Map<string, { ok: number; failed: number }>();
        for (const p of present) {
          for (const s of p.surfaces) {
            const row = byFormat.get(s.format) ?? { ok: 0, failed: 0 };
            if (s.status === "ok") row.ok += 1;
            else row.failed += 1;
            byFormat.set(s.format, row);
          }
        }
        const hooks: HookPerfRow[] = [];
        for (const row of rows) {
          for (const o of row.outcomes) {
            const snap = [...(o.metrics ?? [])].sort(
              (a, b) => b.day_offset - a.day_offset,
            )[0];
            const views = snap?.views ?? null;
            if (views === null || views <= 0) continue;
            const follows = snap?.follows_gained ?? 0;
            hooks.push({
              hook_text: o.hook_text || "(no hook)",
              surface: o.surface,
              views,
              follows_gained: follows,
              follows_per_view: follows / views,
              run_id: row.runId,
              pack_id: o.pack_id,
            });
          }
        }
        hooks.sort((a, b) => b.follows_per_view - a.follows_per_view);
        apply({
          acceptedPacks: present.length,
          totalPacks: present.length,
          costPerAccepted:
            present.length > 0 && totalUsd > 0
              ? totalUsd / present.length
              : null,
          bySurface: Array.from(byFormat.entries()).map(([format, counts]) => ({
            format,
            ...counts,
          })),
          hooks,
        });
      },
    );
    return () => {
      cancelled = true;
    };
  }, [insightsOpen, runs]);

  const phase = studioPhase(detail?.state.status, detail?.state.attempts ?? []);
  const showCompose = composing || !selectedRunId;
  const canRemoveSelected =
    detail !== null && !isInFlight(detail.state.status) && !unreachable;

  const queueProfiles = useMemo(() => {
    const fromRuns = Array.from(new Set(runs.map((r) => r.profile)));
    return Array.from(new Set([...profiles, ...fromRuns])).sort();
  }, [profiles, runs]);

  const launchWith = async (
    prompt: string,
    profile: string,
    opts?: {
      urls?: string[];
      formats?: string[];
      quality?: QualityTier;
    },
  ): Promise<void> => {
    const trimmed = prompt.trim();
    if (!trimmed) return;
    setLaunching(true);
    setLaunchError(null);
    try {
      const cleanUrls = (opts?.urls ?? urls)
        .map((u) => u.trim())
        .filter((u) => u.length > 0);
      const res = await createRun({
        prompt: trimmed,
        profile,
        force: prefs.force,
        as_of: prefs.as_of,
        urls: cleanUrls,
        build_pack: true,
        formats: opts?.formats ?? formats,
        quality: opts?.quality ?? quality,
      });
      setSelectedRunId(res.run_id);
      setComposing(false);
      setBrief("");
      setUrls([]);
      setReloadTick((n) => n + 1);
      notify("Writing started");
    } catch (err) {
      if (err instanceof ApiError && err.status === 400 && profile !== "sample") {
        updatePrefs({ profile: "sample" });
      }
      const message = err instanceof Error ? err.message : String(err);
      setLaunchError(message);
      throw err instanceof Error ? err : new Error(message);
    } finally {
      setLaunching(false);
    }
  };

  const launch = async (): Promise<void> => {
    try {
      await launchWith(brief, prefs.profile);
    } catch {
      // launchError already set
    }
  };

  const selectRun = (runId: string): void => {
    setSelectedRunId(runId);
    setComposing(false);
    updatePrefs({ activeTab: "studio" });
  };

  const newPiece = (): void => {
    setComposing(true);
    setSelectedRunId(null);
    updatePrefs({ activeTab: "studio" });
  };

  const requestRemove = (run: RunSummary): void => {
    if (isInFlight(run.status)) {
      notify("Still writing — wait, then remove");
      return;
    }
    setRemoveError(null);
    setPendingRemove(run);
  };

  const confirmRemove = async (): Promise<void> => {
    if (!pendingRemove) return;
    setRemoving(true);
    setRemoveError(null);
    const runId = pendingRemove.run_id;
    try {
      await deleteRun(runId);
      setPendingRemove(null);
      if (selectedRunId === runId) {
        setSelectedRunId(null);
        setComposing(true);
      }
      setReloadTick((n) => n + 1);
      notify("Piece removed");
    } catch (err) {
      const message =
        err instanceof ApiError && err.status === 409
          ? "Still writing — wait, then remove"
          : err instanceof Error
            ? err.message
            : String(err);
      setRemoveError(message);
    } finally {
      setRemoving(false);
    }
  };

  if (!hydrated) {
    return (
      <main style={{ padding: "var(--space-6)", color: "var(--color-ink-muted)" }}>
        Opening the studio…
      </main>
    );
  }

  return (
    <div className="studio-shell">
      <StudioChrome
        prefs={prefs}
        health={health}
        onPrefsChange={updatePrefs}
        onOpenSettings={() => setSettingsOpen(true)}
        onOpenInsights={() => setInsightsOpen(true)}
        onOpenOnboarding={() => setOnboardingOpen(true)}
        insightsEnabled={Boolean(detail)}
      />

      {prefs.activeTab === "memory" ? (
        <MemoryGallery profile={prefs.profile} asOf={prefs.as_of} unreachable={unreachable} />
      ) : (
        <div className="studio-stage">
          <PastPiecesRail
            runs={runs}
            selectedRunId={selectedRunId}
            profileFilter={queueProfile}
            profiles={queueProfiles}
            onSelect={selectRun}
            onNewPiece={newPiece}
            onRequestRemove={requestRemove}
            onProfileFilter={setQueueProfile}
          />
          <main className="stage-main">
            {!prefs.onboardingDismissed ? (
              <div className="soft-banner">
                New here?{" "}
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={() => setOnboardingOpen(true)}
                >
                  Quick setup
                </button>{" "}
                — run a sample draft without a private profile.
              </div>
            ) : null}
            {listError ? <div className="soft-banner fail">{listError}</div> : null}
            {pollError && !showCompose ? (
              <div className="soft-banner fail">{pollError}</div>
            ) : null}
            {unreachable ? (
              <div className="soft-banner fail">Studio is offline — check that the API is running.</div>
            ) : null}

            {!showCompose ? <JourneyRail phase={phase} /> : null}

            {showCompose ? (
              <ComposeRitual
                brief={brief}
                urls={urls}
                formats={formats}
                availableFormats={availableFormats}
                quality={quality}
                launching={launching}
                unreachable={unreachable}
                error={launchError}
                onBriefChange={setBrief}
                onUrlsChange={setUrls}
                onFormatsChange={setFormats}
                onQualityChange={setQuality}
                onLaunch={launch}
              />
            ) : detail ? (
              <>
                {phase === "rethink" ? (
                  <div className="soft-banner fail">
                    {plainFailureReason(detail.state.termination_reason)}
                  </div>
                ) : null}
                <ManuscriptPage detail={detail} phase={phase} moments={moments} />
                <PackSurfaces detail={detail} onNotify={notify} />
                <ReviewActions
                  detail={detail}
                  unreachable={unreachable}
                  onReviewed={refresh}
                  onNotify={notify}
                />
                <div
                  style={{
                    display: "flex",
                    flexWrap: "wrap",
                    gap: 8,
                    justifyContent: "center",
                    marginTop: 8,
                  }}
                >
                  {phase === "ready" ||
                  phase === "kept" ||
                  phase === "passed" ||
                  phase === "rethink" ? (
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      onClick={() => setInsightsOpen(true)}
                    >
                      Peek at Insights
                    </button>
                  ) : null}
                  {canRemoveSelected ? (
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      onClick={() =>
                        requestRemove({
                          run_id: detail.state.run_id,
                          status: detail.state.status,
                          profile: detail.state.profile,
                          created_at: detail.state.created_at,
                          updated_at: detail.state.updated_at,
                          raw_prompt: detail.state.raw_prompt,
                          termination_reason: detail.state.termination_reason,
                          exported: detail.exported,
                        })
                      }
                    >
                      Remove piece
                    </button>
                  ) : null}
                </div>
              </>
            ) : (
              <div className="manuscript-wrap">
                <article className="manuscript-page">
                  <div className="manuscript-skeleton" aria-hidden>
                    <div className="skeleton-line" style={{ width: "40%" }} />
                    <div className="skeleton-line" style={{ width: "92%" }} />
                    <div className="skeleton-line" style={{ width: "86%" }} />
                    <div className="skeleton-line" style={{ width: "70%" }} />
                  </div>
                </article>
              </div>
            )}
          </main>
        </div>
      )}

      <SettingsSheet
        open={settingsOpen}
        onClose={() => setSettingsOpen(false)}
        prefs={prefs}
        health={health}
        onPrefsChange={updatePrefs}
        onNotify={notify}
      />
      <InsightsSheet
        open={insightsOpen}
        onClose={() => setInsightsOpen(false)}
        detail={detail}
        pack={insightsOpen ? insightPack : null}
        runs={runs}
        packStats={insightsOpen ? packStats : null}
        onNotify={notify}
      />
      <OnboardingModal
        open={onboardingOpen}
        onClose={() => setOnboardingOpen(false)}
        onDismiss={() => updatePrefs({ onboardingDismissed: true })}
        onProfileCreated={(slug) => updatePrefs({ profile: slug, onboardingDismissed: true })}
        onRunSample={async (prompt) => {
          updatePrefs({ profile: "sample", activeTab: "studio" });
          await launchWith(prompt, "sample", {
            formats: availableFormats,
            quality: "standard",
          });
        }}
        onDemoStarted={(runId) => {
          updatePrefs({ profile: "sample", activeTab: "studio" });
          setSelectedRunId(runId);
          setComposing(false);
          setReloadTick((n) => n + 1);
        }}
        onNotify={notify}
      />
      <RemovePieceConfirm
        open={pendingRemove !== null}
        prompt={pendingRemove?.raw_prompt ?? ""}
        busy={removing}
        error={removeError}
        onClose={() => {
          if (removing) return;
          setPendingRemove(null);
          setRemoveError(null);
        }}
        onConfirm={confirmRemove}
      />

      {toast ? (
        <div className="toast" role="status" aria-live="polite">
          {toast}
        </div>
      ) : null}
    </div>
  );
}
