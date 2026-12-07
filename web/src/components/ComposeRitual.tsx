"use client";

import { surfaceLabel } from "@/lib/journey";
import type { QualityTier } from "@/lib/types";

interface ComposeRitualProps {
  brief: string;
  urls: string[];
  formats: string[];
  availableFormats: string[];
  quality: QualityTier;
  launching: boolean;
  unreachable: boolean;
  error: string | null;
  onBriefChange: (value: string) => void;
  onUrlsChange: (urls: string[]) => void;
  onFormatsChange: (formats: string[]) => void;
  onQualityChange: (quality: QualityTier) => void;
  onLaunch: () => void;
}

export function ComposeRitual({
  brief,
  urls,
  formats,
  availableFormats,
  quality,
  launching,
  unreachable,
  error,
  onBriefChange,
  onUrlsChange,
  onFormatsChange,
  onQualityChange,
  onLaunch,
}: ComposeRitualProps) {
  const setUrl = (index: number, value: string): void => {
    const next = [...urls];
    next[index] = value;
    onUrlsChange(next);
  };

  const addUrl = (): void => {
    onUrlsChange([...urls, ""]);
  };

  const removeUrl = (index: number): void => {
    onUrlsChange(urls.filter((_, i) => i !== index));
  };

  const toggleFormat = (fmt: string): void => {
    if (formats.includes(fmt)) {
      if (formats.length <= 1) return;
      onFormatsChange(formats.filter((f) => f !== fmt));
    } else {
      onFormatsChange([...formats, fmt]);
    }
  };

  return (
    <section className="compose-ritual fade-in" aria-label="Compose">
      <h1>What should we make?</h1>
      <p>A quiet desk for your next pack. Describe the idea — we&apos;ll draft every surface.</p>
      <textarea
        className="field-textarea"
        aria-label="Piece brief"
        placeholder="A short LinkedIn note on why small teams ship faster…"
        value={brief}
        onChange={(e) => onBriefChange(e.target.value)}
        disabled={launching}
      />

      <div className="compose-block">
        <div className="section-label">Source URLs</div>
        <div className="compose-url-list">
          {(urls.length === 0 ? [""] : urls).map((url, i) => (
            <div key={i} className="compose-url-row">
              <input
                className="field-input"
                type="url"
                aria-label={`Source URL ${i + 1}`}
                placeholder="https://…"
                value={url}
                disabled={launching}
                onChange={(e) => {
                  if (urls.length === 0) onUrlsChange([e.target.value]);
                  else setUrl(i, e.target.value);
                }}
              />
              {urls.length > 1 ? (
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  aria-label={`Remove URL ${i + 1}`}
                  disabled={launching}
                  onClick={() => removeUrl(i)}
                >
                  Remove
                </button>
              ) : null}
            </div>
          ))}
        </div>
        <button
          type="button"
          className="btn btn-ghost btn-sm"
          disabled={launching}
          onClick={addUrl}
        >
          + Add URL
        </button>
      </div>

      <div className="compose-block">
        <div className="section-label">Surfaces</div>
        <div className="compose-chips" role="group" aria-label="Surfaces to include">
          {availableFormats.map((fmt) => (
            <button
              key={fmt}
              type="button"
              className="chip"
              aria-pressed={formats.includes(fmt)}
              disabled={launching}
              onClick={() => toggleFormat(fmt)}
            >
              {surfaceLabel(fmt)}
            </button>
          ))}
        </div>
      </div>

      <div className="compose-block">
        <div className="section-label">Quality</div>
        <div className="compose-chips" role="group" aria-label="Quality tier">
          <button
            type="button"
            className="chip"
            aria-pressed={quality === "standard"}
            disabled={launching}
            onClick={() => onQualityChange("standard")}
          >
            Standard
          </button>
          <button
            type="button"
            className="chip"
            aria-pressed={quality === "premium"}
            disabled={launching}
            onClick={() => onQualityChange("premium")}
          >
            Premium
          </button>
        </div>
        {quality === "premium" ? (
          <p className="compose-hint">
            Premium asks a stronger judge to re-check the pack. That extra pass costs more —
            expect roughly a few cents more per run than standard.
          </p>
        ) : null}
      </div>

      {error ? <div className="soft-banner fail">{error}</div> : null}
      <div className="compose-actions">
        <button
          type="button"
          className="btn btn-primary"
          disabled={launching || !brief.trim() || unreachable || formats.length === 0}
          title={unreachable ? "Studio offline" : undefined}
          onClick={onLaunch}
        >
          {launching ? <span className="spinner" aria-hidden /> : null}
          Start writing
        </button>
      </div>
    </section>
  );
}
