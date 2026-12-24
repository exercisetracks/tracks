// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// Health goals: daily steps, weekly intensity minutes, daily floors — each
// Auto (your own last four weeks, inside a sensible band; see
// components/health/goals.js) or Manual. The phone's GoalsForm has the same
// three, with the same notes.
import { useEffect, useMemo, useState } from "react";
import { api } from "../../api/client";
import { Section, Rows, ModeSetting, UnitInput, InlineError, useSaveStatus } from "./primitives";
import { autoGoals, goalWindow } from "../health/goals";
import { todayIso } from "../../lib/today";

const GOALS = [
  { key: "step_goal", label: "Steps", unit: "a day", auto: "steps", min: 500, max: 100000,
    info: "Auto: your usual day plus a little, between 5,000 and 12,000." },
  { key: "intensity_goal", label: "Intensity minutes", unit: "a week", auto: "intensityWeekly", min: 10, max: 2000,
    info: "Auto: at least the WHO's 150 a week, rising with what you do, up to 300." },
  { key: "floors_goal", label: "Floors climbed", unit: "a day", auto: "floors", min: 1, max: 500,
    info: "Auto: your usual day plus a little, between 5 and 20." },
];

export default function GoalsSection({ settings, onSaved }) {
  const [values, setValues] = useState({});
  const [days, setDays] = useState([]);
  const [error, setError] = useState("");
  const { status, startSave, markSaved, markError } = useSaveStatus();

  useEffect(() => {
    const v = {};
    for (const g of GOALS) {
      v[`${g.key}_mode`] = settings?.[`${g.key}_mode`] ?? "auto";
      v[`${g.key}_manual`] = settings?.[`${g.key}_manual`] ?? "";
    }
    setValues(v);
  }, [settings]);

  useEffect(() => { api.getDailyMetrics().then((d) => setDays(d ?? [])).catch(() => {}); }, []);
  const auto = useMemo(() => autoGoals(goalWindow(days, todayIso())), [days]);

  async function save(payload) {
    startSave(); setError("");
    try { await api.updateSettings(payload); onSaved(); markSaved(); }
    catch (e) { setError(e.message ?? "Save failed."); markError(); }
  }

  return (
    <Section title="Health goals" status={status}>
      <Rows>
        {GOALS.map((g) => {
          const manual = values[`${g.key}_manual`] ?? "";
          return (
            <ModeSetting key={g.key} title={g.label} info={g.info} unit={g.unit}
              mode={values[`${g.key}_mode`] ?? "auto"} auto={auto[g.auto].toLocaleString()}
              onMode={(v) => { setValues((s) => ({ ...s, [`${g.key}_mode`]: v })); save({ [`${g.key}_mode`]: v }); }}
              input={
                <UnitInput unit={g.unit} type="number" min={g.min} max={g.max} aria-label={g.label}
                  placeholder={String(auto[g.auto])} value={manual}
                  onChange={(e) => setValues((s) => ({ ...s, [`${g.key}_manual`]: e.target.value }))}
                  onBlur={() => { if (manual) save({ [`${g.key}_manual`]: parseInt(manual) }); }} />
              } />
          );
        })}
      </Rows>
      <InlineError msg={error} />
    </Section>
  );
}
