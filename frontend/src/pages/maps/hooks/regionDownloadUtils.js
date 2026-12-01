// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// ---------------------------------------------------------------------------
// regionDownloadUtils — co-located helpers for useRegionDownload.
//
// These are the DECOUPLED pieces of the region-download flow: they take `map`
// (and a version snapshot) as explicit arguments and share NONE of the hook's
// React state or refs, so they live cleanly at module scope. The stateful
// drawing/polling state machine stays inside the hook itself (useRegionDownload.js).
//
// Contents:
//   • formatBytes            — download-size label formatter (pure)
//   • waitForTilesHealthy    — poll go-pmtiles until it serves again post-restart
//   • refreshTiles           — reload what a tile-version change touched: the
//                              merged tiles of changed cells, other sources by
//                              re-pointing them at their fresh ?v=mtime URL
//   • staleMergedTile        — the merged tile a map `error` event says was
//                              refused as stale (a 409), or null
//   • retryErroredTiles      — reload those tiles once the version is checked
//   • ensureDemSource        — lazily add the DEM + hillshade layers once data exists
//   • applyPackRegions       — hide the overlay's public lands where a pack draws them
//   • sameFilter             — two layer filters compared by what they say (pure)
// ---------------------------------------------------------------------------
import { api } from "../../../api/client";
import { buildSourceUrl, buildDemSources, TILESET_NAMES } from "../style/sources";
import { buildHillshade, hillshadeBeforeId } from "../style/layers/hillshade";
import { overlayPublicLandFilters, packRegions } from "../style/layers/publiclands";
import { MERGED_SOURCE } from "../style";
import {
  currentTileVersions, setTileVersions, diffTileVersions, tileChanged, anyTileChanged,
} from "../tileVersions";

// The sources that read the merged tiles: the merged source itself, and the
// z0-7 overview that reads the same URLs (mergeSources).
export const MERGED_READERS = [MERGED_SOURCE, "basemap_overview"];

// Filters compared by what they say. Both sides are plain JSON (a style
// expression and MapLibre's clone of one), so their serialisations match
// exactly when the filters do.
export const sameFilter = (a, b) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);

/**
 * Filters the overlay's public-land layers to [regions], the regions whose
 * pack is installed (publiclands.js packRegions), so the pack alone draws
 * them. Returns the ids of the layers it wrote.
 *
 * Written only where the filter differs. Those layers read the merged `tiles`
 * source, and in MapLibre 6 a setFilter reloads that whole source: the
 * out-of-view cache emptied and every tile on screen parsed again. The first
 * style already carries the regions the first version check found (useMapInit,
 * webStyle), so on a normal start nothing is written; the regions change, and
 * the map reloads, once, when a pack is installed or removed. The layers are
 * all written in the same task, which MapLibre turns into one reload. It also
 * skips a filter equal to the current one, but the rule is kept here, where
 * the cost is, rather than left to an engine detail (the trail mask's rule,
 * in useRegionDownload, is the same).
 */
export function applyPackRegions(map, regions) {
  const written = [];
  for (const [id, filter] of Object.entries(overlayPublicLandFilters(regions))) {
    try {
      if (map.getLayer(id) && !sameFilter(map.getFilter(id), filter)) {
        map.setFilter(id, filter);
        written.push(id);
      }
    } catch { /* style reloading */ }
  }
  return written;
}

// Human-readable label for the estimated download size (basemap + DEM bytes).
export function formatBytes(bytes) {
  if (!bytes || bytes <= 0) return "<1 MB";
  const mb = bytes / 1e6;
  if (mb < 1) return "<1 MB";
  if (mb < 1000) return `~${Math.round(mb)} MB`;
  return `~${(mb / 1000).toFixed(1)} GB`;
}

// Poll a known-present tile until go-pmtiles is serving again after a restart,
// so the subsequent setTiles doesn't land in the ~2s restart window (which would
// error tiles and leave them blank until a manual reload). z0 basemap always
// exists. Bounded so a wedged restart can't hang the refresh loop.
export async function waitForTilesHealthy(isActive, timeoutMs = 15000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    if (isActive && !isActive()) return false;
    try {
      const r = await fetch(`/api/tiles/basemap/0/0/0.mvt?h=${Date.now()}`, {
        method: "GET",
        cache: "no-store",
      });
      if (r.ok) return true;
    } catch {}
    await new Promise((res) => setTimeout(res, 500));
  }
  return false;
}

