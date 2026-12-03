// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
import { useEffect } from "react";
import { MERGED_SOURCE } from "../style";
import { zoomAheadActive } from "./useZoomAhead";

// Idle prefetch (docs/map-performance-plan.md, Phase 4A; the audit's §4.2
// item 4). When the map settles, fetch the tiles the next move most likely
// needs — the view one zoom in, one zoom out, and one ring around it — so
// that move draws from the browser's HTTP cache and waits only for the parse,
// never the server or the network.
//
// Why a plain fetch is enough: the tile URLs are versioned (`?v=`) and Caddy
// serves a versioned tile as `immutable`, so whatever this fetches is what
// MapLibre's own request is answered with later. That only holds if the URL is
// byte-for-byte the one MapLibre will ask for, which is why it is built from
// the source's live `tiles` template and passed through the map's own
// transformRequest, which gives each merged tile its own cell's version
// (tileVersions.js); the prefetch follows it without being told.
//
// Everything here is "nice to have", so every limit errs on the side of
// fetching nothing: a low fetch priority, a small concurrency cap, a byte
// budget per minute, nothing while the tab is hidden or Save-Data is on, and
// all of it aborted the moment the camera moves again.

// The sources worth warming: the merged vector tile, which is the slow one
// (joined per request by the backend), and the regional relief when an area
// has one. The overviews read z0-7 tiles that are already cached by the time
// anyone pans.
const PREFETCH_SOURCES = [MERGED_SOURCE, "dem"];

// Four at a time: enough to finish a ring in a second or two, few enough that
// on a plain-HTTP install (six connections per host) MapLibre's own requests
// for the next move always find a free connection.
export const CONCURRENCY = 4;
// At most this many tiles per settle, across all sources. A 1600x1000 view at
// z10 needs about 45 merged tiles for its ring and both neighbouring zooms, so
// this covers a desktop view; in 3D the bounds reach toward the horizon and
// this cap is what stops the far side from being fetched (the list is ordered
// nearest the centre first, so it is the far side that is cut).
export const MAX_TILES_PER_SETTLE = 64;
// Bytes per rolling minute. Someone on a tethered phone or metered link pays
// for every tile; a merged z10-12 tile is 100-160 KB gzipped, so this is
// about one desktop settle's worth a minute, and someone panning steadily
// stops prefetching after the first settle or two rather than doubling what
// the map costs them.
export const BYTE_BUDGET_PER_MINUTE = 8 * 1024 * 1024;
export const BUDGET_WINDOW_MS = 60_000;

// The map's own tile size: MapLibre picks a source's tile zoom from the camera
// zoom offset by log2(512 / source.tileSize).
const MAP_TILE_SIZE = 512;
const MAX_LAT = 85.0511287798066;

// URLs fetched this session (and so in the HTTP cache), shared across map
// mounts because the HTTP cache is: leaving the map page and coming back must
// not fetch the same tiles a second time.
const SESSION_PREFETCHED = new Set();

/** A lng/lat box as a Web Mercator rectangle in [0, 1] (y down, like tiles). */
export function viewRect({ west, south, east, north }) {
  const mx = (lng) => (lng + 180) / 360;
  const my = (lat) => {
    const r = (Math.max(-MAX_LAT, Math.min(MAX_LAT, lat)) * Math.PI) / 180;
    return (1 - Math.log(Math.tan(r) + 1 / Math.cos(r)) / Math.PI) / 2;
  };
  return { minX: mx(west), maxX: mx(east), minY: my(north), maxY: my(south) };
}

/** The tile columns and rows a rectangle touches at zoom z, clamped to the world. */
export function tileRange(rect, z) {
  const n = 2 ** z;
  const clamp = (v) => Math.max(0, Math.min(n - 1, v));
  // A tiny inset so an edge lying exactly on a tile boundary does not pull in
  // the next tile, which it does not show any of.
  const e = 1e-9;
  return {
    x0: clamp(Math.floor(rect.minX * n)), x1: clamp(Math.floor(rect.maxX * n - e)),
    y0: clamp(Math.floor(rect.minY * n)), y1: clamp(Math.floor(rect.maxY * n - e)),
  };
}

function scaleRect(rect, f) {
  const cx = (rect.minX + rect.maxX) / 2, cy = (rect.minY + rect.maxY) / 2;
  const hw = ((rect.maxX - rect.minX) / 2) * f, hh = ((rect.maxY - rect.minY) / 2) * f;
  return { minX: cx - hw, maxX: cx + hw, minY: cy - hh, maxY: cy + hh };
}

