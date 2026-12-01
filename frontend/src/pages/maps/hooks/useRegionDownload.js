// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
import { areaPolygons, unionOutline } from "../utils/areaOutline";
import { maskedTrailFilters } from "../style/layers/trails";
import { useState, useCallback, useRef, useEffect } from "react";
import { api } from "../../../api/client";
import {
  formatBytes,
  waitForTilesHealthy,
  refreshTiles, // internally lazily calls ensureDemSource once tiles are healthy
  staleMergedTile,
  retryErroredTiles,
  sameFilter,
} from "./regionDownloadUtils";
import { createStaleTileRecheck } from "./staleTileRecheck";
import { currentTileVersions, parseTileVersions, sameTileVersions } from "../tileVersions";
import { packRegions, samePackRegions } from "../style/layers/publiclands";

// Whether a /api/tiles/version answer differs from the last one. `cells` is
// the per-cell manifest, a fresh object on every answer, so it is compared by
// what it holds: compared by identity, every poll read as a change and paid
// for a health check and a refresh that found nothing to do. `publiclands`
// (the installed packs' regions) is a fresh object too, and is compared the
// same way, before the loop: absent means no pack, so an answer can change
// it by leaving it out, which a loop over the new answer's keys never sees.
export function tileVersionChanged(prev, next) {
  if (!samePackRegions(packRegions(prev), packRegions(next))) return true;
  return Object.keys(next).some((k) => (k === "cells"
    ? !sameTileVersions(parseTileVersions(prev.cells), parseTileVersions(next.cells))
    : k !== "publiclands" && next[k] !== prev[k]));
}

// The regions list, one request at a time. The map's first style waits for it
// (useMapInit, to carry the trail mask) at the moment this hook's first load
// asks for it too; sharing the request keeps the mask from costing the page
// a second one.
let regionsInFlight = null;
export function fetchRegions() {
  if (!regionsInFlight) {
    regionsInFlight = Promise.resolve()
      .then(() => api.getRegions())
      .finally(() => { regionsInFlight = null; });
  }
  return regionsInFlight;
}

// How long after an area disappears from the list to look at the tile
// versions a second time. The server rewrites the manifest just after it
// marks the area removed (map_builds.teardown), so the first look, made as
// soon as the list shows it gone, can land in between.
const REMOVAL_RECHECK_MS = 3000;

