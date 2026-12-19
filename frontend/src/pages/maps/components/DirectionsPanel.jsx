// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// The directions card (useDirections): stops, a mode per chip with its time,
// the chosen route's summary and its turns. It sits in the top-left slot the
// point-info card uses; the two never show together. "Save as track" hands
// the line to the track editor, which is how a planned route reaches the
// watch. "Open on phone" sends the stops for the phone to offer and navigate.
import { useMemo, useState } from "react";
import { DndContext, closestCenter, PointerSensor, useSensor, useSensors } from "@dnd-kit/core";
import { SortableContext, verticalListSortingStrategy, useSortable } from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import Tabs from "../../../components/ui/Tabs";
import Switch from "../../../components/ui/Switch";
import ElevationProfileCard from "./ElevationProfileCard";
import { profileOf } from "../utils/mapItems";
import { MODES, arrivalText, fmtLeg, fmtTravel, fmtTravelShort, refusalText, stepText, timeSource } from "../utils/directions";
import { stopLetter } from "../hooks/useDirections";
import StopField from "./StopField";

// The turn arrow's rotation per maneuver, from straight up.
const TURN_DEG = {
  turn_left: -90, turn_right: 90, turn_slight_left: -45, turn_slight_right: 45,
  turn_sharp_left: -135, turn_sharp_right: 135, keep_left: -20, keep_right: 20,
  off_ramp_left: -30, off_ramp_right: 30, u_turn_left: 180, u_turn_right: 180, straight: 0,
};

function ManeuverIcon({ type }) {
  const cls = "w-4 h-4 shrink-0 text-slate-500 dark:text-slate-400";
  if (type === "depart") {
    return <svg className={cls} viewBox="0 0 24 24"><circle cx="12" cy="12" r="5" fill="none" stroke="currentColor" strokeWidth={2.5} /></svg>;
  }
  if (type === "arrive") {
    return (
      <svg className={cls} fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
        <path strokeLinecap="round" strokeLinejoin="round" d="M15 10.5a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z" />
        <path strokeLinecap="round" strokeLinejoin="round" d="M19.5 10.5c0 7.142-7.5 11.25-7.5 11.25S4.5 17.642 4.5 10.5a7.5 7.5 0 1 1 15 0Z" />
      </svg>
    );
  }
  if (type === "roundabout") {
    return (
      <svg className={cls} fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
        <circle cx="12" cy="12" r="5" /><path strokeLinecap="round" d="M12 17v5M16 8l4-4m0 0h-3m3 0v3" />
      </svg>
    );
  }
  return (
    <svg className={cls} style={{ transform: `rotate(${TURN_DEG[type] ?? 0}deg)` }}
         fill="none" stroke="currentColor" strokeWidth={2.2} viewBox="0 0 24 24">
      <path strokeLinecap="round" strokeLinejoin="round" d="M12 20V5m0 0-6 6m6-6 6 6" />
    </svg>
  );
}

function stopLabel(i, n) {
  if (i === 0) return "Start";
  if (i === n - 1) return "Destination";
  return `Stop ${stopLetter(i)}`;
}

// One stop's row, moved by the handle on its left as the workout builder's
// rows are (BlockStructure): lifted while held, and the others slide aside.
// The handle alone starts a drag, so the field still takes clicks and
// selections. The letters stay in order: they name places in the list (A is
// where the trip starts), not the places that fill them.
function StopRow({ id, children }) {
  const { attributes, listeners, setNodeRef, setActivatorNodeRef, transform, transition, isDragging } =
    useSortable({ id });
  const t = transform && isDragging ? { ...transform, scaleX: 1.03, scaleY: 1.03 } : transform;
  return (
    <li ref={setNodeRef}
      style={{ transform: CSS.Transform.toString(t), transition, zIndex: isDragging ? 50 : undefined, position: "relative" }}
      className={`flex items-start gap-1.5 rounded-lg ${isDragging ? "shadow-xl bg-white dark:bg-slate-900" : ""}`}>
      <button ref={setActivatorNodeRef} {...listeners} {...attributes} title="Drag to reorder"
        aria-label="Drag to reorder"
        className="mt-1 text-sm text-slate-400 hover:text-slate-600 cursor-grab active:cursor-grabbing select-none touch-none">⠿</button>
      {children}
    </li>
  );
}