/**
 * The tiles to prefetch for a view, best first: the view one zoom in (half
 * the area, around the centre), one zoom out (twice it), then the ring of
 * tiles just outside the view at its own zoom. Zoom in leads because it is
 * the move that waits longest — four new tiles for every one on screen.
 *
 * `z` is the source's tile zoom for the current camera. A level outside the
 * source's minzoom..maxzoom is skipped: below minzoom there are no tiles, and
 * above maxzoom MapLibre overzooms the maxzoom tile already on screen, so
 * there is nothing new to fetch. A camera already past maxzoom fetches
 * nothing for that source at all (the relief stops at 12, so from 13 up):
 * the view is drawn from stretched tiles, and the ones a pan or a zoom out
 * would need are few, large and already fetched on the way in.
 *
 * `zoomIn: false` leaves the zoom in out, for the zooms where zoom-ahead
 * (useZoomAhead) fetches and parses all of it itself: fetched here too, the
 * same tiles would cross the network twice at once.
 */
export function tilesToPrefetch(rect, z, { minzoom = 0, maxzoom = 22, zoomIn = true } = {}, limit = Infinity) {
  if (z > maxzoom) return [];
  const inZoom = (lz) => lz >= minzoom && lz <= maxzoom;
  const groups = [];
  const range = (r, lz) => {
    const out = [];
    const t = tileRange(r, lz);
    for (let x = t.x0; x <= t.x1; x++) for (let y = t.y0; y <= t.y1; y++) out.push({ z: lz, x, y });
    return out;
  };
  if (zoomIn && inZoom(z + 1)) groups.push(range(scaleRect(rect, 0.5), z + 1));
  if (z - 1 >= 0 && inZoom(z - 1)) groups.push(range(scaleRect(rect, 2), z - 1));
  if (inZoom(z)) {
    const inner = tileRange(rect, z);
    const n = 2 ** z;
    const ring = [];
    for (let x = inner.x0 - 1; x <= inner.x1 + 1; x++) {
      for (let y = inner.y0 - 1; y <= inner.y1 + 1; y++) {
        if (x < 0 || y < 0 || x >= n || y >= n) continue;
        if (x >= inner.x0 && x <= inner.x1 && y >= inner.y0 && y <= inner.y1) continue;
        ring.push({ z, x, y });
      }
    }
    groups.push(ring);
  }
  // Nearest the centre first within each group, so a cap cuts the far edge.
  const cx = (rect.minX + rect.maxX) / 2, cy = (rect.minY + rect.maxY) / 2;
  const dist = (t) => {
    const n = 2 ** t.z;
    return Math.hypot((t.x + 0.5) / n - cx, (t.y + 0.5) / n - cy);
  };
  const out = [];
  for (const g of groups) {
    g.sort((a, b) => dist(a) - dist(b));
    for (const t of g) {
      if (out.length >= limit) return out;
      out.push(t);
    }
  }
  return out;
}

/**
 * A tile's URL from a source's `tiles` templates, the way MapLibre builds it
 * (OverscaledTileID.canonical.url): the same template pick, the same tokens.
 * Null for a template with a token this does not reproduce, rather than a URL
 * that would miss the cache and cost bytes for nothing.
 */
export function tileUrl(templates, { z, x, y }, { scheme = "xyz", pixelRatio = 1 } = {}) {
  if (!templates?.length) return null;
  const t = templates[(x + y) % templates.length];
  if (/\{quadkey\}|\{bbox-epsg-3857\}/.test(t)) return null;
  return t
    .replace(/{prefix}/g, (x % 16).toString(16) + (y % 16).toString(16))
    .replace(/{z}/g, String(z))
    .replace(/{x}/g, String(x))
    .replace(/{y}/g, String(scheme === "tms" ? 2 ** z - y - 1 : y))
    .replace(/{ratio}/g, pixelRatio > 1 ? "@2x" : "");
}

/**
 * The URL that actually goes on the wire for a transformed request.
 *
 * useMapInit's transformRequest wraps vector tiles as `pmt://<http URL>`, and
 * the pmt handler fetches the wrapped URL unchanged, so the HTTP cache entry
 * is the inner URL. If a protocol ever answers from somewhere other than that
 * URL (offline packs, Phase 5), this unwrapping no longer matches what is
 * cached, and that source should be left out of the prefetch instead.
 * Null for anything that is not http(s) once unwrapped.
 */
