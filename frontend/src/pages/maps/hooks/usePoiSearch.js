// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
import { useCallback, useEffect, useRef, useState } from "react";
import MaplibreGeocoder from "@maplibre/maplibre-gl-geocoder";
import "@maplibre/maplibre-gl-geocoder/dist/maplibre-gl-geocoder.css";
import maplibregl from "../../../lib/maplibre";
import { api } from "../../../api/client";

function getBbox(map) {
  const b = map.getBounds();
  return `${b.getWest()},${b.getSouth()},${b.getEast()},${b.getNorth()}`;
}

// A quarter of the view's width and height on each side, as the phone does
// (MapToolsViewModel.searchArea). Places just off the edge are pinned too, so
// a short pan shows pins already there rather than a strip that fills in once
// the map stops, and the nearest match is not missed for being just outside.
export const SEARCH_MARGIN = 0.25;

/** The view and SEARCH_MARGIN of it on every side, as "w,s,e,n", clamped to the world. */
export function searchBbox(map) {
  const b = map.getBounds();
  const w = b.getWest(), s = b.getSouth(), e = b.getEast(), n = b.getNorth();
  // West past east is a view across the antimeridian; it is left whole.
  const dx = e >= w ? (e - w) * SEARCH_MARGIN : 0;
  const dy = (n - s) * SEARCH_MARGIN;
  return [Math.max(w - dx, -180), Math.max(s - dy, -85), Math.min(e + dx, 180), Math.min(n + dy, 85)].join(",");
}

// The server caps `limit` at 50 and answers an in-view category with up to
// CAP regardless. Asking for CAP itself was refused outright (422), and the
// refusal was swallowed, so no category was ever marked.
const IN_VIEW_LIMIT = 50;

/** Everything of a category in and around the view: the pins. */
export async function fetchMarks(map, query) {
  return api.searchPoi(query, IN_VIEW_LIMIT, searchBbox(map), { inView: true });
}

/**
 * `ask`, but an answer overtaken by a newer question resolves to the newer
 * answer instead. The geocoder shows answers in the order they arrive, so a
 * slow answer for "sta" landing after the one for "starbucks" put the older
 * list back under the newer text.
 */
export function newestOnly(ask) {
  let newest = null;
  return (...args) => {
    const out = ask(...args).then((value) => (out === newest ? value : newest));
    newest = out;
    return out;
  };
}

async function searchPoi(map, query, limit) {
  try {
    const bbox = getBbox(map);
    const data = await api.searchPoi(query, limit, bbox);
    if (data?.type === "FeatureCollection" && Array.isArray(data.features)) {
      return data;
    }
    return { type: "FeatureCollection", features: [] };
  } catch {
    return { type: "FeatureCollection", features: [] };
  }
}

export const SEARCH_PIN_LAYER = "search_results_pin";
const SRC = "search_results";
const PIN_IMAGE = "search_results_pin";
const EMPTY = { type: "FeatureCollection", features: [] };
// About five metres: wider than the tiles' rounding, narrower than two places.
const PICK_TOLERANCE_DEG = 5e-5;
/** The server's cap on one view's markers; reaching it means "zoom in for the rest". */
const CAP = 300;

// A map pin, its point at the bottom centre: red, white-edged, a white eye.
// Drawn here rather than shipped in the sprite, which is the basemap's and
// is rebuilt with it. Pins rather than the dots these were: a pin's point is
// the place, and it reads as "a result" where a red dot read as one more map
// symbol. The phone draws the same (MapScreen.searchPin).
function pinImage(ratio) {
  const w = Math.round(22 * ratio), h = Math.round(30 * ratio);
  const canvas = document.createElement("canvas");
  canvas.width = w; canvas.height = h;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  const edge = 1.5 * ratio, r = w / 2 - edge, cx = w / 2, cy = r + edge;
  ctx.beginPath();
  ctx.arc(cx, cy, r, 0, Math.PI * 2);
  ctx.moveTo(cx - r * 0.62, cy + r * 0.78);
  ctx.lineTo(cx, h - edge);
  ctx.lineTo(cx + r * 0.62, cy + r * 0.78);
  ctx.closePath();
  ctx.lineJoin = "round";
  ctx.lineWidth = edge * 2;
  ctx.strokeStyle = "#ffffff";
  ctx.stroke();
  ctx.fillStyle = "#dc2626";
  ctx.fill();
  ctx.beginPath();
  ctx.arc(cx, cy, r * 0.38, 0, Math.PI * 2);
  ctx.fillStyle = "#ffffff";
  ctx.fill();
  return { image: ctx.getImageData(0, 0, w, h), ratio };
}

