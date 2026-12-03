// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// The map harness page: the planning map's hooks, mounted as MapView wires
// them, with counters on MapLibre's tile managers. Served by the dev stack's
// Vite at /perf/perf.html and driven by run.cjs, frames.cjs and cold.cjs (see
// README.md). Outside src/ so that neither the production build (whose only
// entry is index.html) nor vitest (which collects *.test.* files) sees it.
//
// It measures the map as shipped. The fixes it once simulated with knobs (the
// public-land label source, the render-only 3D gate, the worker count, the
// cache depth, the versioned first style, DEM maxzoom 12) are the real code
// now, and the public-land names are ranked into the tiles when they are
// built, so nothing ranks them in the page to leave out. Seven knobs remain,
// all off by default:
//   workers=N      setWorkerCount(N) in place of lib/maplibre's choice, for a
//                  worker sweep (audit section 3.3) on another machine;
//   cacheLevels=N  maxTileCacheZoomLevels N on every tile manager, in place of
//                  useMapInit's choice by deviceMemory (section 3.5);
//   overview=0     basemap_overview and its layer removed (F9, not acted on);
//   prefetch=0     useTilePrefetch not mounted, so no idle fetches of the
//                  ground around the view: what the prefetch costs or saves
//                  the steps after it, whose tile work it may contend with.
//   ahead=0        useZoomAhead not mounted (and the prefetch fetches the
//                  zoom in again, as it did before it);
//   dynres=0       useDynamicResolution not mounted: full resolution always;
//   empty=0        useEmptyOverlays not mounted: empty overlays draw tiles.
import { useEffect, useRef } from "react";
import { createRoot } from "react-dom/client";
import maplibregl from "../src/lib/maplibre";
import { api } from "../src/api/client";
import { useMapInit } from "../src/pages/maps/hooks/useMapInit";
import { useLayerToggles } from "../src/pages/maps/hooks/useLayerToggles";
import { useRegionDownload } from "../src/pages/maps/hooks/useRegionDownload";
import { use3D } from "../src/pages/maps/hooks/use3D";
import { useTilePrefetch } from "../src/pages/maps/hooks/useTilePrefetch";
import { useZoomAhead } from "../src/pages/maps/hooks/useZoomAhead";
import { useDynamicResolution } from "../src/pages/maps/hooks/useDynamicResolution";
import { useEmptyOverlays } from "../src/pages/maps/hooks/useEmptyOverlays";

const q = new URLSearchParams(location.search);
const opt = {
  workers: +(q.get("workers") || 0),
  cacheLevels: +(q.get("cacheLevels") || 0),
  overview: q.get("overview") !== "0",
  prefetch: q.get("prefetch") !== "0",
  ahead: q.get("ahead") !== "0",
  dynres: q.get("dynres") !== "0",
  empty: q.get("empty") !== "0",
};
// Before the first Map: the worker pool is made on first use, and a count set
// after that is ignored. lib/maplibre has already set its own at import.
if (opt.workers) maplibregl.setWorkerCount(opt.workers);
window.__opt = opt;
window.__workerCount = maplibregl.getWorkerCount();

// The regions endpoint needs a sign-in, which the page does not have; the
// driver hands it the installed areas instead (config.cjs).
api.getRegions = async () => window.__perfRegions || [];

const S = (window.__stats = { updLayers: [], reloads: [], resets: [], loads: {}, hits: {}, errors: {}, ends: [] });

// MapLibre internals (6.12), wrapped to count what each move costs. Re-run on
// styledata and sourcedata, because sources such as `dem` arrive after load.
function hookManagers(map) {
  for (const [id, tm] of Object.entries(map.style?.tileManagers || {})) {
    if (tm.__hooked) continue;
    tm.__hooked = true;
    if (opt.cacheLevels) tm._maxTileCacheZoomLevels = opt.cacheLevels;
    const reload = tm.reload.bind(tm);
    tm.reload = (...a) => {
      S.reloads.push({ t: performance.now(), id, inView: tm._inViewTiles.getAllIds().length });
      return reload(...a);
    };
    const cache = tm._outOfViewCache;
    const reset = cache.reset.bind(cache);
    cache.reset = () => {
      const n = cache.order?.length || 0;
      if (n) S.resets.push({ t: performance.now(), id, dropped: n });
      return reset();
    };
    const take = cache.getAndRemove.bind(cache);
    cache.getAndRemove = (tid) => {
      const r = take(tid);
      if (r) S.hits[id] = (S.hits[id] || 0) + 1;
      return r;
    };
    const load = tm._loadTile.bind(tm);
    tm._loadTile = async (tile, ...rest) => {
      S.loads[id] = (S.loads[id] || 0) + 1;
      const t0 = performance.now();
      try {
        return await load(tile, ...rest);
      } finally {
        S.ends.push({ id, t0, t1: performance.now() });
        if (tile.state === "errored") S.errors[id] = (S.errors[id] || 0) + 1;
      }
    };
  }
}

function instrument(map) {
  // Which layer change caused a reload: every public way of changing a layer
  // goes through Style._updateLayer.
  const patchStyle = () => {
    const proto = map.style && Object.getPrototypeOf(map.style);
    if (!proto || proto.__hooked) return;
    proto.__hooked = true;
    const upd = proto._updateLayer;
    proto._updateLayer = function (layer) {
      S.updLayers.push({ t: performance.now(), id: layer.id, source: layer.source });
      return upd.call(this, layer);
    };
  };
  patchStyle();
  map.on("styledata", () => {
    patchStyle();
    hookManagers(map);
  });
  map.on("sourcedata", () => hookManagers(map));
  hookManagers(map);
}

// A component of its own so the knob can leave the hook out entirely.
function Prefetch({ map, ready }) {
  useTilePrefetch(map, ready, { zoomAhead: opt.ahead });
  return null;
}

function Harness() {
  const ref = useRef(null);
  const { map, ready } = useMapInit(ref);
  const { applyInitial } = useLayerToggles(map);
  useRegionDownload(map);
  use3D(map, ready);
  useZoomAhead(map, ready, opt.ahead);
  useDynamicResolution(map, ready, opt.dynres);
  useEmptyOverlays(map, ready, opt.empty);
  useEffect(() => {
    if (ready && map) applyInitial(map);
  }, [ready, map, applyInitial]);
  useEffect(() => {
    if (!map) return;
    window.__map = map;
    instrument(map);
    if (!opt.overview) {
      const drop = () => {
        for (const l of map.getStyle().layers) if (l.source === "basemap_overview") map.removeLayer(l.id);
        if (map.getSource("basemap_overview")) map.removeSource("basemap_overview");
      };
      if (map.loaded()) drop();
      else map.once("load", drop);
    }
  }, [map]);
  useEffect(() => {
    if (!ready || !map) return;
    window.__info = {
      workers: maplibregl.getWorkerCount(),
      cacheLevels: map.style.tileManagers.tiles?._maxTileCacheZoomLevels ?? null,
      demMaxzoom: map.getSource("dem")?.maxzoom ?? null,
    };
    window.__ready = true;
  }, [ready, map]);
  return (
    <>
      <div id="map" ref={ref} />
      {opt.prefetch && <Prefetch map={map} ready={ready} />}
    </>
  );
}

createRoot(document.getElementById("root")).render(<Harness />);
