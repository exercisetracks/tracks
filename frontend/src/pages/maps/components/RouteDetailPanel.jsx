// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
import { useEffect, useState } from "react";
import { api } from "../../../api/client";
import ElevationProfileCard from "./ElevationProfileCard";

// Long-trail detail sheet: opened by clicking a trail/section in the point-info
// panel. Shows the parent trail's identity, its sections (click to switch), and an
// elevation profile + distance/gain/loss for the selected section — geometry and
// distances come from the per-route index, elevation is DEM-sampled on demand.
// The elevation chart itself is the shared ElevationProfileCard.

export default function RouteDetailPanel({ routeId, sectionId, imperial, onClose, rightInset }) {
  const [detail, setDetail] = useState(null);
  const [activeSection, setActiveSection] = useState(sectionId || null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(false);

  // Reset selection when a different trail is opened.
  useEffect(() => { setActiveSection(sectionId || null); }, [routeId, sectionId]);

  useEffect(() => {
    if (!routeId) return;
    let cancelled = false;
    setLoading(true); setError(false);
    api.getRouteDetail(routeId, activeSection)
      .then((d) => { if (!cancelled) { setDetail(d); setActiveSection(d.selected_section || null); setLoading(false); } })
      .catch(() => { if (!cancelled) { setError(true); setLoading(false); } });
    return () => { cancelled = true; };
  }, [routeId, activeSection]);

  if (!routeId) return null;

  const km = (m) => m == null ? "—" : (imperial ? `${(m / 1609.34).toFixed(1)} mi` : `${(m / 1000).toFixed(1)} km`);
  const ft = (m) => m == null ? "—" : (imperial ? `${Math.round(m * 3.28084).toLocaleString()} ft` : `${Math.round(m).toLocaleString()} m`);
  const prof = detail?.profile;
  const sections = detail?.sections || [];
  const curName = detail?.selected_name || sections.find((s) => s.id === activeSection)?.name;

  return (
    // Outer wrapper spans the width but is click-through (pointer-events-none) so
    // the bottom-left/right corners stay interactive; only the centered card itself
    // captures clicks and carries the background.
    <div className="absolute bottom-0 inset-x-0 z-30 flex justify-center pointer-events-none" style={rightInset != null ? { right: rightInset } : undefined}>
      <div className="pointer-events-auto w-full max-w-200 mx-2 px-3.5 py-2
                      bg-white/80 dark:bg-slate-900/80 backdrop-blur-md
                      border border-b-0 border-slate-200/80 dark:border-slate-700/80 rounded-t-xl
                      shadow-[0_-4px_20px_rgba(0,0,0,0.10)]">
        {/* Header */}
        <div className="flex items-center justify-between gap-3 mb-1.5">
          <div className="flex items-center gap-2 min-w-0">
            <span className="px-1.5 py-0.5 rounded text-[11px] font-bold text-white shrink-0"
                  style={{ backgroundColor: detail?.color || "#666" }}>
              {detail?.abbr || "···"}
            </span>
            <div className="min-w-0">
              <div className="font-semibold text-slate-800 dark:text-slate-100 truncate">
                {detail?.name || (loading ? "Loading…" : "Trail")}
              </div>
              {curName && curName !== detail?.name && (
                <div className="text-[11px] text-slate-500 dark:text-slate-400 truncate">{curName}</div>
              )}
            </div>
          </div>
          <div className="flex items-center gap-3 shrink-0 text-[12px] text-slate-600 dark:text-slate-300">
            {prof && (
              <>
                <span title="section length">{km(prof.distance_m)}</span>
                <span className="text-emerald-600 dark:text-emerald-400" title="elevation gain">↑{ft(prof.gain_m)}</span>
                <span className="text-rose-500 dark:text-rose-400" title="elevation loss">↓{ft(prof.loss_m)}</span>
              </>
            )}
            {detail?.distance_m != null && (
              <span className="text-slate-400" title="full trail length">· {km(detail.distance_m)} total</span>
            )}
            <button onClick={onClose} className="icon-btn">×</button>
          </div>
        </div>

        {error ? (
          <div className="h-[120px] flex items-center justify-center text-xs text-slate-400">
            Couldn’t load trail details.
          </div>
        ) : (
          <ElevationProfileCard profile={prof} imperial={imperial} />
        )}

        {/* Section chips: the official sections in trail order, a label where
            each group (state, region) begins, then the alternates apart. A
            section OpenStreetMap does not have yet is listed so the trail reads
            whole, but cannot be opened: there is no line to profile. */}
        {sections.length > 1 && (
          <>
            <SectionRow items={sections.filter((s) => !s.alternate)} activeSection={activeSection}
              onPick={setActiveSection} km={km} />
            {sections.some((s) => s.alternate) && (
              <SectionRow label="Alternates" items={sections.filter((s) => s.alternate)}
                activeSection={activeSection} onPick={setActiveSection} km={km} />
            )}
          </>
        )}
      </div>
    </div>
  );
}

// One scrolling row of section pills, with a small label wherever the group
// changes. The length shown is the mapped one; when the trail's own figure
// differs by more than a tenth, both are given, so a gap in the map reads as a
// gap rather than as a short section.
export function SectionRow({ label, items, activeSection, onPick, km }) {
  return (
    <div className="mt-1.5 flex items-center gap-1 overflow-x-auto pb-1 -mx-1 px-1">
      {label && <span className="field-label shrink-0 mr-1">{label}</span>}
      {items.map((s, i) => {
        const groupStart = s.group && s.group !== items[i - 1]?.group;
        const off = s.official_m && s.distance_m
          && Math.abs(s.distance_m - s.official_m) > 0.1 * s.official_m;
        return (
          <span key={s.id} className="contents">
            {groupStart && <span className="field-label shrink-0 ml-1 mr-0.5">{s.group}</span>}
            {s.mapped === false ? (
              <button type="button" disabled className="bar-pill shrink-0 opacity-50"
                title="Not in OpenStreetMap yet">
                {s.name} <span className="opacity-60">{s.official_m ? km(s.official_m) : "unmapped"}</span>
              </button>
            ) : (
              <button type="button" aria-pressed={s.id === activeSection}
                onClick={() => onPick(s.id)} className="bar-pill shrink-0"
                title={off ? `${km(s.distance_m)} mapped of ${km(s.official_m)}` : undefined}>
                {s.name} <span className="opacity-60">{km(s.distance_m)}</span>
              </button>
            )}
          </span>
        );
      })}
    </div>
  );
}
