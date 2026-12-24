// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// Shared building blocks for the Settings page sections.
//
// These are presentational primitives + one small hook with NO coupling to any
// particular section's state — every Settings section imports from here so the
// "card with save status", field layout, and zone table look identical
// everywhere. Kept in one file because they are tiny and always used together.
import InfoTooltip from "../ui/InfoTooltip";
import { useEffect, useRef, useState } from "react";
import { Section as SharedSection } from "../ui/Section";
import Tabs from "../ui/Tabs";

// Text inputs and selects are the kit's .field (src/design/kit.js); these
// names stay so the sections read as before.
export const INPUT = "field";
export const SELECT = "field";

// Transient "Saving… / Saved ✓ / Error" status with auto-clearing timers.
// A section calls startSave() before an API write, then markSaved()/markError().
export function useSaveStatus() {
  const [status, setStatus] = useState(null); // null | "saving" | "saved" | "error"
  const timerRef = useRef(null);
  useEffect(() => () => clearTimeout(timerRef.current), []);

  function startSave() {
    clearTimeout(timerRef.current);
    setStatus("saving");
  }
  function markSaved() {
    setStatus("saved");
    timerRef.current = setTimeout(() => setStatus(null), 2000);
  }
  function markError() {
    setStatus("error");
    timerRef.current = setTimeout(() => setStatus(null), 3000);
  }
  return { status, startSave, markSaved, markError };
}

// Inline save-status text for UI that isn't wrapped in a Section card
// (e.g. the expandable config panels inside Privacy & Connectivity).
export function SaveStatusText({ status }) {
  return (
    <span className={`text-xs transition-opacity duration-300 ${status ? "opacity-100" : "opacity-0"} ${
      status === "saved"  ? "text-accent-500" :
      status === "saving" ? "text-slate-400"   : "text-red-500"
    }`}>
      {status === "saving" ? "Saving…" : status === "saved" ? "Saved ✓" : "Error saving"}
    </span>
  );
}

// A settings group: title above the card with the save status at its right,
// as the phone's SettingsCard — the shared Section, with the settings card's
// own spacing between rows.
// `info` is the section's explanation, behind a "?" beside the title rather
// than a paragraph at the top of the card: Settings had grown a line of help
// text over nearly every card, and read as a manual instead of a form.
export function Section({ title, status, children, dataTour, info }) {
  const heading = info
    ? <span className="inline-flex items-center gap-1.5">{title}<InfoTooltip label={`About ${typeof title === "string" ? title : "this"}`}>{info}</InfoTooltip></span>
    : title;
  return (
    <SharedSection title={heading} action={<SaveStatusText status={status} />} dataTour={dataTour}>
      <div className="card space-y-4">{children}</div>
    </SharedSection>
  );
}

// ── The anatomy of a setting ────────────────────────────────────────────────
// Every setting on the page is one of two shapes, the same two the phone's
// Settings uses (SettingRow and Labelled, profile/ProfileForms.kt):
//
// - a row: its name (with a "?" for the why), an optional muted line under
//   it, and its control at the right — a switch, Auto/Manual, a small button,
//   a value. Rows in a card are separated by hairlines (<Rows>).
// - a field: its name above, the input under it (<FieldRow>).
//
// Both name the setting with .setting-title. The page had grown three label
// styles, a fourth inside Privacy, and an "On" pill where everything else had
// a switch; this is what keeps it from growing them again.

// How far a setting's data travels, coloured on its line: green for nowhere
// new, blue for a location, amber for a third party (Privacy & connectivity).
export const TONES = {
  ok:   "text-emerald-600 dark:text-emerald-400",
  info: "text-sky-600 dark:text-sky-400",
  warn: "text-amber-600 dark:text-amber-400",
  off:  "text-slate-500 dark:text-slate-400",
};

export function SettingTitle({ title, info, as: Tag = "p", className = "" }) {
  return (
    <Tag className={`setting-title inline-flex items-center gap-1.5 ${className}`}>
      {title}
      {info && <InfoTooltip label={`About ${typeof title === "string" ? title.toLowerCase() : "this"}`}>{info}</InfoTooltip>}
    </Tag>
  );
}

// One setting as a row. `children` is the control at the right; `below` is
// what opens under the row (a manual value's field, a panel).
export function SettingRow({ title, info, detail, tone, children, below }) {
  return (
    <div>
      <div className="flex items-center justify-between gap-4">
        <div className="min-w-0">
          <SettingTitle title={title} info={info} />
          {detail && <p className={`text-xs mt-0.5 ${TONES[tone ?? "off"]}`}>{detail}</p>}
        </div>
        {children && <div className="flex items-center gap-2 shrink-0">{children}</div>}
      </div>
      {below && <div className="mt-2.5">{below}</div>}
    </div>
  );
}