// Bring the map up to the server's current tile versions, then ensure the DEM
// source exists.
//
// The merged tiles (`tiles`, and `basemap_overview`, which reads them) carry
// the basemap and every area's data in one source. While the server has a
// per-cell manifest (docs/merged-tiles-versions.md), their URL template is
// left alone: each tile's version is applied per request by transformRequest
// (tileVersions), and a change reloads only the tiles in the cells whose
// version moved (refreshChangedTiles). Re-pointing the template instead
// changes every tile's URL at once, so an area install refetched and reparsed
// the whole world, the unchanged planet included (docs/map-performance-audit.md,
// F5).
//
// With no manifest on either side of the change, there is nothing to diff,
// and the merged sources are re-pointed at `?v=merged` as they always were:
// a whole-source reload, but never a stale tile. The same applies to every
// other source here (the DEM), which has one version for all its tiles.
export async function refreshTiles(map) {
  try {
    const version = await api.getTileVersion();
    const style = map.getStyle();
    if (style?.sources) {
      // Moved before any reload, so a reloaded tile is requested under the new
      // version rather than the one it was just found stale under.
      const before = currentTileVersions();
      const after = setTileVersions(version);
      const perCell = !!(before && after);
      // A pack installed or removed changes which archive draws its region's
      // public lands; with the regions unchanged this writes nothing.
      applyPackRegions(map, packRegions(version));

      for (const [key] of Object.entries(style.sources)) {
        if (TILESET_NAMES[key]) {
          if (perCell && key === MERGED_SOURCE) continue;
          const tilesetName = TILESET_NAMES[key];
          const mtime = version[tilesetName];
          const url = buildSourceUrl(key, mtime);
          if (url) {
            const source = map.getSource(key);
            if (source) {
              const current = source.tiles?.[0];
              if (current === url) continue;
              try { source.setTiles([url]); } catch {}
            }
          }
        }
      }

      if (perCell) {
        refreshChangedTiles(map, diffTileVersions(before, after));
      } else {
        // The z0-7 overview reads the merged tiles too (mergeSources); it follows
        // their version so it is cached for good rather than revalidated.
        const overview = map.getSource("basemap_overview");
        const mergedUrl = buildSourceUrl("tiles", version.merged);
        if (overview && map.getSource("tiles") && overview.tiles?.[0] !== mergedUrl) {
          try { overview.setTiles([mergedUrl]); } catch {}
        }
      }

      // DEM source is omitted from the initial style to avoid 404 spam when
      // master_dem.pmtiles hasn't been downloaded yet. Add it (and the hillshade
      // layer) the first time the version endpoint reports a non-zero DEM mtime.
      ensureDemSource(map, version);

      map.triggerRepaint();
    }
  } catch {}
}

/**
 * Reload the merged tiles a manifest change touched, and only those: in the
 * changed cells, every unlisted cell when `default` moved, and z0-7 when `low`
 * did. A diff that moved nothing reloads nothing, which is what keeps the
 * five-minute poll and a tab switch free.
 *
 * MapLibre 6.12's `map.refreshTiles(source, ids)` reloads only tiles in view:
 * it walks the in-view set, skips tiles still loading, and leaves the
 * out-of-view cache alone (TileManager.refreshTiles). A stale tile in that
 * cache would come back on the next pan in its old form, from memory, without
 * a request. Those are evicted here through the cache's own `filter`, the
 * same call MapLibre makes to drop tiles whose icons or glyphs changed
 * (TileManager.reloadTilesForDependencies); a tile not cached is fetched
 * under its new version when it is next needed. `_outOfViewCache` is a
 * private field, so it is read defensively: should a MapLibre upgrade rename
 * it, the in-view tiles still reload and only a cached tile could show its
 * old version until it is evicted.
 *
 * A tile whose request was in flight when the version moved is not reloaded
 * (MapLibre skips loading tiles); it was asked for under the old version, and
 * shows what that version held until its cell next changes or it is evicted.
 */
export function refreshChangedTiles(map, diff) {
  if (!anyTileChanged(diff)) return;
  const stale = (tile) => {
    const c = tile?.tileID?.canonical;
    return !!c && tileChanged(diff, c.z, c.x, c.y);
  };
  for (const id of MERGED_READERS) {
    const tm = map.style?.tileManagers?.[id];
    if (!tm) continue;
    const ids = [];
    const seen = new Set();
    for (const key of tm.getIds?.() ?? []) {
      const tile = tm.getTileByID(key);
      if (!stale(tile)) continue;
      const { z, x, y } = tile.tileID.canonical;
      // Overzoomed tiles above z15 share their canonical tile; MapLibre
      // reloads every in-view tile with a matching canonical ID.
      const k = `${z}/${x}/${y}`;
      if (seen.has(k)) continue;
      seen.add(k);
      ids.push({ z, x, y });
    }
    try { tm._outOfViewCache?.filter?.((tile) => !stale(tile)); } catch { /* see above */ }
    if (ids.length) {
      try { map.refreshTiles(id, ids); } catch { /* source removed meanwhile */ }
    }
  }
}

