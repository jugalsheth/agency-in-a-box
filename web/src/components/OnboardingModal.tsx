"use client";

import { useEffect, useState } from "react";
import { ApiError, getOnboardingSpec, initProfile, runDemo } from "@/lib/api";
import type {
  OnboardingSpecResponse,
  ProfileInitRequest,
  ToneStyle,
} from "@/lib/types";
import { SoftSheet } from "./SoftSheet";

const SAMPLE_PROMPT =
  "Write a calm walking reel about noticing breath instead of watching the clock.";

interface OnboardingModalProps {
  open: boolean;
  onClose: () => void;
  onDismiss: () => void;
  onProfileCreated: (slug: string) => void;
  onRunSample: (prompt: string) => Promise<void>;
  onDemoStarted: (runId: string) => void;
  onNotify: (message: string) => void;
}

export function OnboardingModal({
  open,
  onClose,
  onDismiss,
  onProfileCreated,
  onRunSample,
  onDemoStarted,
  onNotify,
}: OnboardingModalProps) {
  const [spec, setSpec] = useState<OnboardingSpecResponse | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [slug, setSlug] = useState("my-brand");
  const [displayName, setDisplayName] = useState("My Brand");
  const [persona, setPersona] = useState("");
  const [audience, setAudience] = useState("");
  const [tone, setTone] = useState<ToneStyle>("calm_practical");
  const [banned, setBanned] = useState("game changer, crushing it");
  const [exemplars, setExemplars] = useState("");
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    getOnboardingSpec()
      .then((body) => {
        if (cancelled) return;
        setSpec(body);
        setLoadError(null);
        setSlug(body.defaults.slug);
        setDisplayName(body.defaults.display_name);
        setPersona(body.defaults.persona_summary);
        setAudience(body.defaults.audience);
        setTone(body.defaults.tone_style);
        setBanned(body.defaults.banned_phrases.join(", "));
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setLoadError(err instanceof Error ? err.message : String(err));
        }
      });
    return () => {
      cancelled = true;
    };
  }, [open]);

  const readiness = spec?.readiness;
  const keysOk =
    Boolean(readiness?.gemini_configured) ||
    Boolean(readiness?.groq_or_openrouter_configured);

  const runSample = async (): Promise<void> => {
    setBusy(true);
    setFormError(null);
    try {
      await onRunSample(SAMPLE_PROMPT);
      onDismiss();
      onClose();
      onNotify("Sample draft started");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const tryDemo = async (): Promise<void> => {
    setBusy(true);
    setFormError(null);
    try {
      const res = await runDemo();
      onDemoStarted(res.run_id);
      onDismiss();
      onClose();
      onNotify(res.banner);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const createProfile = async (): Promise<void> => {
    setBusy(true);
    setFormError(null);
    const exemplar_texts = exemplars
      .split(/\n\s*---\s*\n/)
      .map((s) => s.trim())
      .filter(Boolean);
    const body: ProfileInitRequest = {
      slug: slug.trim(),
      display_name: displayName.trim(),
      persona_summary: persona.trim(),
      audience: audience.trim(),
      tone_style: tone,
      banned_phrases: banned
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean),
      exemplar_texts: exemplar_texts.length >= 3 ? exemplar_texts : undefined,
    };
    try {
      const res = await initProfile(body);
      onProfileCreated(res.slug);
      onDismiss();
      onClose();
      onNotify(`Created profile ${res.slug}`);
    } catch (err) {
      const message =
        err instanceof ApiError
          ? err.message
          : err instanceof Error
            ? err.message
            : String(err);
      setFormError(message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <SoftSheet open={open} title="Quick setup" onClose={onClose}>
      {loadError ? <div className="soft-banner fail">{loadError}</div> : null}

      {readiness ? (
        <div className="onboard-readiness" style={{ marginBottom: 16 }}>
          <p style={{ color: "var(--color-ink-muted)", marginBottom: 8 }}>
            First win: run the in-repo <strong>sample</strong> profile. Private
            profiles are optional and live under{" "}
            <code>AGENCY_PRIVATE_DIR</code>.
          </p>
          <ul style={{ margin: 0, paddingLeft: 18, color: "var(--color-ink-muted)" }}>
            <li>
              API keys:{" "}
              {keysOk
                ? "detected"
                : "missing — set GEMINI_API_KEY and GROQ_API_KEY or OPENROUTER_API_KEY in .env"}
            </li>
            <li>
              Private dir:{" "}
              {readiness.private_dir_ok
                ? `ok (${readiness.private_dir_path ?? "set"})`
                : readiness.private_dir_set
                  ? "set but invalid (must be outside the repo)"
                  : "unset — only needed for a private profile"}
            </li>
            <li>Profiles: {readiness.existing_profiles.join(", ")}</li>
          </ul>
        </div>
      ) : null}

      <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginBottom: 20 }}>
        <button
          type="button"
          className="btn btn-primary"
          disabled={busy}
          onClick={() => void tryDemo()}
        >
          Try the demo ($0)
        </button>
        <button
          type="button"
          className="btn btn-ghost"
          disabled={busy || !readiness?.sample_ready || !keysOk}
          onClick={() => void runSample()}
        >
          Run sample draft
        </button>
        <button
          type="button"
          className="btn btn-ghost"
          disabled={busy}
          onClick={() => {
            onDismiss();
            onClose();
          }}
        >
          Skip for now
        </button>
      </div>
      <p style={{ color: "var(--color-ink-muted)", fontSize: 13, marginTop: -8 }}>
        Demo runs the real pack pipeline on recorded fixtures — no API keys.
        Same flow as <code>uv run agency demo</code>.
      </p>

      <h3 style={{ marginTop: 0, fontFamily: "var(--font-display)" }}>
        Optional: create a private profile
      </h3>
      <div className="onboard-form" style={{ display: "grid", gap: 10 }}>
        <label>
          Slug
          <input
            className="field-input"
            value={slug}
            onChange={(e) => setSlug(e.target.value)}
            disabled={busy}
          />
        </label>
        <label>
          Display name
          <input
            className="field-input"
            value={displayName}
            onChange={(e) => setDisplayName(e.target.value)}
            disabled={busy}
          />
        </label>
        <label>
          Persona
          <textarea
            className="field-input"
            rows={2}
            value={persona}
            onChange={(e) => setPersona(e.target.value)}
            disabled={busy}
          />
        </label>
        <label>
          Audience
          <textarea
            className="field-input"
            rows={2}
            value={audience}
            onChange={(e) => setAudience(e.target.value)}
            disabled={busy}
          />
        </label>
        <label>
          Tone
          <select
            className="field-input"
            value={tone}
            onChange={(e) => setTone(e.target.value as ToneStyle)}
            disabled={busy}
          >
            {(spec ? Object.keys(spec.tone_presets) : [tone]).map((key) => (
              <option key={key} value={key}>
                {key}
              </option>
            ))}
          </select>
        </label>
        <label>
          Banned phrases (comma-separated)
          <input
            className="field-input"
            value={banned}
            onChange={(e) => setBanned(e.target.value)}
            disabled={busy}
          />
        </label>
        <label>
          Optional: 3–5 past posts (separate with a line containing only ---)
          <textarea
            className="field-input"
            rows={5}
            value={exemplars}
            onChange={(e) => setExemplars(e.target.value)}
            disabled={busy}
            placeholder={"Post one\n---\nPost two\n---\nPost three"}
          />
        </label>
        <p style={{ color: "var(--color-ink-muted)", fontSize: 12, margin: 0 }}>
          CLI equivalent:{" "}
          <code>agency profile init … --from-exemplars ./my-posts/</code>
        </p>
        {formError ? <div className="soft-banner fail">{formError}</div> : null}
        <button
          type="button"
          className="btn btn-primary"
          disabled={busy || !readiness?.private_dir_ok}
          onClick={() => void createProfile()}
        >
          Create private profile
        </button>
      </div>
    </SoftSheet>
  );
}
