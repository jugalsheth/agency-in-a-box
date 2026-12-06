"use client";

import {
  JOURNEY_STEPS,
  journeyActiveIndex,
  journeyLiveLabel,
  type StudioPhase,
} from "@/lib/journey";

interface JourneyRailProps {
  phase: StudioPhase;
}

export function JourneyRail({ phase }: JourneyRailProps) {
  const active = journeyActiveIndex(phase);
  if (phase === "idle") return null;

  return (
    <nav className="journey-rail" aria-label="Writing journey">
      {JOURNEY_STEPS.map((step, i) => (
        <span
          key={step}
          className="journey-step"
          data-active={i === active}
          data-done={active >= 0 && i < active}
        >
          {step}
        </span>
      ))}
      <span className="journey-live" role="status" aria-live="polite">
        {journeyLiveLabel(phase)}
      </span>
    </nav>
  );
}
