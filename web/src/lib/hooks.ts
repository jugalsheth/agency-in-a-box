"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, getRun, health } from "./api";
import { isInFlight } from "./types";
import type { RunDetail } from "./types";

export const RUN_POLL_MS = 1500;
export const HEALTH_POLL_MS = 15000;

export type HealthState = "unknown" | "ok" | "bad";

/** GET /health on mount and every ~15s, independent of run polling. */
export function useHealth(): HealthState {
  const [state, setState] = useState<HealthState>("unknown");

  useEffect(() => {
    let cancelled = false;
    const check = async (): Promise<void> => {
      try {
        const res = await health();
        if (!cancelled) setState(res.ok ? "ok" : "bad");
      } catch {
        if (!cancelled) setState("bad");
      }
    };
    void check();
    const id = setInterval(check, HEALTH_POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, []);

  return state;
}

interface PollSnapshot {
  runId: string;
  detail: RunDetail | null;
  error: string | null;
}

export interface RunPolling {
  detail: RunDetail | null;
  error: string | null;
  refresh: () => void;
}

/**
 * Polls GET /runs/{id} every 1500ms while status is in-flight
 * (INIT, CURATED, DRAFTING, GATED). Stops on any terminal status or unmount.
 * Network errors are surfaced via `error` and retried while the run was
 * last known to be in-flight (or never fetched).
 */
export function useRunPolling(runId: string | null): RunPolling {
  const [snap, setSnap] = useState<PollSnapshot | null>(null);
  const [tick, setTick] = useState(0);
  const refresh = useCallback(() => setTick((n) => n + 1), []);

  useEffect(() => {
    if (!runId) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let keepPolling = true;

    const poll = async (): Promise<void> => {
      try {
        const detail = await getRun(runId);
        if (cancelled) return;
        setSnap({ runId, detail, error: null });
        keepPolling = isInFlight(detail.state.status);
      } catch (err) {
        if (cancelled) return;
        const message = err instanceof Error ? err.message : String(err);
        setSnap((prev) => ({
          runId,
          detail: prev && prev.runId === runId ? prev.detail : null,
          error: message,
        }));
        if (err instanceof ApiError && err.status >= 400 && err.status < 500) {
          keepPolling = false;
        }
      }
      if (!cancelled && keepPolling) timer = setTimeout(poll, RUN_POLL_MS);
    };

    void poll();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [runId, tick]);

  const current = snap && snap.runId === runId ? snap : null;
  return {
    detail: current?.detail ?? null,
    error: current?.error ?? null,
    refresh,
  };
}

/** Transient toast message (3s). */
export function useToast(): { message: string | null; notify: (m: string) => void } {
  const [message, setMessage] = useState<string | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  const notify = useCallback((m: string) => {
    setMessage(m);
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => setMessage(null), 3000);
  }, []);

  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
    },
    [],
  );

  return { message, notify };
}
