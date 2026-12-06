"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";

interface CopyButtonProps {
  text: string;
  label: string;
  ariaLabel: string;
  toastMessage: string;
  onNotify: (message: string) => void;
  disabled?: boolean;
  variant?: "bone" | "panel";
  children?: ReactNode;
}

export function CopyButton({
  text,
  label,
  ariaLabel,
  toastMessage,
  onNotify,
  disabled,
  variant = "bone",
  children,
}: CopyButtonProps) {
  const [failed, setFailed] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
    },
    [],
  );

  const copy = async (): Promise<void> => {
    try {
      await navigator.clipboard.writeText(text);
      setFailed(false);
      onNotify(toastMessage);
    } catch {
      setFailed(true);
      if (timer.current) clearTimeout(timer.current);
      timer.current = setTimeout(() => setFailed(false), 3000);
    }
  };

  const cls = `btn btn-sm ${variant === "panel" ? "btn-ghost" : "btn-soft"}`;
  return (
    <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
      <button
        type="button"
        className={cls}
        aria-label={ariaLabel}
        title={ariaLabel}
        disabled={disabled || !text}
        onClick={copy}
      >
        {children ?? null}
        {label}
      </button>
      {failed ? (
        <span role="alert" style={{ color: "var(--banner-fail-border)", fontSize: "var(--text-xs)" }}>
          Copy failed
        </span>
      ) : null}
    </span>
  );
}
