// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// One directions stop as a search field, as a map app's are: type an
// address, a place, a category ("cafe") or coordinates and pick from the
// suggestions, or leave it and click the map. The search is the map's own
// (`search`, /maps/poi/search near the view), so a stop finds exactly what
// the search box would.
//
// What is typed stays a draft until a suggestion is picked: a half-typed
// name is not a place, and routing to whatever the first match happened to
// be would plan a trip nobody asked for. Emptying the field empties the
// stop, so the next map click fills it — that is how a filled stop is moved
// by clicking. Leaving the field (Escape, or clicking away) puts back what
// the stop holds.
//
// The suggestions are drawn in the card under the field rather than in a
// popover: the card scrolls, and a portalled list would sit over the map
// while its field scrolled away beneath it.
import { useEffect, useRef, useState } from "react";

// Long enough that a word typed at speed asks once, short enough to feel live.
const DEBOUNCE_MS = 250;
const MIN_CHARS = 2;

const coords = (s) => `${s.lat.toFixed(5)}, ${s.lng.toFixed(5)}`;

/** What a filled stop reads as in its field. */
export const stopText = (s) => (s ? (s.name || coords(s)) : "");

/** A search result as a stop, or null when it has no point. */
export function stopOf(feature) {
  const [lng, lat] = feature?.geometry?.coordinates || feature?.center || [];
  if (typeof lng !== "number" || typeof lat !== "number") return null;
  const p = feature.properties || {};
  return { lng, lat, name: p.name || feature.text || feature.place_name || "" };
}

/** The line under a suggestion: what it is, and the town it is in. */
export function detail(feature) {
  const p = feature?.properties || {};
  return [p.category, p.context].filter(Boolean).join(" · ");
}

export default function StopField({ stop, placeholder, label, search, onPick, onClear }) {
  const [draft, setDraft] = useState(null);       // text being typed, or null when showing the stop
  const [hits, setHits] = useState([]);
  const [busy, setBusy] = useState(false);
  const [at, setAt] = useState(0);                 // highlighted suggestion
  const req = useRef(0);

  // A stop set from elsewhere (a map click, a drag, Reverse) replaces any
  // draft: the field shows what the stop now is.
  useEffect(() => { setDraft(null); setHits([]); }, [stop]);

  useEffect(() => {
    const q = draft?.trim() || "";
    const id = ++req.current;
    if (q.length < MIN_CHARS) { setHits([]); setBusy(false); return undefined; }
    setBusy(true);
    const t = setTimeout(async () => {
      let found = [];
      try { found = (await search(q)).map((f) => ({ f, stop: stopOf(f) })).filter((h) => h.stop); }
      catch { /* offline or refused: no suggestions, the map still works */ }
      if (id !== req.current) return;
      setHits(found);
      setAt(0);
      setBusy(false);
    }, DEBOUNCE_MS);
    return () => clearTimeout(t);
  }, [draft, search]);

  const cancel = () => { req.current++; setDraft(null); setHits([]); setBusy(false); };
  const pick = (h) => { cancel(); onPick(h.stop); };

  const onChange = (e) => {
    const v = e.target.value;
    setDraft(v);
    if (!v.trim() && stop) onClear();
  };
  const onKeyDown = (e) => {
    if (e.key === "ArrowDown" && hits.length) { e.preventDefault(); setAt((a) => (a + 1) % hits.length); }
    else if (e.key === "ArrowUp" && hits.length) { e.preventDefault(); setAt((a) => (a - 1 + hits.length) % hits.length); }
    else if (e.key === "Enter" && hits.length) { e.preventDefault(); pick(hits[Math.min(at, hits.length - 1)]); }
    else if (e.key === "Escape") { cancel(); e.currentTarget.blur(); }
  };

  const open = draft != null && draft.trim().length >= MIN_CHARS;
  return (
    <div className="flex-1 min-w-0">
      <input
        className="field field-sm"
        value={draft ?? stopText(stop)}
        placeholder={placeholder}
        aria-label={label}
        title={stop ? coords(stop) : undefined}
        onChange={onChange}
        onKeyDown={onKeyDown}
        onFocus={(e) => e.target.select()}
        onBlur={cancel}
        autoComplete="off"
        spellCheck={false}
      />
      {open && (
        <ul role="listbox" aria-label={`Suggestions for ${label}`}
            className="mt-1 rounded-md border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 shadow-sm overflow-hidden">
          {hits.map((h, k) => (
            <li key={`${h.f.id ?? k}`} role="option" aria-selected={k === at}
                // mousedown, not click: the field's blur comes first and clears the list.
                onMouseDown={(e) => { e.preventDefault(); pick(h); }}
                onMouseEnter={() => setAt(k)}
                className={`px-2 py-1 cursor-pointer ${k === at ? "bg-accent-50 dark:bg-accent-900/30" : ""}`}>
              <div className="text-[12px] text-slate-700 dark:text-slate-200 truncate">{h.stop.name || coords(h.stop)}</div>
              {detail(h.f) && (
                <div className="text-[10.5px] text-slate-500 dark:text-slate-400 truncate">{detail(h.f)}</div>
              )}
            </li>
          ))}
          {!hits.length && (
            <li className="px-2 py-1 text-[11px] text-slate-500 dark:text-slate-400">
              {busy ? "Searching…" : "Nothing found — click the map to place it"}
            </li>
          )}
        </ul>
      )}
    </div>
  );
}
