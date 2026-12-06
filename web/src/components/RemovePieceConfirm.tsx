"use client";

import { SoftSheet } from "./SoftSheet";
import { pieceTitle } from "@/lib/journey";

interface RemovePieceConfirmProps {
  open: boolean;
  prompt: string;
  busy: boolean;
  error: string | null;
  onClose: () => void;
  onConfirm: () => void;
}

export function RemovePieceConfirm({
  open,
  prompt,
  busy,
  error,
  onClose,
  onConfirm,
}: RemovePieceConfirmProps) {
  return (
    <SoftSheet open={open} title="Remove piece" onClose={busy ? () => undefined : onClose}>
      <p style={{ margin: 0, color: "var(--color-ink-muted)" }}>
        Remove <strong style={{ color: "var(--color-ink)" }}>{pieceTitle(prompt)}</strong>?
      </p>
      <p style={{ margin: 0, color: "var(--color-ink-muted)" }}>
        This removes the piece and frees its topic in Memory. Moments stay.
      </p>
      {error ? <div className="soft-banner fail">{error}</div> : null}
      <div style={{ display: "flex", gap: 8, justifyContent: "flex-end", flexWrap: "wrap" }}>
        <button type="button" className="btn btn-ghost" disabled={busy} onClick={onClose}>
          Cancel
        </button>
        <button type="button" className="btn btn-primary" disabled={busy} onClick={onConfirm}>
          {busy ? <span className="spinner" aria-hidden /> : null}
          Remove piece
        </button>
      </div>
    </SoftSheet>
  );
}
