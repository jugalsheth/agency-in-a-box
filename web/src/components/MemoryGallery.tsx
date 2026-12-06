"use client";

import { useEffect, useState } from "react";
import { getMemory } from "@/lib/api";
import type { MemoryResponse } from "@/lib/types";

interface MemoryGalleryProps {
  profile: string;
  asOf: string | null;
  unreachable: boolean;
}

interface MemorySnapshot {
  key: string;
  data: MemoryResponse | null;
  error: string | null;
}

export function MemoryGallery({ profile, asOf, unreachable }: MemoryGalleryProps) {
  const key = `${profile}|${asOf ?? ""}|${unreachable ? "down" : "up"}`;
  const [snap, setSnap] = useState<MemorySnapshot | null>(null);

  useEffect(() => {
    let cancelled = false;
    getMemory(profile, asOf)
      .then((data) => {
        if (!cancelled) setSnap({ key, data, error: null });
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setSnap({ key, data: null, error: err instanceof Error ? err.message : String(err) });
      });
    return () => {
      cancelled = true;
    };
  }, [key, profile, asOf]);

  const current = snap && snap.key === key ? snap : null;
  const data = current?.data ?? null;

  return (
    <section className="memory-gallery fade-in" aria-label="Memory">
      <h1 className="memory-hero">Stories you’ve banked</h1>
      <p style={{ margin: 0, color: "var(--color-ink-muted)" }}>
        Moments and topics the studio remembers for {profile}
        {asOf ? ` · as of ${asOf}` : ""}.
      </p>

      {current?.error ? <div className="soft-banner fail">{current.error}</div> : null}
      {!current ? (
        <p style={{ margin: 0, color: "var(--color-ink-muted)" }}>Loading memory…</p>
      ) : null}

      {data ? (
        <>
          <div>
            <div className="past-rail-label" style={{ marginBottom: 12 }}>
              Moments · {data.moments.length}
            </div>
            {data.moments.length === 0 ? (
              <p style={{ margin: 0, color: "var(--color-ink-muted)" }}>No moments banked yet.</p>
            ) : (
              <div className="memory-grid">
                {data.moments.map((m) => (
                  <article key={m.id} className="memory-card">
                    <div
                      style={{
                        display: "flex",
                        justifyContent: "space-between",
                        gap: 8,
                        alignItems: "baseline",
                      }}
                    >
                      <h3>{m.title}</h3>
                      <span className="moment-chip">
                        {m.status === "AVAILABLE" ? "Ready" : "Cooling"}
                      </span>
                    </div>
                    <p>{m.summary}</p>
                    {m.tags.length > 0 ? (
                      <div className="moment-chips" style={{ marginTop: 0 }}>
                        {m.tags.map((t) => (
                          <span key={t} className="moment-chip">
                            {t}
                          </span>
                        ))}
                      </div>
                    ) : null}
                  </article>
                ))}
              </div>
            )}
          </div>

          <div>
            <div className="past-rail-label" style={{ marginBottom: 12 }}>
              Covered topics · {data.topics.length}
            </div>
            {data.topics.length === 0 ? (
              <p style={{ margin: 0, color: "var(--color-ink-muted)" }}>No covered topics yet.</p>
            ) : (
              <div className="topic-list">
                {data.topics.map((t) => (
                  <span key={t.id} className="topic-pill" title={t.topic}>
                    {t.topic}
                    {typeof t.days_ago === "number" ? ` · ${t.days_ago}d` : ""}
                  </span>
                ))}
              </div>
            )}
          </div>
        </>
      ) : null}
    </section>
  );
}