/**
 * The tile a map `error` event reports as refused for a stale version, as
 * `{ sourceId, z, x, y }`, or null for any other error.
 *
 * The Go tile server answers a merged tile whose `v` is not the tile's
 * current version with a 409 (docs/merged-tiles-spec.md, "Go server
 * deviations", 3). MapLibre fires the failure on the map with the source's
 * id and the tile (TileManager._loadTile). The status is on the error as
 * `status` when MapLibre fetched the tile itself (its AJAXError, which keeps
 * `status` and `url` across the worker boundary). The web map fetches its
 * vector tiles through the `pmt` protocol instead (useMapInit), whose handler
 * throws a plain `Error("HTTP 409")`, so the message is read as well.
 */
export function staleMergedTile(e) {
  if (!e || !MERGED_READERS.includes(e.sourceId)) return null;
  const err = e.error;
  const status = typeof err?.status === "number"
    ? err.status
    : Number(/^HTTP (\d{3})\b/.exec(err?.message ?? "")?.[1]);
  if (status !== 409) return null;
  if (typeof err?.url === "string" && err.url && !err.url.includes("/api/tiles/merged/")) return null;
  const c = e.tile?.tileID?.canonical;
  if (!c) return null;
  return { sourceId: e.sourceId, z: c.z, x: c.x, y: c.y };
}

/**
 * Reload the given tiles (from staleMergedTile) that are still errored and in
 * view, under whatever version tileVersions now gives them.
 *
 * Only errored ones: a tile that has loaded since (refreshChangedTiles
 * reloaded its cell, say) would otherwise be fetched a second time.
 * `map.refreshTiles` in MapLibre 6.12 reloads in-view tiles that are
 * renderable or errored, and leaves loading ones alone. A refused tile that
 * has left the view is not cached by MapLibre, and is requested afresh, under
 * the new version, when it is next needed.
 */
export function retryErroredTiles(map, tiles) {
  const wanted = new Map();
  for (const t of tiles) {
    if (!wanted.has(t.sourceId)) wanted.set(t.sourceId, new Set());
    wanted.get(t.sourceId).add(`${t.z}/${t.x}/${t.y}`);
  }
  for (const [id, keys] of wanted) {
    const tm = map.style?.tileManagers?.[id];
    if (!tm) continue;
    const ids = [];
    const seen = new Set();
    for (const key of tm.getIds?.() ?? []) {
      const tile = tm.getTileByID(key);
      if (tile?.state !== "errored") continue;
      const { z, x, y } = tile.tileID.canonical;
      const k = `${z}/${x}/${y}`;
      if (!keys.has(k) || seen.has(k)) continue;
      seen.add(k);
      ids.push({ z, x, y });
    }
    if (ids.length) {
      try { map.refreshTiles(id, ids); } catch { /* source removed meanwhile */ }
    }
  }
}

// Lazily add the regional DEM source + both hillshade layers the first time the
// version endpoint reports a non-zero DEM mtime (and keep the source URL fresh
// on subsequent merges). No-op until the DEM file actually exists.
//
// The definitions themselves come from the style builders, which is what keeps
// the map the browser assembles at runtime identical to the one the backend
// serves the phone — see buildStyle's `includeDem`.
export function ensureDemSource(map, version) {
  const demMtime = version["master_dem"];
  if (!demMtime) return; // file doesn't exist yet

  const demSources = buildDemSources(demMtime, version["planet_dem_z7"]);

  if (!map.getSource("dem")) {
    const url = buildSourceUrl("dem", demMtime);
    if (!url) return;
    try {
      map.addSource("dem", demSources.dem);
    } catch { return; }
  } else {
    const url = buildSourceUrl("dem", demMtime);
    const source = map.getSource("dem");
    if (url && source.tiles?.[0] !== url) {
      try { source.setTiles([url]); } catch {}
    }
  }

  if (!map.getSource("dem_overview")) {
    try { map.addSource("dem_overview", demSources.dem_overview); } catch {}
  }

  // Under water, and in the order the builder returns them: the overview first,
  // then the sharp regional layer above it. `beforeId` is the same for both, so
  // each insert lands directly under water and above whatever went in before it.
  const beforeId = hillshadeBeforeId(map.getStyle().layers);
  for (const layer of buildHillshade()) {
    if (map.getLayer(layer.id)) continue;
    if (!map.getSource(layer.source)) continue;
    try { map.addLayer(layer, beforeId); } catch {}
  }
}