// The letter beside the field already says which stop it is.
const PLACEHOLDER = "Search, or click the map";

export default function DirectionsPanel({ dir, imperial, onClose, onSaveTrack }) {
  const { stops, doc, error, loading, results, mode } = dir;
  const lastName = stops[stops.length - 1]?.name || "";
  const profile = useMemo(() => (doc ? profileOf(doc.geometry.coordinates) : null), [doc]);
  const [turnsOpen, setTurnsOpen] = useState(false);
  const sensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 3 } }));
  const ids = dir.stopIds;
  const onDragEnd = ({ active, over }) => {
    if (over && active.id !== over.id) dir.moveStop(ids.indexOf(active.id), ids.indexOf(over.id));
  };

  const modeTabs = MODES.map((m) => {
    const r = results[m.key];
    const sub = !dir.ready ? "" : r?.doc ? fmtTravelShort(r.doc.summary.duration_s) : r?.loading ? "…" : r?.error ? "—" : "";
    return {
      key: m.key,
      label: (
        <span className="flex flex-col items-center leading-tight">
          <span>{m.label}</span>
          {sub && <span className="text-[10px] font-normal opacity-80 whitespace-nowrap">{sub}</span>}
        </span>
      ),
    };
  });

  return (
    <div className="absolute top-16 left-3 z-10 w-[320px] max-h-[calc(100%-5rem)] flex flex-col
                    bg-white dark:bg-slate-900 rounded-xl shadow-lg border border-slate-200 dark:border-slate-700 text-sm">
      <div className="flex items-center justify-between gap-2 px-2.5 py-2 border-b border-slate-100 dark:border-slate-800">
        <span className="font-semibold text-slate-800 dark:text-slate-100">Directions</span>
        <button onClick={onClose} className="icon-btn shrink-0" title="Close">
          <svg className="w-4 h-4" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
          </svg>
        </button>
      </div>

      <div className="px-2.5 py-2 space-y-2.5 overflow-y-auto">
        {/* Stops, in order. */}
        <div className="flex gap-1.5">
          <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={onDragEnd}>
            <SortableContext items={ids} strategy={verticalListSortingStrategy}>
              <ol className="flex-1 min-w-0 space-y-1">
                {stops.map((s, i) => (
                  <StopRow key={ids[i]} id={ids[i]}>
                    <span className="directions-stop directions-stop-inline mt-1">{stopLetter(i)}</span>
                    <StopField
                      stop={s} placeholder={PLACEHOLDER} label={stopLabel(i, stops.length)}
                      search={dir.searchStops} onPick={(stop) => dir.pickStop(i, stop)} onClear={() => dir.setStop(i, null)}
                    />
                    {(s || stops.length > 2) && (
                      <button className="icon-btn icon-btn-sm mt-0.5" title="Remove" onClick={() => dir.removeStop(i)}>
                        <svg fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
                          <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
                        </svg>
                      </button>
                    )}
                  </StopRow>
                ))}
              </ol>
            </SortableContext>
          </DndContext>
          <button className="icon-btn icon-btn-sm self-center" title="Reverse the stops" onClick={dir.reverse}>
            <svg fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" d="M3 7.5 7.5 3m0 0L12 7.5M7.5 3v13.5m13.5 0L16.5 21m0 0L12 16.5m4.5 4.5V7.5" />
            </svg>
          </button>
        </div>
        {stops.every(Boolean) && (
          <button className="btn btn-neutral btn-sm" onClick={dir.addStop}>Add stop</button>
        )}

        <Tabs tabs={modeTabs} value={mode} onChange={dir.setMode} stretch size="sm" label="Travel mode" />
        {mode === "overland" && (
          <label className="flex items-center justify-between gap-2 text-[12px] text-slate-600 dark:text-slate-300">
            Allow 4×4 tracks
            <Switch small checked={dir.allow4x4} onChange={dir.setAllow4x4} label="Allow 4×4 tracks" />
          </label>
        )}

        {loading && <div className="flex items-center gap-2 text-[12px] text-slate-500"><span className="spinner" /> Finding a route…</div>}
        {error && <div className="alert-error">{refusalText(error)}</div>}

        {doc && (
          <>
            <div>
              <div className="flex items-baseline gap-2">
                <span className="text-lg font-semibold text-slate-800 dark:text-slate-100">{fmtTravel(doc.summary.duration_s)}</span>
                <span className="text-slate-500 dark:text-slate-400">{fmtLeg(doc.summary.distance_m, imperial)}</span>
                <span className="ml-auto text-[12px] text-slate-600 dark:text-slate-300 whitespace-nowrap">
                  {arrivalText(doc.summary.duration_s)}
                </span>
              </div>
              <div className="text-[11px] text-slate-500 dark:text-slate-400">
                ↑ {fmtLeg(doc.summary.ascent_m, imperial)} · ↓ {fmtLeg(doc.summary.descent_m, imperial)}
                {" · "}{timeSource(doc.summary.duration_source, doc.mode)}
              </div>
            </div>
            <ElevationProfileCard profile={profile} imperial={imperial} grade height={110} onScrub={dir.scrub} />
            <div className="flex gap-1.5">
              <button className="btn btn-tonal btn-sm flex-1" onClick={() => onSaveTrack(doc)}>Save as track</button>
              <button className="btn btn-neutral btn-sm flex-1" onClick={dir.sendToPhone}
                      disabled={dir.sent === "sending" || dir.sent === "sent"}>
                {dir.sent === "sent" ? "Sent to phone" : "Open on phone"}
              </button>
            </div>
            {dir.sent === "sent" && (
              <div className="text-[11px] text-slate-500 dark:text-slate-400">
                Your phone shows it within seconds while Tracks is open there, otherwise the next time it opens.
              </div>
            )}
            {dir.sent === "failed" && <div className="alert-error">Could not send the route. Try again.</div>}

            {/* Collapsed until asked for: the summary, the profile and the two
                actions are what most people want from a route, and a long
                list of turns pushes them off a laptop screen. */}
            <button
              className="-mx-2.5 px-2.5 py-1 flex items-center gap-1.5 text-left text-[12px] font-medium
                         text-slate-600 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-800/60 rounded"
              onClick={() => setTurnsOpen((o) => !o)}
              aria-expanded={turnsOpen}
            >
              <svg className={`w-3.5 h-3.5 transition-transform ${turnsOpen ? "rotate-90" : ""}`} viewBox="0 0 24 24"
                   fill="none" stroke="currentColor" strokeWidth={2.5} aria-hidden="true">
                <path d="M9 6l6 6-6 6" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
              Turn-by-turn
              <span className="text-slate-400 font-normal">· {doc.steps.length} steps</span>
            </button>
            {turnsOpen && <ol className="divide-y divide-slate-100 dark:divide-slate-800 -mx-2.5">
              {doc.steps.map((step, k) => (
                <li key={k}>
                  <button
                    onClick={() => dir.showStep(k)}
                    className={`w-full flex items-start gap-2 px-2.5 py-1.5 text-left hover:bg-slate-50 dark:hover:bg-slate-800/60
                                ${dir.stepAt === k ? "bg-accent-50 dark:bg-accent-900/20" : ""}`}
                  >
                    <ManeuverIcon type={step.maneuver.type} />
                    <span className="flex-1 min-w-0 text-[12px] text-slate-700 dark:text-slate-200">
                      {stepText(step, { arriveAt: lastName })}
                    </span>
                    {step.maneuver.type !== "arrive" && (
                      <span className="text-[11px] text-slate-400 whitespace-nowrap">{fmtLeg(step.distance_m, imperial)}</span>
                    )}
                  </button>
                </li>
              ))}
            </ol>}
          </>
        )}
      </div>
    </div>
  );
}
