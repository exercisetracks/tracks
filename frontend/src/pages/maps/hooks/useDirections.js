// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// Directions on the web map: stops, the route between them, and its steps
// (POST /maps/route/directions; docs/navigation-plan.md). The web plans only
// — following a route is the phone's — so this is a preview: the line, the
// time and the turns, with each mode's time on its chip for comparison.
//
// While the panel is open a map click fills the first empty stop (point info
// is off then: the two would share one click), and a searched place does the
// same. Each stop is also a search field (StopField) that finds what the
// search box finds, near the view. Stops are draggable letters on the map, and
// reorder by the handle beside each in the card. Each change of stops asks for the chosen
// mode first, so its line draws as soon as it can, then the others for their
// chips one at a time: five routes at once would queue behind each other in
// the one routing engine anyway. An answer for stops since moved is dropped.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { arrayMove } from "@dnd-kit/sortable";
import maplibregl from "../../../lib/maplibre";
import { api } from "../../../api/client";
import { MODES, phoneRouteOf } from "../utils/directions";
import { pointAlong } from "../utils/mapItems";
import { searchBbox } from "./usePoiSearch";

const SRC = "directions-route";
const STEP_SRC = "directions-step";
const LINE = "directions-line";
const CASING = "directions-casing";
const STEP = "directions-step-dot";
const EMPTY = { type: "FeatureCollection", features: [] };
// Refusals that are the stops' doing, not the mode's: asking the other modes
// would only be refused the same way.
const FOR_EVERY_MODE = new Set(["outside_areas", "too_far", "bad_stops"]);

export const stopLetter = (i) => String.fromCharCode(65 + i);

// Each stop's place in the list has an id of its own, so a stop dragged to
// another place in the list keeps its field (and what is typed in it) and
// animates there, rather than every field below it changing what it holds.
let nextSlot = 1;
const slot = (s = null) => ({ id: nextSlot++, s });