// A status — Primary, admin, Up to date — never shaped like a button, so it
// is not mistaken for one. `new` is the accent; `warn` asks for attention.
const BADGE_TONES = {
  ok:   "bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300",
  new:  "bg-accent-50 text-accent-700 dark:bg-accent-900/20 dark:text-accent-400",
  warn: "bg-amber-100 text-amber-800 dark:bg-amber-900/30 dark:text-amber-300",
};
export function Badge({ tone = "ok", children }) {
  return <span className={`badge ${BADGE_TONES[tone]}`}>{children}</span>;
}

// Rows of one card, hairlines between them.
export function Rows({ children }) {
  return (
    <div className="divide-y divide-slate-100 dark:divide-slate-800 [&>*]:py-3 [&>*:first-child]:pt-0 [&>*:last-child]:pb-0">
      {children}
    </div>
  );
}

// One setting as a field: its name above, the input under it, and an
// optional line under that.
export function FieldRow({ label, info, hint, children }) {
  return (
    <div>
      <SettingTitle title={label} info={info} as="div" className="mb-1.5" />
      {children}
      {hint && <p className="field-hint">{hint}</p>}
    </div>
  );
}

// A number with its unit inside the field at the right, as the phone's
// NumberSettingField shows its suffix.
export function UnitInput({ unit, className = "", ...props }) {
  return (
    <div className="relative">
      <input className={`field ${unit ? "pr-16" : ""} ${className}`} {...props} />
      {unit && (
        <span className="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 text-sm text-slate-400 dark:text-slate-500">
          {unit}
        </span>
      )}
    </div>
  );
}

// A setting worked out from history unless set by hand: Auto/Manual at the
// right, and under it what Auto found or the field for your own — as the
// phone's ZoneSetting. `auto` is the value Auto has, or null; `noAuto` is
// what to say when it has none.
export function ModeSetting({ title, info, mode, onMode, auto, unit, input, noAuto = "not enough data yet" }) {
  return (
    <SettingRow title={title} info={info}
      detail={mode === "manual" ? null : `Auto · ${auto != null ? `${auto} ${unit}` : noAuto}`}
      below={mode === "manual" ? input : null}>
      <ModeToggle value={mode} onChange={onMode} />
    </SettingRow>
  );
}

// Two-way Auto/Manual choice — the shared segmented Tabs, small.
export function ModeToggle({ value, onChange, disabled, labels = { auto: "Auto", manual: "Manual" } }) {
  return (
    <div className={`w-fit ${disabled ? "opacity-50 pointer-events-none" : ""}`}>
      <Tabs size="sm" value={value} onChange={onChange}
        tabs={[{ key: "auto", label: labels.auto }, { key: "manual", label: labels.manual }]} />
    </div>
  );
}

// Small red helper text; renders nothing when there's no message.
export function InlineError({ msg }) {
  if (!msg) return null;
  return <p className="text-xs text-red-600 dark:text-red-400 mt-1">{msg}</p>;
}

// Renders HR/power training zones as a compact table. `unit` is "bpm" or "W".
export function ZonesTable({ zones, unit }) {
  if (!zones?.length) return null;
  return (
    <div className="mt-2 rounded-lg border border-slate-200 dark:border-slate-700 overflow-hidden text-xs">
      <table className="w-full">
        <thead>
          <tr className="bg-slate-50 dark:bg-slate-800/60 text-slate-500 dark:text-slate-400">
            <th className="text-left px-2.5 py-1.5 font-medium">Zone</th>
            <th className="text-left px-2.5 py-1.5 font-medium">Name</th>
            <th className="text-right px-2.5 py-1.5 font-medium">Range</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
          {zones.map(z => (
            <tr key={z.number} className="text-slate-700 dark:text-slate-300">
              <td className="px-2.5 py-1 font-semibold text-slate-500">Z{z.number}</td>
              <td className="px-2.5 py-1">{z.name}</td>
              <td className="px-2.5 py-1 text-right tabular-nums">
                {z.min_bpm != null
                  ? `${z.min_bpm}${z.max_bpm != null ? `–${z.max_bpm}` : "+"} ${unit}`
                  : z.min_watts != null
                    ? `${z.min_watts}${z.max_watts != null ? `–${z.max_watts}` : "+"} ${unit}`
                    : "—"
                }
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
