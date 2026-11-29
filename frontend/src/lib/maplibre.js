// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// MapLibre, with its tile worker wired up. Import maplibregl from here, never
// from "maplibre-gl" directly.
//
// MapLibre 6 finds its worker as a sibling of its own file
// (`new URL("./maplibre-gl-worker.mjs", import.meta.url)`). Vite pre-bundles
// and fingerprints that file in dev and in production alike, so the sibling
// is never there, every worker fails to start, and the map draws no tiles at
// all — while the page itself, and every unit test, looks fine. The worker
// also imports a shared chunk by relative path, so it cannot simply be copied
// as an asset either. `?worker&url` has Vite bundle it, imports included,
// and hands back the URL it ends up at.
import * as maplibregl from "maplibre-gl";
import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url";

maplibregl.setWorkerUrl(workerUrl);

/**
 * How many tile workers to start: four, or half the logical cores where that
 * is fewer, so a small laptop keeps a core for the page itself.
 *
 * MapLibre 6 starts one worker on Chrome and Firefox. That default suits
 * ordinary tiles; the web map's merged tile carries the basemap, overlay,
 * routes, contours and POIs in one, 100-160 KB gzipped at z10-12, and every
 * one of them was parsed in turn on that single thread. Measured on the
 * planning map (docs/map-performance-audit.md, F3 and section 3.3), one
 * worker against four: zoom-ins 599 -> 373 ms, zoom-outs 643 -> 309 ms, the
 * whole scenario 11.2 -> 7.6 s. Two get most of the way; six or eight add
 * nothing measurable, and each worker holds its own copy of the style and of
 * every GeoJSON source, so more is only cost.
 */
export function workerCountFor(hardwareConcurrency) {
  const cores = Number(hardwareConcurrency);
  // A browser that will not say (or says nonsense) gets two: the count that
  // measured most of the gain, and small enough for any machine.
  if (hardwareConcurrency == null || !Number.isFinite(cores) || cores < 1) return 2;
  return Math.max(1, Math.min(4, Math.floor(cores / 2)));
}

// Here, at import, because the pool is made once, on first use (the first Map,
// or useMapInit's importScriptInWorkers), and a count set after that is
// ignored. Every map in the app (planning, route, heatmap, race) shares it.
maplibregl.setWorkerCount(workerCountFor(globalThis.navigator?.hardwareConcurrency));

export default maplibregl;