export function networkUrl(url, base) {
  const wrapped = /^[a-z][a-z0-9+.-]*:\/\/(https?:\/\/.+)$/i.exec(url);
  const inner = wrapped && !/^https?:/i.test(url) ? wrapped[1] : url;
  let u;
  try { u = new URL(inner, base); } catch { return null; }
  return u.protocol === "http:" || u.protocol === "https:" ? u.href : null;
}

/**
 * Bytes spent in a rolling window. Measured from what came back rather than
 * guessed, because tile weight varies tenfold between a desert and a city.
 */
export class ByteBudget {
  constructor(limit = BYTE_BUDGET_PER_MINUTE, windowMs = BUDGET_WINDOW_MS, now = () => Date.now()) {
    this.limit = limit;
    this.windowMs = windowMs;
    this.now = now;
    this.entries = [];
  }

  spend(bytes) {
    this.entries.push({ at: this.now(), bytes });
  }

  spent() {
    const cutoff = this.now() - this.windowMs;
    this.entries = this.entries.filter((e) => e.at > cutoff);
    return this.entries.reduce((s, e) => s + e.bytes, 0);
  }

  exhausted() {
    return this.spent() >= this.limit;
  }
}

/**
 * The tiles a source's TileManager holds, as "z/x/y" of their canonical IDs:
 * the ones in view (public getIds/getTileByID), and the out-of-view cache,
 * which has no public accessor. Read defensively — a MapLibre that renames
 * that field only means a few cached tiles may be fetched again from the
 * HTTP cache, which costs nothing on the network.
 */
export function heldTiles(tileManager) {
  const held = new Set();
  const add = (tile) => {
    const c = tile?.tileID?.canonical;
    if (c) held.add(`${c.z}/${c.x}/${c.y}`);
  };
  try {
    for (const id of tileManager?.getIds?.() ?? []) add(tileManager.getTileByID(id));
  } catch { /* no tiles to report */ }
  try {
    for (const entries of Object.values(tileManager?._outOfViewCache?.data ?? {})) {
      for (const e of entries) add(e.value);
    }
  } catch { /* private field changed shape: see above */ }
  return held;
}

/** The tile zoom MapLibre uses for a source at this camera (coveringZoomLevel). */
function sourceTileZoom(mapZoom, source, tileManager) {
  const z = mapZoom + Math.log2(MAP_TILE_SIZE / (source.tileSize || MAP_TILE_SIZE));
  // Raster sources round; a raster-dem draped as terrain floors, like vectors.
  const round = source.roundZoom && !tileManager?.usedForTerrain;
  return round ? Math.round(z) : Math.floor(z);
}

/**
 * Wire the prefetch to a map. Returns a function that detaches it and aborts
 * anything in flight. Everything it touches in the browser can be passed in,
 * for tests.
 */
