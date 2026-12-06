"use client";

import { useState } from "react";
import { reviewRun } from "@/lib/api";
import type { ReviewAction, RunDetail } from "@/lib/types";

export const PRESET_FAILURE_TAGS = [
  "voice",
  "claim",
  "pacing",
  "hook",
  "length",
  "off_brand",
] as const;

export function mergeFailureTags(presets: string[], freeText: string): string[] {
  const extra = freeText.split(",").map((t) => t.trim());
  return Array.from(new Set([...presets, ...extra].filter((t) => t.length > 0)));
}

interface ReviewActionsProps {
  detail: RunDetail;
  unreachable: boolean;
  onReviewed: () => void;
  onNotify: (message: string) => void;
}

export function ReviewActions({
  detail,
  unreachable,
  onReviewed,
  onNotify,
}: ReviewActionsProps) {
  const [mode, setMode] = useState<"idle" | ReviewAction>("idle");
  const [rationale, setRationale] = useState("");
  const [editedText, setEditedText] = useState<string | null>(null);
  const [presetTags, setPresetTags] = useState<string[]>([]);
  const [freeTags, setFreeTags] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const enabled = detail.state.status === "PASSED_GATE";
  const attempts = detail.state.attempts;
  const baseText = detail.final_draft ?? attempts[attempts.length - 1]?.text ?? "";
  const edited = editedText ?? baseText;

  if (detail.feedback) {
    const label =
      detail.feedback.verdict === "approved" || detail.feedback.verdict === "approved_with_edits"
        ? "Kept"
        : "Passed on";
    return (
      <div className="review-actions">
        <div className="soft-banner">
          {label}
          {detail.feedback.rationale ? ` — ${detail.feedback.rationale}` : ""}
        </div>
      </div>
    );
  }

  if (!enabled) return null;

  const toggleTag = (tag: string): void => {
    setPresetTags((prev) => (prev.includes(tag) ? prev.filter((t) => t !== tag) : [...prev, tag]));
  };

  const action: ReviewAction | null = mode === "idle" ? null : mode;
  const canSubmit =
    action !== null &&
    !submitting &&
    !unreachable &&
    rationale.trim().length > 0 &&
    (action !== "edit" || edited.trim().length > 0);

  const submit = async (): Promise<void> => {
    if (!action || !canSubmit) return;
    setSubmitting(true);
    setError(null);
    try {
      await reviewRun(detail.state.run_id, {
        action,
        rationale: rationale.trim(),
        edited_text: action === "edit" ? edited : null,
        failure_tags: action === "reject" ? mergeFailureTags(presetTags, freeTags) : null,
      });
      onNotify(action === "approve" ? "Kept" : action === "edit" ? "Kept with tweaks" : "Passed on");
      onReviewed();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <section className="review-actions fade-in" aria-label="Review">
      <div className="review-row">
        <button
          type="button"
          className="btn btn-primary"
          aria-pressed={mode === "approve"}
          onClick={() => setMode("approve")}
        >
          Approve
        </button>
        <button
          type="button"
          className="btn btn-soft"
          aria-pressed={mode === "edit"}
          onClick={() => setMode("edit")}
        >
          Tweak
        </button>
        <button
          type="button"
          className="btn btn-ghost"
          aria-pressed={mode === "reject"}
          onClick={() => setMode("reject")}
        >
          Pass
        </button>
      </div>

      {mode !== "idle" ? (
        <div style={{ display: "grid", gap: 12 }}>
          {mode === "edit" ? (
            <textarea
              className="field-textarea"
              rows={6}
              aria-label="Tweaked text"
              value={edited}
              onChange={(e) => setEditedText(e.target.value)}
            />
          ) : null}
          {mode === "reject" ? (
            <div style={{ display: "grid", gap: 8 }}>
              <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }} aria-label="Why">
                {PRESET_FAILURE_TAGS.map((tag) => (
                  <button
                    key={tag}
                    type="button"
                    className="chip"
                    aria-pressed={presetTags.includes(tag)}
                    onClick={() => toggleTag(tag)}
                  >
                    {tag.replace(/_/g, " ")}
                  </button>
                ))}
              </div>
              <input
                className="field-input"
                aria-label="Additional reasons"
                placeholder="Anything else?"
                value={freeTags}
                onChange={(e) => setFreeTags(e.target.value)}
              />
            </div>
          ) : null}
          <textarea
            className="field-textarea"
            rows={2}
            aria-label="Why"
            placeholder="A short note on why (required)"
            value={rationale}
            onChange={(e) => setRationale(e.target.value)}
            style={{ minHeight: 72, fontSize: "var(--text-sm)" }}
          />
          {error ? <div className="soft-banner fail">{error}</div> : null}
          <div className="review-row">
            <button type="button" className="btn btn-ghost" onClick={() => setMode("idle")}>
              Cancel
            </button>
            <button
              type="button"
              className="btn btn-primary"
              disabled={!canSubmit}
              onClick={submit}
            >
              {submitting ? <span className="spinner" aria-hidden /> : null}
              {mode === "approve" ? "Confirm approve" : mode === "edit" ? "Save tweak" : "Confirm pass"}
            </button>
          </div>
        </div>
      ) : null}
    </section>
  );
}