// ===========================================================================
// useRegionDownload — the region-data download orchestrator for the map page.
//
// This hook owns an imperative, stateful state machine that is intentionally
// KEPT WHOLE: draw a bbox → estimate its size → download → poll progress →
// merge/refresh tiles, plus outline overlays and cancel handling. Its effects
// and callbacks all close over the same `map`, `handlersRef`, version refs, and
// state setters, so splitting them apart would just force those refs to be
// threaded through arguments and make the code harder to follow, not easier.
//
// The genuinely decoupled pieces (size formatting + the tile-refresh / DEM-
// ensure helpers, which take `map` explicitly and touch no hook state) live in
// ./regionDownloadUtils to keep this file focused on the state machine.
//
// Sections below:
//   1. State + refs
//   2. Region list loading + adaptive poll
//   3. Download-size estimate (debounced)
//   4. Region outline overlays on the map
//   5. Tile-version watcher (post-merge refresh), and the 409 recheck
//   6. Bbox drawing: cleanup / rect rendering / draw interaction
//   7. Public actions: download / delete / highlight / zoom
// ===========================================================================
export function useRegionDownload(map) {
  // --- 1. State + refs ---------------------------------------------------
  const [drawing, setDrawing] = useState(false);
  const [bbox, setBbox] = useState(null);
  const [sizeEstimate, setSizeEstimate] = useState(null);
  // Why the server could not size the box, when it could not. Shown in place of
  // a size: a source the server cannot read used to come back as 0 bytes and
  // read as "<1 MB", and the download that followed failed with no word why.
  const [estimateError, setEstimateError] = useState(null);
  // Installed area ids at the last draw, to notice one being removed.
  const installedIdsRef = useRef(new Set());
  const [regions, setRegions] = useState([]);
  const [pending, setPending] = useState(false);
  // The saved area that already covered the last box drawn, if one did.
  const [alreadyHave, setAlreadyHave] = useState(null);
  const handlersRef = useRef({});
  const lastVersionRef = useRef(null);
  const versionPollRef = useRef(null);
  // The tile-version watcher's check, for the outline effect to call when an
  // area is removed (section 4).
  const checkVersionRef = useRef(null);
  const highlightedRef = useRef(null);
  // Whether the server's list has arrived. Until then `regions` is the empty
  // initial state, which reads as "no areas installed": masking the trails by
  // it would unmask a first style that was built masked (useMapInit), a
  // reload of the merged source for nothing, and another when the list came.
  const listedRef = useRef(false);

  // --- 2. Region list loading + adaptive poll ----------------------------
  const loadRegions = useCallback(async () => {
    try {
      const r = await fetchRegions();
      listedRef.current = true;
      setRegions(r);
    } catch {}
  }, []);

  // Poll fast while something is in flight (download/merge/delete) so progress
  // wheels appear and retire promptly; idle back to a lazy 5 minutes (a
  // download started elsewhere shows within that, and the list is fetched again
  // whenever the panel opens).
  const hasActive = regions.some((r) =>
    ["queued", "downloading", "downloading_dem", "merging", "trails", "contours", "combining", "cancelling", "deleting"].includes(r.status)
  );
  useEffect(() => {
    loadRegions();
    const iv = setInterval(loadRegions, hasActive ? 4000 : 300_000);
    return () => clearInterval(iv);
  }, [loadRegions, hasActive]);

  // --- 3. Download-size estimate (debounced) -----------------------------
  // What the area would add to the server: basemap detail and terrain read
  // from the sources' directories, trails and contours in proportion, and
  // nothing for ground already held (services/remote_estimate.py).
  // Debounced so it only fires when the user pauses dragging the rectangle.
  useEffect(() => {
    if (!drawing || !bbox) return;
    const [w, s, e, n] = bbox;
    setEstimateError(null);
    if (w === e || s === n) { setSizeEstimate(null); return; }
    setSizeEstimate("…");
    let live = true;
    const t = setTimeout(async () => {
      try {
        const { bytes } = await api.estimateRegion(bbox);
        if (live) setSizeEstimate(formatBytes(bytes));
      } catch (err) {
        if (!live) return;
        setSizeEstimate(null);
        setEstimateError(err?.message || "The server could not size this area");
      }
    }, 250);
    return () => { live = false; clearTimeout(t); };
  }, [bbox, drawing]);

  // --- 4. Region outline overlays on the map -----------------------------
  useEffect(() => {
    if (!map) return;

    // Drawing region overlays mutates the style (addSource/addLayer), which
    // throws "Style is not done loading" if the regions API resolves before the
    // map's first 'load'. Defer until the style is ready, then re-run by bumping
    // the regions reference.
    if (!map.isStyleLoaded()) {
      const onLoad = () => setRegions((r) => [...r]);
      map.once("load", onLoad);
      return () => map.off("load", onLoad);
    }

    const installed = regions.filter((r) => r.status === "installed");

    // An area removed since the last look: what the browser holds for it must
    // go too, now rather than at the tile-version watcher's next poll, which
    // can be five minutes away. The map engine keeps its tiles in memory, so
    // until then a removed area went on showing its detail. Its places of
    // interest are fetched again as well (the server has removed them).
    //
    // With a per-cell manifest, the removal moved the versions of the cells
    // the area was near, so the watcher is asked to look now (and once more,
    // REMOVAL_RECHECK_MS later), and reloads just those cells. Without one,
    // the source is re-pointed at a fresh URL, which reloads all of it: a
    // cache-busting stamp changes every tile's URL, the planet's included
    // (docs/map-performance-audit.md, F5), so it is the fallback only.
    const nowIds = new Set(installed.map((r) => r.id));
    const removed = [...installedIdsRef.current].some((id) => !nowIds.has(id));
    installedIdsRef.current = nowIds;
    if (removed && currentTileVersions()) {
      checkVersionRef.current?.();
      setTimeout(() => checkVersionRef.current?.(), REMOVAL_RECHECK_MS);
      try { map.fire("moveend"); } catch {}
    } else if (removed) {
      try {
        const src = map.getSource("basemap") || map.getSource("tiles");
        const tiles = src?.tiles || src?._options?.tiles;
        if (src?.setTiles && tiles) {
          const stamp = Date.now();
          src.setTiles(tiles.map((u) => u.replace(/([?&])r=\d+/, "").replace(/\?$/, "")
            + (u.includes("?") ? "&" : "?") + `r=${stamp}`));
        }
      } catch {}
      try { map.fire("moveend"); } catch {}
    }

    const features = installed.map((r) => ({
      type: "Feature",
      id: r.id, // top-level id enables setFeatureState for hover highlighting
      // Merged areas carry a union Polygon/MultiPolygon outline; plain areas just
      // draw their bbox rectangle.
      geometry: r.geometry || {
        type: "Polygon",
        coordinates: [[
          [r.bbox[0], r.bbox[1]],
          [r.bbox[2], r.bbox[1]],
          [r.bbox[2], r.bbox[3]],
          [r.bbox[0], r.bbox[3]],
          [r.bbox[0], r.bbox[1]],
        ]],
      },
      properties: { id: r.id, name: r.name },
    }));

    const geojson = { type: "FeatureCollection", features };
    // Drawn as one combined shape (utils/areaOutline): where areas overlap,
    // the lines inside the overlap are gone and the shading is not doubled.
    // An area's own box shows only while it is highlighted from the list.
    const union = unionOutline(installed.flatMap(areaPolygons));
    // No basemap trail under the overlay's own (style/layers/trails.js).
    // Written only where it differs from what the layer already has. The
    // trails_* layers read the merged `tiles` source, and in MapLibre 6 a
    // setFilter on one reloads that whole source: the out-of-view cache
    // emptied and every tile on screen parsed again. The first style already
    // carries the mask for the areas installed when the map was made
    // (useMapInit, firstStyle), so on a normal start nothing is written here;
    // a real change of areas (one installed or removed) still reloads, once.
    // MapLibre also skips a filter equal to the current one, but the rule is
    // kept here, where the cost is, rather than left to an engine detail.
    for (const [id, filter] of Object.entries(listedRef.current ? maskedTrailFilters(union.cells) : {})) {
      try {
        if (map.getLayer(id) && !sameFilter(map.getFilter(id), filter)) map.setFilter(id, filter);
      } catch { /* style reloading */ }
    }
    const combined = {
      type: "FeatureCollection",
      features: [
        { type: "Feature", properties: { part: "fill" }, geometry: { type: "MultiPolygon", coordinates: union.cells } },
        { type: "Feature", properties: { part: "line" }, geometry: { type: "MultiLineString", coordinates: union.lines } },
      ],
    };
    const layers = ["regions-fill", "regions-union-fill", "regions-border-solid", "regions-border-dash",
                    "regions-own-solid", "regions-own-dash"];

    if (!map.getSource("regions")) {
      map.addSource("regions", { type: "geojson", data: geojson });
      map.addSource("regions-union", { type: "geojson", data: combined });
      const hover = (on, off) => ["case", ["boolean", ["feature-state", "hover"], false], on, off];
      map.addLayer({
        id: "regions-union-fill", type: "fill", source: "regions-union",
        filter: ["==", ["get", "part"], "fill"],
        paint: { "fill-color": "#3b82f6", "fill-opacity": 0.04, "fill-antialias": false },
      });
      map.addLayer({
        id: "regions-fill", type: "fill", source: "regions",
        paint: { "fill-color": "#3b82f6", "fill-opacity": hover(0.14, 0) },
      });
      map.addLayer({
        id: "regions-border-solid", type: "line", source: "regions-union",
        filter: ["==", ["get", "part"], "line"],
        paint: { "line-color": "#3b82f6", "line-width": 2, "line-opacity": 0.25 },
      });
      map.addLayer({
        id: "regions-border-dash", type: "line", source: "regions-union",
        filter: ["==", ["get", "part"], "line"],
        paint: { "line-color": "#60a5fa", "line-width": 2, "line-opacity": 1, "line-dasharray": [4, 4] },
      });
      // The highlighted area's own outline, inside the combined one.
      map.addLayer({
        id: "regions-own-solid", type: "line", source: "regions",
        paint: { "line-color": "#3b82f6", "line-width": 3, "line-opacity": hover(0.6, 0) },
      });
      map.addLayer({
        id: "regions-own-dash", type: "line", source: "regions",
        paint: { "line-color": "#2563eb", "line-width": 3, "line-opacity": hover(1, 0), "line-dasharray": [4, 4] },
      });
    } else if (features.length > 0) {
      map.getSource("regions").setData(geojson);
      map.getSource("regions-union")?.setData(combined);
      layers.forEach((id) => { try { map.setLayoutProperty(id, "visibility", "visible"); } catch {} });
    } else {
      layers.forEach((id) => { try { map.setLayoutProperty(id, "visibility", "none"); } catch {} });
    }
  }, [map, regions]);

  // --- 5. Tile-version watcher (post-merge refresh) ----------------------
  useEffect(() => {
    if (!map) return;
    let active = true;

    // Resolves to whether it refreshed the tiles, which the 409 recheck
    // (below) uses to tell a check that settled something from one that did
    // not. Callers that only want the refresh ignore it.
    async function checkVersion() {
      if (!active) return false;
      try {
        const version = await api.getTileVersion();
        const prev = lastVersionRef.current;
        if (!prev) {
          lastVersionRef.current = version;
          if (map.isMoving()) return false;
          await refreshTiles(map);
          return true;
        }
        if (!tileVersionChanged(prev, version)) return false;
        // Don't refresh mid-gesture; retry on moveend. lastVersionRef isn't
        // advanced until a refresh succeeds, so the poll also retries. This
        // waits for the moveend rather than returning, so the 409 recheck
        // retries its tiles after the refresh, not before it.
        if (map.isMoving()) {
          await new Promise((resolve) => map.once("moveend", resolve));
          return active ? checkVersion() : false;
        }
        // A merge swapped small archives and restarted go-pmtiles. Wait until it
        // is serving again (instead of a fixed sleep that can race the restart),
        // then refresh what changed. For the merged `tiles` source that is the
        // tiles of the cells whose version moved, when the server has a per-cell
        // manifest, and the whole source, basemap and all, when it has none
        // (see refreshTiles).
        await waitForTilesHealthy(() => active);
        if (!active || map.isMoving()) return false;
        await refreshTiles(map);
        lastVersionRef.current = version;
        return true;
      } catch {
        return false;
      }
    }

    // Refresh immediately on map load. Also call regardless of map.loaded()
    // state — if the safety timer pre-empted the load event we still need to
    // kick an initial refresh so existing tiles show up without a page reload.
    const onLoad = () => { if (active) refreshTiles(map); };
    if (map.loaded()) {
      refreshTiles(map);
    } else {
      map.once("load", onLoad);
      // Safety-net: if the load event never fires (tiles missing, style error),
      // still attempt a refresh after the map's safety timer window (8s + buffer).
      setTimeout(() => { if (active && !map.loaded()) refreshTiles(map); }, 9000);
    }

    checkVersionRef.current = checkVersion;
    checkVersion();
    // Every 10 s while an area is being built, so its tiles appear within
    // about 15 s of the merge; otherwise every 5 minutes and when the tab comes
    // back. A steady 10 s poll on an idle map was a request every 10 s for as
    // long as the page stayed open, which counted against a reverse proxy's
    // request limit as much as panning did.
    versionPollRef.current = setInterval(checkVersion, hasActive ? 10_000 : 300_000);
    const onVisible = () => { if (document.visibilityState === "visible") checkVersion(); };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      active = false;
      if (checkVersionRef.current === checkVersion) checkVersionRef.current = null;
      clearInterval(versionPollRef.current);
      document.removeEventListener("visibilitychange", onVisible);
      map.off("load", onLoad);
    };
  }, [map, hasActive]);

  // A merged tile refused as stale (a 409 from the Go tile server) asks the
  // watcher above to look at the versions now, rather than at its next poll,
  // and the refused tiles are retried once it has (staleTileRecheck explains
  // the throttle and why the retry is needed even when nothing changed). Its
  // own effect, keyed on the map alone, so the throttle survives a change of
  // poll rate; it reaches the watcher through checkVersionRef.
  useEffect(() => {
    if (!map) return;
    const recheck = createStaleTileRecheck({
      check: async () => (checkVersionRef.current ? checkVersionRef.current() : false),
      retry: (tiles) => retryErroredTiles(map, tiles),
    });
    const onError = (e) => {
      const tile = staleMergedTile(e);
      if (tile) recheck.poke(tile);
    };
    map.on("error", onError);
    return () => {
      map.off("error", onError);
      recheck.dispose();
    };
  }, [map]);

  // --- 6. Bbox drawing: cleanup / rect rendering / draw interaction ------
  // Draw a rectangle by drag; corners are draggable handles for resizing. The
  // live handlers are stashed on handlersRef so cleanup can detach the exact
  // same function references. `_drawRect` renders the rectangle + corner dots.
  function _cleanupDraw() {
    if (!map) return;
    const h = handlersRef.current;
    if (h.mousedown) map.off("mousedown", h.mousedown);
    if (h.mousemove) map.off("mousemove", h.mousemove);
    if (h.mouseup) map.off("mouseup", h.mouseup);
    if (h.dblclick) map.off("dblclick", h.dblclick);
    handlersRef.current = {};
    _cleanupRect();
  }

  function _cleanupRect() {
    if (!map) return;
    try { map.removeLayer("draw-rect-fill"); } catch {}
    try { map.removeLayer("draw-rect-line"); } catch {}
    try { map.removeLayer("draw-rect-corners"); } catch {}
    try { map.removeSource("draw-rect"); } catch {}
  }

  function _drawRect(bbox) {
    if (!map) return;
    const [w, s, e, n] = bbox;

    const polygon = {
      type: "Feature",
      geometry: {
        type: "Polygon",
        coordinates: [[[w, s], [e, s], [e, n], [w, n], [w, s]]],
      },
    };
    const outline = {
      type: "Feature",
      geometry: {
        type: "LineString",
        coordinates: [[w, s], [e, s], [e, n], [w, n], [w, s]],
      },
    };
    const corners = {
      type: "FeatureCollection",
      features: [
        { type: "Feature", geometry: { type: "Point", coordinates: [w, n] }, properties: { corner: "nw" } },
        { type: "Feature", geometry: { type: "Point", coordinates: [e, n] }, properties: { corner: "ne" } },
        { type: "Feature", geometry: { type: "Point", coordinates: [e, s] }, properties: { corner: "se" } },
        { type: "Feature", geometry: { type: "Point", coordinates: [w, s] }, properties: { corner: "sw" } },
      ],
    };

    if (!map.getSource("draw-rect")) {
      map.addSource("draw-rect", { type: "geojson", data: { type: "FeatureCollection", features: [polygon, outline, ...corners.features] } });
      map.addLayer({ id: "draw-rect-fill", type: "fill", source: "draw-rect", paint: { "fill-color": "#2563eb", "fill-opacity": 0.12 } });
      map.addLayer({ id: "draw-rect-line", type: "line", source: "draw-rect", paint: { "line-color": "#2563eb", "line-width": 2, "line-opacity": 0.9, "line-dasharray": [3, 2] } });
      map.addLayer({ id: "draw-rect-corners", type: "circle", source: "draw-rect", filter: ["has", "corner"], paint: { "circle-radius": 6, "circle-color": "#2563eb", "circle-opacity": 0.9, "circle-stroke-color": "#ffffff", "circle-stroke-width": 2, "circle-stroke-opacity": 1 } });
    } else {
      map.getSource("draw-rect").setData({ type: "FeatureCollection", features: [polygon, outline, ...corners.features] });
    }
    map.getCanvas().style.cursor = "crosshair";
  }

  const startDrawing = useCallback(() => {
    if (!map) return;
    _cleanupDraw();
    setDrawing(true);
    setBbox(null);
    setSizeEstimate(null);
    map.getCanvas().style.cursor = "crosshair";
    // Size the visible map now, unawaited: the server reads the map sources'
    // directories for this ground once and keeps them, so the estimate for
    // the box drawn next answers in a fraction of a second instead of the
    // several it takes cold.
    try {
      const b = map.getBounds();
      // Not when zoomed far out: warming a continent would read megabytes of
      // directories for ground nobody is about to frame.
      if ((b.getEast() - b.getWest()) * (b.getNorth() - b.getSouth()) < 25) {
        api.estimateRegion([b.getWest(), b.getSouth(), b.getEast(), b.getNorth()]).catch(() => {});
      }
    } catch {}

    try { map.dragPan.disable(); } catch {}
    try { map.boxZoom.disable(); } catch {}
    try { map.scrollZoom.disable(); } catch {}

    let startLngLat = null;
    let hasRect = false;
    let currentBbox = null;
    let resizingCorner = null;

    function cornerUnderPoint(point) {
      if (!currentBbox) return null;
      const [w, s, e, n] = currentBbox;
      const corners = {
        nw: [w, n], ne: [e, n], se: [e, s], sw: [w, s],
      };
      for (const [name, [clng, clat]] of Object.entries(corners)) {
        const cp = map.project([clng, clat]);
        const dx = point.x - cp.x;
        const dy = point.y - cp.y;
        if (Math.sqrt(dx * dx + dy * dy) < 14) return name;
      }
      return null;
    }

    handlersRef.current.mousedown = (e) => {
      e.preventDefault();
      if (currentBbox) {
        resizingCorner = cornerUnderPoint(e.point);
        if (resizingCorner) {
          startLngLat = map.unproject([e.point.x, e.point.y]);
          return;
        }
      }
      resizingCorner = null;
      startLngLat = map.unproject([e.point.x, e.point.y]);
      currentBbox = null;
      setBbox(null);
      setSizeEstimate(null);
      _cleanupRect();
    };

    handlersRef.current.mousemove = (e) => {
      if (!startLngLat) return;
      const end = map.unproject([e.point.x, e.point.y]);

      if (resizingCorner) {
        const [w, s, e2, n] = currentBbox;
        let nw = w, ns = s, ne2 = e2, nn = n;
        if (resizingCorner.includes("n")) nn = end.lat;
        if (resizingCorner.includes("s")) ns = end.lat;
        if (resizingCorner.includes("e")) ne2 = end.lng;
        if (resizingCorner.includes("w")) nw = end.lng;
        const newBbox = [
          Math.min(nw, ne2),
          Math.min(ns, nn),
          Math.max(nw, ne2),
          Math.max(ns, nn),
        ];
        currentBbox = newBbox;
        setBbox(newBbox);
        setSizeEstimate("…");
        _drawRect(newBbox);
        return;
      }

      const w = Math.min(startLngLat.lng, end.lng);
      const s = Math.min(startLngLat.lat, end.lat);
      const e2 = Math.max(startLngLat.lng, end.lng);
      const n = Math.max(startLngLat.lat, end.lat);
      const newBbox = [w, s, e2, n];
      currentBbox = newBbox;
      setBbox(newBbox);
      setSizeEstimate("…");
      _drawRect(newBbox);
      hasRect = true;
    };

    handlersRef.current.mouseup = () => {
      resizingCorner = null;
      startLngLat = null;
      map.getCanvas().style.cursor = currentBbox ? "default" : "crosshair";
      if (!hasRect && !currentBbox) {
        map.off("mousedown", handlersRef.current.mousedown);
        map.off("mousemove", handlersRef.current.mousemove);
        map.off("mouseup", handlersRef.current.mouseup);
        try { map.dragPan.enable(); } catch {}
        try { map.boxZoom.enable(); } catch {}
        try { map.scrollZoom.enable(); } catch {}
        setDrawing(false);
        _cleanupRect();
      }
    };

    handlersRef.current.dblclick = () => {
      map.off("mousedown", handlersRef.current.mousedown);
      map.off("mousemove", handlersRef.current.mousemove);
      map.off("mouseup", handlersRef.current.mouseup);
      map.off("dblclick", handlersRef.current.dblclick);
      _cleanupRect();
      map.getCanvas().style.cursor = "";
      setDrawing(false);
      setBbox(null);
      setSizeEstimate(null);
      try { map.dragPan.enable(); } catch {}
      try { map.boxZoom.enable(); } catch {}
      try { map.scrollZoom.enable(); } catch {}
    };

    map.on("mousedown", handlersRef.current.mousedown);
    map.on("mousemove", handlersRef.current.mousemove);
    map.on("mouseup", handlersRef.current.mouseup);
    map.on("dblclick", handlersRef.current.dblclick);
  }, [map]);

  const cancelDrawing = useCallback(() => {
    _cleanupDraw();
    setDrawing(false);
    setBbox(null);
    setSizeEstimate(null);
    if (map) {
      map.getCanvas().style.cursor = "";
      try { map.dragPan.enable(); } catch {}
      try { map.boxZoom.enable(); } catch {}
      try { map.scrollZoom.enable(); } catch {}
    }
  }, [map]);

  // --- 7. Public actions: download / delete / highlight / zoom -----------
  const deleteRegion = useCallback(
    async (id) => {
      await api.deleteRegion(id);
      await loadRegions();
    },
    [loadRegions, map]
  );

  // Highlight a saved area's outline on the map (hover in the list). Clears the
  // previously-highlighted area first; pass null to clear.
  const highlightRegion = useCallback((id) => {
    if (!map || !map.getSource("regions")) return;
    const prev = highlightedRef.current;
    if (prev != null && prev !== id) {
      try { map.setFeatureState({ source: "regions", id: prev }, { hover: false }); } catch {}
    }
    highlightedRef.current = id;
    if (id != null) {
      try { map.setFeatureState({ source: "regions", id }, { hover: true }); } catch {}
    }
  }, [map]);

  // Zoom/pan so the area fills ~50% of the viewport (25% padding each side).
  const zoomToRegion = useCallback((region) => {
    if (!map || !region?.bbox) return;
    const [w, s, e, n] = region.bbox;
    const c = map.getContainer();
    const padX = Math.max(20, Math.min(c.clientWidth * 0.25, c.clientWidth / 2 - 20));
    const padY = Math.max(20, Math.min(c.clientHeight * 0.25, c.clientHeight / 2 - 20));
    try {
      map.fitBounds([[w, s], [e, n]], {
        padding: { top: padY, bottom: padY, left: padX, right: padX },
        duration: 800,
        maxZoom: 14,
      });
    } catch {}
  }, [map]);

  const downloadRegion = useCallback(
    async (name) => {
      if (!bbox) return;
      setPending(true);
      let failed = false;
      try {
        const res = await api.downloadRegion({ bbox, name });
        await loadRegions();
        // The server answers "exists" when an area it already holds covers what
        // was drawn, and starts nothing. Without saying so this reads as a
        // button that did nothing: the box closes, no download toast appears,
        // and the area responsible is already sitting in the list unremarked.
        if (res?.status === "exists" && res.region) {
          highlightRegion(res.region.id);
          zoomToRegion(res.region);
          setAlreadyHave(res.region);
        }
      } catch (e) {
        // Said where the box is, and the box kept: the usual cause is a DNS
        // filter blocking a map host, and the message names what to allow —
        // after which the same box is downloaded with one more press.
        failed = true;
        setEstimateError(e?.message || "Download failed");
      } finally {
        setPending(false);
        if (!failed) cancelDrawing();
      }
    },
    [bbox, loadRegions, cancelDrawing, highlightRegion, zoomToRegion, map]
  );

  return {
    drawing, bbox, sizeEstimate, estimateError, regions, pending,
    alreadyHave, dismissAlreadyHave: () => setAlreadyHave(null),
    startDrawing, cancelDrawing, downloadRegion, deleteRegion,
    highlightRegion, zoomToRegion,
  };
}