export function attachTilePrefetch(map, {
  fetchImpl = (...a) => globalThis.fetch(...a),
  doc = globalThis.document,
  nav = globalThis.navigator,
  base = globalThis.location?.href,
  budget = new ByteBudget(),
  prefetched = SESSION_PREFETCHED,
  sources = PREFETCH_SOURCES,
  concurrency = CONCURRENCY,
  limit = MAX_TILES_PER_SETTLE,
  skipZoomIn = () => false,
} = {}) {
  let current = null;
  // The first settle after load counts: the map has just drawn a view and the
  // person has not moved yet.
  let pending = true;
  const inflight = new Set();

  // Hidden: nobody is about to move the map. Save-Data: the person asked for
  // fewer bytes, and a prefetch is bytes they may never use.
  const shouldSkip = () => !!doc?.hidden || nav?.connection?.saveData === true;

  const abort = () => {
    current?.abort();
    current = null;
  };

  // The URLs and request options for this settle, round-robin across sources
  // so the relief is not starved by the vector tiles under one shared cap.
  const plan = async () => {
    const rm = map._requestManager;
    // Without the map's transformRequest there is no knowing what MapLibre
    // will ask for, and a guessed URL is a fetch the cache never answers.
    if (!rm?.transformRequest) return [];
    const b = map.getBounds();
    const rect = viewRect({ west: b.getWest(), south: b.getSouth(), east: b.getEast(), north: b.getNorth() });
    const zoom = map.getZoom();
    const zoomIn = !skipZoomIn(zoom);
    const perSource = [];
    for (const id of sources) {
      const source = map.getSource(id);
      if (!source?.tiles?.length) continue;
      const tm = map.style?.tileManagers?.[id];
      const held = heldTiles(tm);
      const z = sourceTileZoom(zoom, source, tm);
      const tiles = tilesToPrefetch(rect, z, { minzoom: source.minzoom, maxzoom: source.maxzoom, zoomIn })
        .filter((t) => !held.has(`${t.z}/${t.x}/${t.y}`));
      perSource.push({ source, tiles });
    }
    const picked = [];
    for (let i = 0; picked.length < limit && perSource.some((s) => i < s.tiles.length); i++) {
      for (const s of perSource) if (i < s.tiles.length && picked.length < limit) picked.push({ source: s.source, tile: s.tiles[i] });
    }
    const jobs = [];
    const seen = new Set();
    for (const { source, tile } of picked) {
      const raw = tileUrl(source.tiles, tile, { scheme: source.scheme, pixelRatio: map.getPixelRatio?.() ?? 1 });
      if (!raw) continue;
      const req = await rm.transformRequest(raw, "Tile");
      const url = networkUrl(req?.url ?? raw, base);
      if (!url || seen.has(url) || prefetched.has(url) || inflight.has(url)) continue;
      seen.add(url);
      jobs.push({ url, headers: req?.headers, credentials: req?.credentials });
    }
    return jobs;
  };

  const run = async () => {
    abort();
    if (shouldSkip() || budget.exhausted()) return;
    const ctrl = new AbortController();
    current = ctrl;
    let queue;
    try { queue = await plan(); } catch { return; }
    if (ctrl.signal.aborted) return;
    const worker = async () => {
      while (queue.length && !ctrl.signal.aborted) {
        // Checked before every fetch, not once per settle: the tab can be
        // hidden, or the minute's budget spent, part way through a ring.
        if (shouldSkip() || budget.exhausted()) return;
        const job = queue.shift();
        if (prefetched.has(job.url) || inflight.has(job.url)) continue;
        inflight.add(job.url);
        try {
          const init = { priority: "low", signal: ctrl.signal };
          if (job.headers) init.headers = job.headers;
          if (job.credentials) init.credentials = job.credentials;
          const res = await fetchImpl(job.url, init);
          // The body has to be read for the cache to keep the whole entry.
          const buf = await res.arrayBuffer();
          // The wire size where the server says it (gzip), else the body.
          const wire = Number(res.headers?.get?.("Content-Length"));
          budget.spend(Number.isFinite(wire) && wire > 0 ? wire : buf.byteLength);
          // Any answer counts as done, a 204 or a 404 included: asking again
          // next settle would only get the same answer.
          prefetched.add(job.url);
        } catch {
          // Aborted or a network error: not cached, so fair game next settle.
        } finally {
          inflight.delete(job.url);
        }
      }
    };
    await Promise.all(Array.from({ length: concurrency }, worker));
    if (current === ctrl) current = null;
  };

  // The camera moving again means the guess was for a view nobody is staying
  // on; its fetches would only queue ahead of the tiles the new view needs.
  const onMoveStart = () => abort();
  const onMoveEnd = () => { pending = true; };
  // `idle` rather than `moveend`: after a move MapLibre is still loading the
  // view's own tiles, and those come first.
  const onIdle = () => {
    if (!pending) return;
    pending = false;
    run();
  };

  map.on("movestart", onMoveStart);
  map.on("moveend", onMoveEnd);
  map.on("idle", onIdle);
  return () => {
    map.off("movestart", onMoveStart);
    map.off("moveend", onMoveEnd);
    map.off("idle", onIdle);
    abort();
  };
}

/**
 * Warm the HTTP cache with the tiles the next move is likely to need.
 * `zoomAhead`: whether useZoomAhead is mounted beside it, and so owns the
 * zoom in wherever it runs.
 */
export function useTilePrefetch(map, ready, { zoomAhead = true } = {}) {
  useEffect(() => {
    if (!ready || !map) return undefined;
    return attachTilePrefetch(map, zoomAhead ? { skipZoomIn: (zoom) => zoomAheadActive(zoom) } : {});
  }, [map, ready, zoomAhead]);
}
