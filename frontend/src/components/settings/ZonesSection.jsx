// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// Heart rate & power: max HR, threshold HR, FTP and critical swim speed, each
// Auto (worked out from history) or Manual — one card, as the phone's
// ZonesForm (ProfileForms.kt), whose notes these repeat. It was two cards
// here (Heart Rate, Power) and had no swim speed, which the phone has always
// synced.
//
// Keeps a local `live` copy of the settings so a save or a recalculate
// updates the zone tables without waiting for the parent to refetch.
import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { Section, Rows, ModeSetting, UnitInput, InlineError, ZonesTable, useSaveStatus } from "./primitives";

// key → the settings fields `${key}_mode`, `_manual` and `_auto`.
const SETTINGS = [
  { key: "max_hr", title: "Max heart rate", unit: "bpm", min: 100, max: 250, int: true,
    info: "Auto uses the highest you have recorded." },
  { key: "threshold_hr", title: "Threshold heart rate", unit: "bpm", min: 80, max: 250, int: true,
    info: "Auto estimates it from your hardest sustained efforts." },
  { key: "ftp", title: "FTP", unit: "W", min: 1, max: 2000, int: true,
    info: "Auto estimates it from your best 20-minute power." },
  // Nothing on the server works it out yet; the phone says the same.
  { key: "css", title: "Critical swim speed", unit: "s / 100 m", min: 40, max: 600, int: false,
    info: "Auto estimates it from your swims.", noAuto: "from your swims" },
];

export default function ZonesSection({ settings, onSaved }) {
  const [live, setLive] = useState(settings);
  const [drafts, setDrafts] = useState({});
  const [showZones, setShowZones] = useState(false);
  const [recalcing, setRecalcing] = useState(false);
  const [error, setError] = useState("");
  const { status, startSave, markSaved, markError } = useSaveStatus();

  useEffect(() => { setLive(settings); setDrafts({}); }, [settings]);

  async function save(payload) {
    startSave(); setError("");
    try {
      setLive(await api.updateSettings(payload));
      onSaved();
      markSaved();
    } catch (e) {
      setError(e.message ?? "Save failed.");
      markError();
    }
  }

  async function recalculate() {
    setRecalcing(true); setError("");
    try {
      setLive(await api.recalculate());
      onSaved();
    } catch (e) {
      setError(e.message ?? "Recalculate failed.");
    } finally {
      setRecalcing(false);
    }
  }

  const mode = (k) => live?.[`${k}_mode`] ?? "auto";
  const draft = (k) => drafts[k] ?? live?.[`${k}_manual`] ?? "";

  function commit(s) {
    const v = s.int ? parseInt(draft(s.key)) : parseFloat(draft(s.key));
    if (isNaN(v) || v === live?.[`${s.key}_manual`]) return;
    if (v < s.min || v > s.max) { setError(`${s.title}: enter ${s.min} to ${s.max} ${s.unit}.`); return; }
    save({ [`${s.key}_manual`]: v });
  }

  const hasZones = live?.hr_zones_running?.length || live?.power_zones?.length;

  return (
    <Section title="Heart rate & power" status={status}>
      <Rows>
        {SETTINGS.map(s => (
          <ModeSetting key={s.key} title={s.title} info={s.info} unit={s.unit}
            mode={mode(s.key)} auto={live?.[`${s.key}_auto`] ?? null} noAuto={s.noAuto}
            onMode={v => { setLive(l => ({ ...l, [`${s.key}_mode`]: v })); save({ [`${s.key}_mode`]: v }); }}
            input={
              <UnitInput unit={s.unit} type="number" min={s.min} max={s.max} step={s.int ? 1 : 0.1}
                aria-label={s.title} value={draft(s.key)}
                onChange={e => setDrafts(d => ({ ...d, [s.key]: e.target.value }))}
                onBlur={() => commit(s)} />
            } />
        ))}
      </Rows>
      <InlineError msg={error} />
      <div className="flex flex-wrap gap-2">
        {hasZones ? (
          <button type="button" onClick={() => setShowZones(v => !v)} className="btn btn-neutral btn-sm">
            {showZones ? "Hide zones" : "Show zones"}
          </button>
        ) : null}
        <button type="button" onClick={recalculate} disabled={recalcing} className="btn btn-tonal btn-sm">
          {recalcing ? "Recalculating…" : "Recalculate from history"}
        </button>
      </div>
      {showZones && (
        <div className="grid gap-4 sm:grid-cols-3">
          {[["Running heart rate", live?.hr_zones_running, "bpm"],
            ["Cycling heart rate", live?.hr_zones_cycling, "bpm"],
            ["Cycling power", live?.power_zones, "W"]].map(([name, zones, unit]) => zones?.length ? (
            <div key={name}>
              <p className="text-xs font-medium text-slate-500 dark:text-slate-400">{name}</p>
              <ZonesTable zones={zones} unit={unit} />
            </div>
          ) : null)}
        </div>
      )}
    </Section>
  );
}
