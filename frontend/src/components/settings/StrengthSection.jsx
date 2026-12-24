// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// Strength: the equipment you have, which decides the exercises a strength
// session may use — the phone's Strength card (StrengthForm). Bodyweight is
// always available and can't be unticked.
import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { EQUIPMENT_OPTIONS } from "../../lib/equipment";
import { Section, FieldRow, useSaveStatus } from "./primitives";

export default function StrengthSection({ settings, onSaved }) {
  const initial = settings?.equipment_available ?? ["bodyweight", "dumbbell"];
  const [selected, setSelected] = useState(initial);
  const { status, startSave, markSaved, markError } = useSaveStatus();

  useEffect(() => {
    setSelected(settings?.equipment_available ?? ["bodyweight", "dumbbell"]);
  }, [settings?.equipment_available]);

  async function toggle(value) {
    if (value === "bodyweight") return; // always required
    const next = selected.includes(value)
      ? selected.filter(v => v !== value)
      : [...selected, value];
    setSelected(next);
    startSave();
    try {
      await api.updateSettings({ equipment_available: next });
      await onSaved();
      markSaved();
    } catch { markError(); }
  }

  return (
    <Section title="Strength" status={status}>
      <FieldRow label="Equipment you have" info="Sessions only use what is ticked here.">
      <div className="grid sm:grid-cols-2 gap-2">
        {EQUIPMENT_OPTIONS.map(({ value, label, description }) => {
          const checked  = selected.includes(value);
          const required = value === "bodyweight";
          return (
            <button
              key={value}
              type="button"
              disabled={required}
              onClick={() => toggle(value)}
              aria-pressed={checked}
              className={`choice flex items-center justify-between gap-2 ${required ? "cursor-default opacity-90" : ""}`}
            >
              <div className="min-w-0">
                <p className="text-sm font-medium text-slate-800 dark:text-slate-100">{label}</p>
                <p className="text-xs text-slate-500 dark:text-slate-400">{description}</p>
              </div>
              {checked && (
                <svg className="w-4 h-4 shrink-0 text-accent-600" fill="none" stroke="currentColor" strokeWidth={3} viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" d="M5 13l4 4L19 7" />
                </svg>
              )}
            </button>
          );
        })}
      </div>
      </FieldRow>
    </Section>
  );
}
