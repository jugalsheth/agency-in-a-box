"use client";

import { useCallback, useEffect, useState } from "react";
import { getConfig, patchRoles } from "@/lib/api";
import type { HealthState } from "@/lib/hooks";
import type { CockpitPrefs } from "@/lib/storage";
import type { ConfigResponse, ReasoningEffort, RolePatch } from "@/lib/types";
import { SoftSheet } from "./SoftSheet";

const EFFORTS: ReasoningEffort[] = ["minimal", "low", "medium", "high"];

interface SettingsSheetProps {
  open: boolean;
  onClose: () => void;
  prefs: CockpitPrefs;
  health: HealthState;
  onPrefsChange: (patch: Partial<CockpitPrefs>) => void;
  onNotify: (message: string) => void;
}

type RoleEdits = Record<string, RolePatch>;

function diffEdits(config: ConfigResponse, edits: RoleEdits): Record<string, RolePatch> {
  const out: Record<string, RolePatch> = {};
  for (const [role, edit] of Object.entries(edits)) {
    const base = config.roles[role];
    if (!base) continue;
    const patch: RolePatch = {};
    const model = edit.model?.trim();
    if (model && model !== base.model) patch.model = model;
    if (edit.reasoning_effort && edit.reasoning_effort !== base.reasoning_effort) {
      patch.reasoning_effort = edit.reasoning_effort;
    }
    if (Object.keys(patch).length > 0) out[role] = patch;
  }
  return out;
}

export function SettingsSheet({
  open,
  onClose,
  prefs,
  health,
  onPrefsChange,
  onNotify,
}: SettingsSheetProps) {
  const [config, setConfig] = useState<ConfigResponse | null>(null);
  const [configError, setConfigError] = useState<string | null>(null);
  const [edits, setEdits] = useState<RoleEdits>({});
  const [saving, setSaving] = useState(false);
  const unreachable = health === "bad";
  const healthy = health === "ok";
  const profile = prefs.profile;

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    getConfig(profile)
      .then((cfg) => {
        if (cancelled) return;
        setConfig(cfg);
        setConfigError(null);
        setEdits({});
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setConfigError(err instanceof Error ? err.message : String(err));
      });
    return () => {
      cancelled = true;
    };
  }, [open, profile, healthy]);

  const setEdit = useCallback((role: string, patch: RolePatch) => {
    setEdits((prev) => ({ ...prev, [role]: { ...prev[role], ...patch } }));
  }, []);

  const pending = config ? diffEdits(config, edits) : {};
  const pendingCount = Object.keys(pending).length;

  const save = async (): Promise<void> => {
    if (!config || pendingCount === 0) return;
    setSaving(true);
    try {
      const next = await patchRoles(profile, pending);
      setConfig(next);
      setEdits({});
      onNotify("Roles saved");
    } catch (err) {
      onNotify(`Save failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setSaving(false);
    }
  };

  const profiles = config?.profiles.includes(profile)
    ? config.profiles
    : [profile, ...(config?.profiles ?? [])];

  return (
    <SoftSheet open={open} title="Settings" onClose={onClose}>
      <div className="settings-grid">
        <div className="settings-row">
          <label htmlFor="settings-profile">Profile</label>
          <select
            id="settings-profile"
            className="field-input"
            value={profile}
            onChange={(e) => onPrefsChange({ profile: e.target.value })}
          >
            {profiles.map((p) => (
              <option key={p} value={p}>
                {p}
              </option>
            ))}
          </select>
        </div>

        <label className="settings-row" style={{ gridTemplateColumns: "auto 1fr", alignItems: "center" }}>
          <input
            type="checkbox"
            checked={prefs.force}
            onChange={(e) => onPrefsChange({ force: e.target.checked })}
          />
          <span style={{ color: "var(--color-ink-muted)" }}>
            Force — allow writing even if the topic was covered recently
          </span>
        </label>

        <div className="settings-row">
          <label htmlFor="settings-asof">As of</label>
          <input
            id="settings-asof"
            type="date"
            className="field-input"
            value={prefs.as_of ?? ""}
            onChange={(e) => onPrefsChange({ as_of: e.target.value || null })}
          />
        </div>

        <div className="whisper-chip" style={{ justifySelf: "start" }}>
          <span className="health-pulse" data-health={health} />
          {health === "ok" ? "Studio connected" : health === "bad" ? "Studio offline" : "Checking…"}
        </div>

        <div className="settings-row">
          <label>Roles</label>
          {configError ? (
            <div className="soft-banner fail">{configError}</div>
          ) : null}
          {config ? (
            <div style={{ display: "grid", gap: 8 }}>
              {Object.entries(config.roles).map(([role, rc]) => (
                <div key={role} className="role-row">
                  <span className="mono" style={{ color: "var(--color-ink-muted)" }}>
                    {role}
                  </span>
                  <input
                    className="field-input"
                    aria-label={`${role} model`}
                    value={edits[role]?.model ?? rc.model}
                    onChange={(e) => setEdit(role, { model: e.target.value })}
                  />
                  <select
                    className="field-input"
                    aria-label={`${role} reasoning effort`}
                    value={edits[role]?.reasoning_effort ?? rc.reasoning_effort}
                    onChange={(e) =>
                      setEdit(role, { reasoning_effort: e.target.value as ReasoningEffort })
                    }
                  >
                    {EFFORTS.map((x) => (
                      <option key={x} value={x}>
                        {x}
                      </option>
                    ))}
                  </select>
                </div>
              ))}
              <button
                type="button"
                className="btn btn-primary"
                disabled={saving || pendingCount === 0 || unreachable}
                onClick={save}
              >
                {saving ? <span className="spinner" aria-hidden /> : null}
                Save roles
              </button>
            </div>
          ) : !configError ? (
            <span style={{ color: "var(--color-ink-muted)" }}>Loading…</span>
          ) : null}
        </div>
      </div>
    </SoftSheet>
  );
}
