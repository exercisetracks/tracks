// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
import { useEffect } from "react";

// Zoom-ahead: while the map rests at the zooms people pick a place from
// (about z8 to z11), parse the next zoom in for the whole view, nearest the
// centre first, and keep the result where MapLibre looks before it asks for a
// tile. Zooming in from there draws at once instead of waiting on four new
// tiles for every one on screen.
//
// Why a parse and not just a download: the idle prefetch (useTilePrefetch)
// already puts the next zoom's bytes in the HTTP cache, which is all a slow
// link needs. A low-power laptop on a 4K screen has the opposite problem: the
// bytes are there in milliseconds and it is the parse, and above all the main
// thread taking each parsed tile from the worker, that takes seconds (a
// z10->z12 zoom: 3.4 s for the map tiles and 6.6 s for the relief, measured
// at 4K with the CPU slowed fourfold; docs/map-performance-plan.md, phase 7).
// Done while the map rests, the same work costs nothing anyone waits for.
//
// Where the parsed tiles go: each source's out-of-view cache
// (TileManager._outOfViewCache), the LRU of tiles that have left the view.
// On the next zoom, TileManager._addTile takes a tile from there before it
// makes a new one, so a tile parsed here is drawn as if the map had been at
// that zoom a moment ago. The tiles are loaded with the source's own
// loadTile(), outside the tile manager: added to the view they would be
// aborted on its next update (the map's own tiles finishing trigger one),
// because they are not tiles the current view needs.
//
// The MapLibre internals this relies on (6.20), all read defensively so a
// change means no zoom-ahead rather than a broken map:
//   - style.tileManagers[id], with _inViewTiles, _outOfViewCache (has, add,
//     max) and getSource();
//   - a tile's constructor (new Tile(tileID, size)), read off a tile in view;
//   - OverscaledTileID.children(maxzoom), key, overscaleFactor(), and the
//     zoom TileManager.update covers a source to (coveringMaxzoom);
//   - source.loadTile / abortTile / unloadTile;
//   - for the relief, tile.neighboringTiles and tile.dem.backfillBorder, the
//     stitching MapLibre does in _tileLoaded, which a tile loaded here skips.
// src/test/ZoomAhead.test.js checks them against the real package.
//
// What it costs: memory, the tiles of one more zoom level (about 4 times the
// tiles on screen, per source). The out-of-view cache already holds 10 or 20
// zoom levels' worth (useMapInit, tileCacheZoomLevels), and zoom-ahead fills
// at most half of it, so a tile it parses evicts at worst an old one. It is
// left off on machines that report under 4 GB, and while the tab is hidden or
// Save-Data is on.

// The camera zooms it runs at: [min, max). The band where someone looks over
// an area before choosing where to zoom in. Above it the views are small and
// the HTTP prefetch is enough; below it the tiles are few and already cheap.
export const ZOOM_MIN = 8;
export const ZOOM_MAX = 12;
// Vector tiles (the map, the overview), GeoJSON overlays with something in
// them, and the relief. Raster imagery decodes fast and would only add
// downloads.
export const SOURCE_TYPES = new Set(["vector", "geojson", "raster-dem"]);
// Tiles in flight at once, across sources: as many as the default worker
// pool takes, so the queue never holds more than the map's own next move
// would have to wait behind.
export const CONCURRENCY = 4;
// Machines under this (in GB, as Chromium reports it) keep their memory.
export const MIN_DEVICE_MEMORY = 4;
// Never fill more than this share of a source's out-of-view cache.
export const CACHE_SHARE = 0.5;

/** Whether zoom-ahead runs at this camera zoom on this machine. */
export function zoomAheadActive(zoom, nav = globalThis.navigator) {
  if (!(zoom >= ZOOM_MIN && zoom < ZOOM_MAX)) return false;
  const mem = nav?.deviceMemory;
  if (typeof mem === "number" && mem < MIN_DEVICE_MEMORY) return false;
  if (nav?.connection?.saveData === true) return false;
  return true;
}

/** A longitude/latitude as Web Mercator in [0, 1], y down like tiles. */
export function mercator({ lng, lat }) {
  const r = (Math.max(-85.0511287798066, Math.min(85.0511287798066, lat)) * Math.PI) / 180;
  return { x: (lng + 180) / 360, y: (1 - Math.log(Math.tan(r) + 1 / Math.cos(r)) / Math.PI) / 2 };
}

/**
 * The tiles a source shows for this view: those in view with data at the
 * zoom most of them share. While the map rests that is the ideal zoom; the
 * odd parent kept for a missing tile, or a child kept from a zoom out, is not
 * a zoom anyone is about to zoom into from.
 */