// The search box (top-left). Names, coordinates and street corners go through
// the geocoder's own list. A *category* — "campgrounds", "restaurants", "gas
// stations" — also pins every match in and around the view as it is typed,
// the way a map search does, and the pins follow the map as it moves until
// the search is cleared or replaced. A result picked from the list, or a pin
// clicked on the map, opens that place (`onPick`, and usePointInfo for pins).
//
// The geocoder's text box. The control keeps its element as `container`;
// this read `_container`, a name it no longer has, so from the library update
// (1.9 to 1.10) the box was never found: typing stopped putting the place card
// away, and Enter stopped marking every match. `_container` is still read in
// case a version brings it back. SearchPins.test.js checks this against the
// real control, which the other search tests mock.
export function geocoderInput(geocoder) {
  const root = geocoder?.container || geocoder?._container;
  return root?.querySelector?.("input") ?? null;
}

// `onTyping` is told when the person starts typing, so the place-details
// panel, which sits right under the box, gets out of the way of the results.
export function usePoiSearch(map, ready, { onTyping, onPick } = {}) {
  const [marked, setMarked] = useState(null);   // { category, count } | null
  const onTypingRef = useRef(onTyping);
  onTypingRef.current = onTyping;
  const onPickRef = useRef(onPick);
  onPickRef.current = onPick;
  const highlightRef = useRef(() => {});

  useEffect(() => {
    if (!ready || !map) return undefined;
    let category = null;      // the query whose matches are marked
    let req = 0;
    let moveTimer = null;
    let shown = EMPTY;
    let picked = null;        // [lng, lat] of the pin whose place is open

    const ensureLayers = () => {
      try {
        if (!map.hasImage(PIN_IMAGE)) {
          const pin = pinImage(window.devicePixelRatio || 1);
          if (pin) map.addImage(PIN_IMAGE, pin.image, { pixelRatio: pin.ratio });
        }
        if (!map.getSource(SRC)) map.addSource(SRC, { type: "geojson", data: shown });
        if (!map.getLayer(SEARCH_PIN_LAYER)) {
          map.addLayer({
            id: SEARCH_PIN_LAYER, type: "symbol", source: SRC,
            layout: {
              "icon-image": PIN_IMAGE,
              "icon-anchor": "bottom",
              "icon-size": ["case", ["boolean", ["get", "picked"], false], 1.35, 1],
              "icon-allow-overlap": true,
              "icon-ignore-placement": true,
              "symbol-sort-key": ["case", ["boolean", ["get", "picked"], false], 1, 0],
              // Named explicitly: a font stack the glyph endpoint does not
              // serve renders no text at all.
              "text-font": ["Noto Sans Regular"],
              "text-field": ["get", "name"],
              "text-size": 11,
              "text-anchor": "top",
              "text-offset": [0, 0.3],
              "text-optional": true,
            },
            paint: { "text-color": "#991b1b", "text-halo-color": "#ffffff", "text-halo-width": 1.4 },
          });
        }
      } catch { /* style mid-reload; styledata re-adds */ }
    };

    const draw = () => {
      ensureLayers();
      // The nearest pin to the open place, within a few metres: a clicked
      // pin's point comes back from the rendered tiles rounded to their grid,
      // so it is near its pin rather than equal to it.
      let best = -1, bestD = PICK_TOLERANCE_DEG ** 2;
      if (picked) shown.features.forEach((f, i) => {
        const [lng, lat] = f.geometry?.coordinates || [];
        const d = (lng - picked[0]) ** 2 + (lat - picked[1]) ** 2;
        if (d <= bestD) { best = i; bestD = d; }
      });
      const features = shown.features.map((f, i) =>
        ({ ...f, properties: { ...(f.properties || {}), picked: i === best } }));
      try { map.getSource(SRC)?.setData({ type: "FeatureCollection", features }); } catch { /* not ready */ }
    };
    const show = (fc) => { shown = fc; draw(); };
    highlightRef.current = (lngLat) => {
      picked = lngLat ? [lngLat.lng, lngLat.lat] : null;
      draw();
    };

    const clear = () => {
      category = null;
      req++;
      show(EMPTY);
      setMarked(null);
    };

    // Ask for everything of the category around the view; anything else clears the marks.
    const markAll = async (query) => {
      const id = ++req;
      let data;
      try { data = await fetchMarks(map, query); } catch { return; }
      if (id !== req) return;
      if (!data?.category) { clear(); return; }
      category = query;
      show({ type: "FeatureCollection", features: data.features || [] });
      setMarked({ category: data.category, count: (data.features || []).length, place: data.place?.name ?? null });
    };

    // The list's answer says whether the query is a category; one that is gets
    // pinned straight away, and one that is not unpins the last.
    const listed = (query, data) => {
      if (data?.category) { if (query !== category) markAll(query); }
      else if (category) clear();
      return data;
    };

    const ask = newestOnly((query, limit) => searchPoi(map, query, limit).then((data) => ({ query, data })));
    const answer = async (query, limit) => {
      const got = await ask(query, limit);
      return listed(got.query.trim(), got.data);
    };

    const geocoder = new MaplibreGeocoder(
      {
        // Suggestions: lightweight, small limit
        getSuggestions: (config) => answer(config.query, 5),
        // Forward geocode: full result, larger limit
        forwardGeocode: (config) => answer(config.query, 10),
      },
      {
        maplibregl,
        // A pick opens that place (onPick) with its own marker; the
        // geocoder's would be a second one on the same spot.
        marker: false,
        flyTo: false,
        showResultMarkers: false,
        // Kept, not cleared, when the box loses focus: the map's canvas takes
        // focus on a click, so clearing on blur cleared a category's pins on
        // the very click meant to pick one. The × clears it.
        clearOnBlur: false,
        debounceSearch: 300,
        showResultsWhileTyping: true,
        minLength: 2,
      }
    );

    map.addControl(geocoder, "top-left");

    const input = geocoderInput(geocoder);
    if (!input) console.warn("map search: the geocoder's text box was not found; typing will not close the place card");
    if (input) input.placeholder = "Search places, or “campgrounds”…";
    const onKey = (e) => {
      if (e.key === "Enter" && input.value.trim().length >= 2) markAll(input.value.trim());
    };
    const onInput = () => {
      onTypingRef.current?.();
      if (!input.value.trim()) clear();
    };
    input?.addEventListener("keydown", onKey);
    input?.addEventListener("input", onInput);
    geocoder.on("clear", clear);
    geocoder.on("result", (e) => {
      const [lng, lat] = e.result?.geometry?.coordinates || [];
      if (lng == null || lat == null) return;
      onPickRef.current?.({ lng, lat }, e.result?.properties?.name || e.result?.text || "");
    });

    // The marks follow the map: a pan or zoom asks again for what is in view.
    const onMove = () => {
      if (!category) return;
      clearTimeout(moveTimer);
      moveTimer = setTimeout(() => markAll(category), 350);
    };
    map.on("moveend", onMove);
    map.on("styledata", ensureLayers);

    return () => {
      clearTimeout(moveTimer);
      input?.removeEventListener("keydown", onKey);
      input?.removeEventListener("input", onInput);
      map.off("moveend", onMove);
      map.off("styledata", ensureLayers);
      try { map.removeControl(geocoder); } catch { /* gone */ }
      highlightRef.current = () => {};
      try { map.removeLayer(SEARCH_PIN_LAYER); } catch { /* gone */ }
      try { map.removeSource(SRC); } catch { /* gone */ }
    };
  }, [ready, map]);

  // Which pin's place is open, so it stands out: usePointInfo's point.
  const highlight = useCallback((lngLat) => highlightRef.current(lngLat), []);

  return { marked, capped: marked != null && marked.count >= CAP, highlight };
}
