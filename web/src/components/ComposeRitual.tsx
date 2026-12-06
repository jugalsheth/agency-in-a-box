"use client";

interface ComposeRitualProps {
  brief: string;
  launching: boolean;
  unreachable: boolean;
  error: string | null;
  onBriefChange: (value: string) => void;
  onLaunch: () => void;
}

export function ComposeRitual({
  brief,
  launching,
  unreachable,
  error,
  onBriefChange,
  onLaunch,
}: ComposeRitualProps) {
  return (
    <section className="compose-ritual fade-in" aria-label="Compose">
      <h1>What should we make?</h1>
      <p>A quiet desk for your next piece. Describe the idea — we’ll draft it for you.</p>
      <textarea
        className="field-textarea"
        aria-label="Piece brief"
        placeholder="A short LinkedIn note on why small teams ship faster…"
        value={brief}
        onChange={(e) => onBriefChange(e.target.value)}
        disabled={launching}
      />
      {error ? <div className="soft-banner fail">{error}</div> : null}
      <div className="compose-actions">
        <button
          type="button"
          className="btn btn-primary"
          disabled={launching || !brief.trim() || unreachable}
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
