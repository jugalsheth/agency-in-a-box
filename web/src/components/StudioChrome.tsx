"use client";

import type { HealthState } from "@/lib/hooks";
import type { ActiveTab, CockpitPrefs } from "@/lib/storage";

interface StudioChromeProps {
  prefs: CockpitPrefs;
  health: HealthState;
  onPrefsChange: (patch: Partial<CockpitPrefs>) => void;
  onOpenSettings: () => void;
  onOpenInsights: () => void;
  onOpenOnboarding: () => void;
  insightsEnabled: boolean;
}

export function StudioChrome({
  prefs,
  health,
  onPrefsChange,
  onOpenSettings,
  onOpenInsights,
  onOpenOnboarding,
  insightsEnabled,
}: StudioChromeProps) {
  return (
    <header className="studio-chrome">
      <span className="studio-wordmark">Agency</span>
      <nav className="studio-nav" role="tablist" aria-label="Studio">
        {(["studio", "memory"] as ActiveTab[]).map((tab) => (
          <button
            key={tab}
            type="button"
            role="tab"
            className="studio-nav-btn"
            aria-selected={prefs.activeTab === tab}
            onClick={() => onPrefsChange({ activeTab: tab })}
          >
            {tab === "studio" ? "Studio" : "Memory"}
          </button>
        ))}
      </nav>
      <div className="studio-chrome-right">
        <span className="whisper-chip" title="Writing profile">
          <span className="health-pulse" data-health={health} aria-hidden />
          {prefs.profile}
        </span>
        <button type="button" className="btn btn-ghost btn-sm" onClick={onOpenOnboarding}>
          Quick Setup
        </button>
        {prefs.activeTab === "studio" ? (
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            disabled={!insightsEnabled}
            onClick={onOpenInsights}
          >
            Insights
          </button>
        ) : null}
        <button type="button" className="btn btn-ghost btn-sm" onClick={onOpenSettings}>
          Settings
        </button>
      </div>
    </header>
  );
}