export function viewTiles(tm) {
  const tiles = [];
  const ids = tm?._inViewTiles?.getAllIds?.() ?? tm?.getIds?.() ?? [];
  for (const id of ids) {
    const tile = tm._inViewTiles?.getTileById?.(id) ?? tm.getTileByID?.(id);
    if (tile?.tileID && tile.hasData?.()) tiles.push(tile);
  }
  const count = new Map();
  for (const t of tiles) count.set(t.tileID.overscaledZ, (count.get(t.tileID.overscaledZ) || 0) + 1);
  let z = null, best = 0;
  for (const [k, n] of count) if (n > best) { best = n; z = k; }
  return tiles.filter((t) => t.tileID.overscaledZ === z);
}

/**
 * The zoom past which a source's tiles in view are its last tile drawn
 * larger, as TileManager.update works it out: a vector source's own maxzoom,
 * unless the map slices overzoomed vector tiles (zoomLevelsToOverscale,
 * MapLibre's default 4 since 6.x), in which case its tiles keep their own
 * x/y/z up to the map's maxZoom less that many levels, each cut from the
 * maxzoom tile on the worker. The children must be named the way the map
 * will name them, or the map never finds them in the cache.
 */
export function coveringMaxzoom(tm) {
  const source = tm.getSource?.() ?? tm._source;
  const own = source?.maxzoom ?? 22;
  const levels = tm.map?._zoomLevelsToOverscale;
  const mapMax = tm.map?.getMaxZoom?.();
  if (source?.type !== "vector" || levels === undefined || typeof mapMax !== "number") return own;
  return Math.max(own, mapMax - levels);
}

/**
 * The next zoom's tiles for a source, nearest `centre` (Mercator) first, less
 * the ones it already holds. Past coveringMaxzoom a child is the same tile
 * drawn larger (overscaled), which is still a parse of its own.
 */
export function tilesAhead(tm, centre, limit = Infinity) {
  const maxzoom = coveringMaxzoom(tm);
  const seen = new Set();
  const out = [];
  for (const tile of viewTiles(tm)) {
    for (const child of tile.tileID.children(maxzoom)) {
      if (seen.has(child.key)) continue;
      seen.add(child.key);
      if (tm._inViewTiles?.getTileById?.(child.key)) continue;
      if (tm._outOfViewCache?.has?.(child)) continue;
      out.push(child);
    }
  }
  const dist = (id) => {
    const c = id.canonical;
    const n = 2 ** c.z;
    return Math.hypot((c.x + 0.5) / n - centre.x, (c.y + 0.5) / n - centre.y);
  };
  out.sort((a, b) => dist(a) - dist(b));
  return out.slice(0, limit);
}

/**
 * Stitch two relief tiles' edges, as MapLibre does when a tile loads next to
 * one in view (backfillDEM in tile_manager_raster_dem). Without it, a relief
 * tile drawn from the cache next to another from the cache shows a seam.
 */
export function stitchRelief(tile, border) {
  const n = tile.neighboringTiles?.[border.tileID.key];
  if (!n || n.backfilled || !tile.dem || !border.dem) return;
  let dx = border.tileID.canonical.x - tile.tileID.canonical.x;
  const dy = border.tileID.canonical.y - tile.tileID.canonical.y;
  const dim = 2 ** tile.tileID.canonical.z;
  if ((dx === 0 && dy === 0) || Math.abs(dy) > 1) return;
  if (Math.abs(dx) > 1) {
    if (Math.abs(dx + dim) === 1) dx += dim;
    else if (Math.abs(dx - dim) === 1) dx -= dim;
  }
  tile.dem.backfillBorder(border.dem, dx, dy);
  n.backfilled = true;
  tile.needsHillshadePrepare = true;
  tile.needsTerrainPrepare = true;
  tile.needsColorReliefPrepare = true;
}

/**
 * Wire zoom-ahead to a map. Returns a function that detaches it and abandons
 * anything in flight.
 */