export function useDirections(map, ready) {
  const [active, setActive] = useState(false);
  const [slots, setSlots] = useState(() => [slot(), slot()]);   // {id, s: {lng, lat, name} | null}
  const stops = useMemo(() => slots.map((x) => x.s), [slots]);
  const stopIds = useMemo(() => slots.map((x) => x.id), [slots]);
  const [mode, setMode] = useState("car");
  // On by default: overlanding is driving the tracks a car route avoids, and
  // a route that refuses them is rarely the one asked for. The switch turns
  // them off for a vehicle that should keep to graded roads.
  const [allow4x4, setAllow4x4] = useState(true);
  const [results, setResults] = useState({});         // mode → {doc} | {error} | {loading}
  const [stepAt, setStepAt] = useState(null);         // index into the chosen route's steps
  const [scrubAt, setScrubAt] = useState(null);       // [lng, lat] under the height profile's pointer
  const [sent, setSent] = useState(null);             // Open on phone: "sending" | "sent" | "failed" | null
  const markers = useRef([]);
  const reqKey = useRef("");

  const filled = stops.filter(Boolean);
  const ready2 = filled.length === stops.length && filled.length >= 2;
  const key = ready2 ? JSON.stringify([stops.map((s) => [s.lng, s.lat]), allow4x4]) : "";

  const open = useCallback((dest) => {
    setActive(true);
    setSlots([slot(), slot(dest ? { lng: dest.lng, lat: dest.lat, name: dest.name || "" } : null)]);
    setResults({});
  }, []);
  const close = useCallback(() => {
    setActive(false);
    setSlots([slot(), slot()]);
    setResults({});
    setStepAt(null);
  }, []);

  /** A place picked on the map or from search: the first empty stop, if any. */
  const fillNext = useCallback((lngLat, name = "") => {
    setSlots((cur) => {
      const i = cur.findIndex((x) => x.s == null);
      if (i < 0) return cur;
      return cur.map((x, k) => (k === i ? { ...x, s: { lng: lngLat.lng, lat: lngLat.lat, name } } : x));
    });
  }, []);
  const setStop = useCallback((i, stop) => setSlots((cur) => cur.map((x, k) => (k === i ? { ...x, s: stop } : x))), []);
  const addStop = useCallback(() => setSlots((cur) => [...cur, slot()]), []);
  const removeStop = useCallback((i) => setSlots((cur) => (cur.length > 2
    ? cur.filter((_, k) => k !== i) : cur.map((x, k) => (k === i ? { ...x, s: null } : x)))), []);
  const reverse = useCallback(() => setSlots((cur) => [...cur].reverse()), []);
  /** A stop dragged by its handle from place `from` in the list to `to`. */
  const moveStop = useCallback((from, to) => setSlots((cur) => (from === to ? cur : arrayMove(cur, from, to))), []);

  /** A stop's field: what the map's search finds for `q` near the view. */
  const searchStops = useCallback(async (q) => {
    if (!map) return [];
    const data = await api.searchPoi(q, 6, searchBbox(map));
    return Array.isArray(data?.features) ? data.features : [];
  }, [map]);
  /** A stop picked from its field. One off screen is brought into view: the
   *  route is fitted only once every stop is filled, and until then a typed
   *  stop would land somewhere nobody can see it. */
  const pickStop = useCallback((i, stop) => {
    setStop(i, stop);
    if (map && !map.getBounds().contains([stop.lng, stop.lat])) {
      map.easeTo({ center: [stop.lng, stop.lat], zoom: Math.max(map.getZoom(), 13), duration: 600 });
    }
  }, [map, setStop]);

  // Map clicks fill stops while the panel is open.
  useEffect(() => {
    if (!ready || !map || !active) return undefined;
    const onClick = (e) => {
      const oe = e.originalEvent;
      if (oe && (oe.ctrlKey || oe.metaKey)) return;
      fillNext(e.lngLat);
    };
    map.on("click", onClick);
    return () => map.off("click", onClick);
  }, [ready, map, active, fillNext]);

  // The stops as draggable letters.
  useEffect(() => {
    markers.current.forEach((m) => m.remove());
    markers.current = [];
    if (!ready || !map || !active) return undefined;
    stops.forEach((s, i) => {
      if (!s) return;
      const el = document.createElement("div");
      el.className = "directions-stop";
      el.textContent = stopLetter(i);
      el.title = "Drag to move";
      const m = new maplibregl.Marker({ element: el, draggable: true, anchor: "center" })
        .setLngLat([s.lng, s.lat]).addTo(map);
      // A dragged stop is no longer the named place it was.
      m.on("dragend", () => { const ll = m.getLngLat(); setStop(i, { lng: ll.lng, lat: ll.lat, name: "" }); });
      el.addEventListener("click", (e) => e.stopPropagation());
      markers.current.push(m);
    });
    return () => { markers.current.forEach((m) => m.remove()); markers.current = []; };
  }, [ready, map, active, stops, setStop]);

  // Ask for the chosen mode, then the rest for their chips.
  useEffect(() => {
    reqKey.current = key;
    setStepAt(null);
    setSent(null);
    if (!key) { setResults({}); return; }
    const body = (m) => ({
      stops: stops.map((s) => [s.lng, s.lat]), mode: m,
      options: m === "overland" ? { allow_4x4: allow4x4 } : {},
    });
    const order = [mode, ...MODES.map((m) => m.key).filter((m) => m !== mode)];
    setResults(Object.fromEntries(order.map((m) => [m, { loading: true }])));
    (async () => {
      for (const m of order) {
        let r;
        try { r = { doc: await api.directions(body(m)) }; }
        catch (err) { r = { error: err }; }
        if (reqKey.current !== key) return;
        setResults((cur) => ({ ...cur, [m]: r }));
        if (r.error && FOR_EVERY_MODE.has(r.error.code)) {
          setResults((cur) => Object.fromEntries(Object.keys(cur).map((k) => [k, cur[k].loading ? r : cur[k]])));
          return;
        }
      }
    })();
    // `mode` is left out on purpose: switching modes shows an answer already
    // asked for, it does not ask again.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  const chosen = results[mode];
  const doc = chosen?.doc || null;

  // The chosen route and its picked step on the map.
  useEffect(() => {
    if (!ready || !map) return undefined;
    const route = active && doc ? { type: "Feature", geometry: doc.geometry, properties: {} } : EMPTY;
    // The profile's pointer wins over a picked turn while it is on the chart.
    const at = !active || !doc ? null
      : scrubAt || (stepAt != null ? doc.geometry.coordinates[doc.steps[stepAt]?.at] : null);
    const dot = at ? { type: "Feature", geometry: { type: "Point", coordinates: at.slice(0, 2) }, properties: {} } : EMPTY;
    const ensure = () => {
      try {
        if (!map.getSource(SRC)) map.addSource(SRC, { type: "geojson", data: route });
        if (!map.getSource(STEP_SRC)) map.addSource(STEP_SRC, { type: "geojson", data: dot });
        if (!map.getLayer(CASING)) {
          map.addLayer({ id: CASING, type: "line", source: SRC,
            layout: { "line-cap": "round", "line-join": "round" },
            paint: { "line-color": "#ffffff", "line-width": ["interpolate", ["linear"], ["zoom"], 8, 6, 16, 11] } });
        }
        if (!map.getLayer(LINE)) {
          map.addLayer({ id: LINE, type: "line", source: SRC,
            layout: { "line-cap": "round", "line-join": "round" },
            paint: { "line-color": "#2563eb", "line-width": ["interpolate", ["linear"], ["zoom"], 8, 3.5, 16, 7] } });
        }
        if (!map.getLayer(STEP)) {
          map.addLayer({ id: STEP, type: "circle", source: STEP_SRC,
            paint: { "circle-radius": 7, "circle-color": "#ffffff", "circle-stroke-color": "#2563eb", "circle-stroke-width": 3 } });
        }
        map.getSource(SRC).setData(route);
        map.getSource(STEP_SRC).setData(dot);
      } catch { /* style mid-reload; styledata re-adds */ }
    };
    ensure();
    map.on("styledata", ensure);
    return () => map.off("styledata", ensure);
  }, [ready, map, active, doc, stepAt, scrubAt]);

  // A new route is fitted to the view, once.
  const fitted = useRef(null);
  useEffect(() => {
    if (!map || !doc || fitted.current === doc) return;
    fitted.current = doc;
    const cs = doc.geometry.coordinates;
    const b = cs.reduce((bb, c) => bb.extend([c[0], c[1]]), new maplibregl.LngLatBounds(cs[0].slice(0, 2), cs[0].slice(0, 2)));
    map.fitBounds(b, { padding: { top: 80, bottom: 80, left: 360, right: 220 }, maxZoom: 15, duration: 600 });
  }, [map, doc]);

  const showStep = useCallback((k) => {
    setStepAt(k);
    const c = doc?.geometry.coordinates[doc.steps[k]?.at];
    if (map && c) map.flyTo({ center: [c[0], c[1]], zoom: Math.max(map.getZoom(), 16) });
  }, [map, doc]);

  /** Open on phone: the stops go to the phone as a synced setting, which it offers. */
  const sendToPhone = useCallback(async () => {
    if (!ready2) return;
    setSent("sending");
    try {
      await api.updateSettings({ phone_route: phoneRouteOf(stops, mode, allow4x4) });
      setSent("sent");
    } catch {
      setSent("failed");
    }
  }, [ready2, stops, mode, allow4x4]);
  useEffect(() => { setSent(null); }, [mode]);

  /** The height profile's pointer, `km` along the route, or null when it leaves. */
  const scrub = useCallback((km) => {
    setScrubAt(km == null || !doc ? null : pointAlong(doc.geometry.coordinates, km));
  }, [doc]);

  return {
    active, open, close, stops, stopIds, fillNext, setStop, pickStop, searchStops, addStop, removeStop, reverse,
    moveStop,
    mode, setMode, allow4x4, setAllow4x4, results, doc, error: chosen?.error || null,
    loading: !!chosen?.loading, ready: ready2, stepAt, showStep, scrub, sent, sendToPhone,
  };
}