export function attachZoomAhead(map, {
  doc = globalThis.document,
  nav = globalThis.navigator,
  concurrency = CONCURRENCY,
} = {}) {
  let run = null; // { cancelled, inflight: Set<{ tile, source }> }
  // The first settle after load counts, like the idle prefetch.
  let pending = true;

  const cancel = () => {
    if (!run) return;
    run.cancelled = true;
    for (const { tile, source } of run.inflight) {
      tile.aborted = true;
      try { source.abortTile?.(tile); } catch { /* already gone */ }
      try { source.unloadTile?.(tile); } catch { /* already gone */ }
    }
    run.inflight.clear();
    run = null;
  };

  // Every source's queue, interleaved: the relief and the map tiles nearest
  // the centre first, rather than all of one before any of the other.
  const plan = () => {
    const centre = mercator(map.getCenter());
    const queues = [];
    for (const [id, tm] of Object.entries(map.style?.tileManagers ?? {})) {
      if (!tm?.used || !tm._outOfViewCache || !tm._inViewTiles) continue;
      const source = tm.getSource?.();
      if (!source || !SOURCE_TYPES.has(source.type) || typeof source.loadTile !== "function") continue;
      const sample = viewTiles(tm)[0];
      if (!sample) continue;
      const room = Math.floor((tm._outOfViewCache.max ?? 0) * CACHE_SHARE);
      const ids = tilesAhead(tm, centre, room);
      if (ids.length) queues.push({ id, tm, source, Tile: sample.constructor, ids, relief: [] });
    }
    const jobs = [];
    for (let i = 0; queues.some((q) => i < q.ids.length); i++) {
      for (const q of queues) if (i < q.ids.length) jobs.push({ q, tileID: q.ids[i] });
    }
    return jobs;
  };

  const loadOne = async (r, { q, tileID }) => {
    const { tm, source } = q;
    // Taken by the map itself in the meantime, or parsed by an earlier settle.
    if (tm._inViewTiles.getTileById(tileID.key) || tm._outOfViewCache.has(tileID)) return;
    const tile = new q.Tile(tileID, source.tileSize * tileID.overscaleFactor());
    const entry = { tile, source };
    r.inflight.add(entry);
    try {
      await source.loadTile(tile);
    } catch {
      tile.state = "errored";
    } finally {
      r.inflight.delete(entry);
    }
    if (r.cancelled || tile.aborted) return;
    // A tile that failed, or that the map started using while it loaded, is
    // not worth a cache slot; the map's own copy wins.
    if (!tile.hasData?.() || tm._inViewTiles.getTileById(tileID.key) || tm._outOfViewCache.has(tileID)) {
      try { source.unloadTile?.(tile); } catch { /* nothing held */ }
      return;
    }
    if (tile.dem) {
      for (const other of q.relief) { stitchRelief(tile, other); stitchRelief(other, tile); }
      q.relief.push(tile);
    }
    tm._outOfViewCache.add(tileID, tile, tile.getExpiryTimeout?.());
  };

  const start = () => {
    cancel();
    if (doc?.hidden || !zoomAheadActive(map.getZoom(), nav)) return;
    let jobs;
    try { jobs = plan(); } catch { return; }
    if (!jobs.length) return;
    const r = { cancelled: false, inflight: new Set() };
    run = r;
    const worker = async () => {
      while (jobs.length && !r.cancelled) {
        if (doc?.hidden) { cancel(); return; }
        try { await loadOne(r, jobs.shift()); } catch { /* one tile, not the run */ }
      }
    };
    Promise.all(Array.from({ length: concurrency }, worker)).then(() => {
      if (run === r) run = null;
    });
  };

  // Moving again: the guess was for a view nobody stayed on, and its jobs
  // would queue ahead of the tiles the new view needs.
  const onMoveStart = () => cancel();
  const onMoveEnd = () => { pending = true; };
  // `idle`: the view's own tiles are all in. They come first.
  const onIdle = () => {
    if (!pending) return;
    pending = false;
    start();
  };
  // A changed style or new data makes what is in flight stale: tiles parsed
  // for the old layers or the old features. Let the next rest start over.
  const onStyleData = () => { if (run) { cancel(); pending = true; } };
  const onSourceData = (e) => {
    if (run && !e?.tile && e?.sourceDataType === "content") { cancel(); pending = true; }
  };

  map.on("movestart", onMoveStart);
  map.on("moveend", onMoveEnd);
  map.on("idle", onIdle);
  map.on("styledata", onStyleData);
  map.on("sourcedata", onSourceData);
  return () => {
    map.off("movestart", onMoveStart);
    map.off("moveend", onMoveEnd);
    map.off("idle", onIdle);
    map.off("styledata", onStyleData);
    map.off("sourcedata", onSourceData);
    cancel();
  };
}

/** Parse the next zoom in for the whole view while the map rests at z8-11. */
export function useZoomAhead(map, ready, enabled = true) {
  useEffect(() => {
    if (!ready || !map || !enabled) return undefined;
    return attachZoomAhead(map);
  }, [map, ready, enabled]);
}
