// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// Zoom-ahead (pages/maps/hooks/useZoomAhead.js): while the map rests at
// z8-11, the next zoom in is parsed for the whole view and left in each
// source's out-of-view cache, where MapLibre looks before it loads a tile.
// The first blocks drive it over fake tile managers; the last checks the
// MapLibre pieces it relies on against the real package.
import { describe, expect, it, vi } from "vitest";
// Not exported by the package entry; the source is what the bundle is built from.
import { OverscaledTileID } from "../../node_modules/maplibre-gl/src/tile/tile_id.ts";
import { TileManager } from "../../node_modules/maplibre-gl/src/tile/tile_manager.ts";
import { TileCache } from "../../node_modules/maplibre-gl/src/tile/tile_cache.ts";
import {
  attachZoomAhead, tilesAhead, viewTiles, coveringMaxzoom, stitchRelief, zoomAheadActive, mercator,
  ZOOM_MIN, ZOOM_MAX, CACHE_SHARE,
} from "../pages/maps/hooks/useZoomAhead";

describe("when zoom-ahead runs", () => {
  it("runs in the overview band and nowhere else", () => {
    // Above it the views are small and the HTTP prefetch suffices; below it
    // the tiles are few and cheap.
    expect(zoomAheadActive(ZOOM_MIN, {})).toBe(true);
    expect(zoomAheadActive(9.5, {})).toBe(true);
    expect(zoomAheadActive(ZOOM_MAX, {})).toBe(false);
    expect(zoomAheadActive(ZOOM_MIN - 0.1, {})).toBe(false);
  });

  it("stays off on a machine short of memory, or when data is to be saved", () => {
    // A whole extra zoom level of parsed tiles is hundreds of megabytes.
    expect(zoomAheadActive(9, { deviceMemory: 2 })).toBe(false);
    expect(zoomAheadActive(9, { deviceMemory: 8 })).toBe(true);
    expect(zoomAheadActive(9, { connection: { saveData: true } })).toBe(false);
  });
});

// A tile the way the tile manager holds one: an id, and data or not.
class FakeTile {
  constructor(tileID, size) {
    this.tileID = tileID;
    this.tileSize = size;
    this.state = "loading";
  }
  hasData() { return this.state === "loaded"; }
}
const tileAt = (z, x, y, state = "loaded") => {
  const t = new FakeTile(new OverscaledTileID(z, 0, z, x, y), 512);
  t.state = state;
  return t;
};

// A tile manager over the real TileCache, with in-view tiles, a source whose
// loadTile resolves when the test says so, and a record of what it was asked.
function fakeManager(inView, { type = "vector", maxzoom = 14, cacheMax = 500 } = {}) {
  const view = new Map(inView.map((t) => [t.tileID.key, t]));
  const pending = [];
  const source = {
    type, maxzoom, tileSize: 512,
    loadTile: vi.fn((tile) => new Promise((resolve) => pending.push(() => { tile.state = "loaded"; resolve(); }))),
    abortTile: vi.fn(),
    unloadTile: vi.fn(),
  };
  const cache = new TileCache(cacheMax, () => {});
  return {
    used: true,
    source, pending, cache,
    getSource: () => source,
    _inViewTiles: {
      getAllIds: () => [...view.keys()],
      getTileById: (k) => view.get(k),
    },
    _outOfViewCache: cache,
  };
}

describe("which tiles are ahead", () => {
  it("takes the zoom most tiles in view share, with data", () => {
    // A parent kept for a missing tile is not a zoom to zoom in from.
    const tm = fakeManager([tileAt(10, 1, 1), tileAt(10, 2, 1), tileAt(9, 0, 0), tileAt(10, 3, 1, "loading")]);
    expect(viewTiles(tm).map((t) => t.tileID.key)).toHaveLength(2);
    expect(viewTiles(tm).every((t) => t.tileID.overscaledZ === 10)).toBe(true);
  });

  it("is four children per tile, nearest the centre first", () => {
    const tm = fakeManager([tileAt(10, 100, 100), tileAt(10, 101, 100)]);
    // The centre is the middle of the right-hand tile.
    const centre = { x: 101.5 / 1024, y: 100.5 / 1024 };
    const ids = tilesAhead(tm, centre);
    expect(ids).toHaveLength(8);
    expect(ids.every((id) => id.canonical.z === 11)).toBe(true);
    expect(ids.slice(0, 4).every((id) => id.canonical.x >= 202)).toBe(true);
  });

  it("is one larger copy of the same tile past the source's maxzoom", () => {
    // Overscaled: the overview (maxzoom 7) drawn at z9 is still a parse per
    // zoom, so it is still worth doing ahead.
    const t = new FakeTile(new OverscaledTileID(9, 0, 7, 20, 30), 512);
    t.state = "loaded";
    const ids = tilesAhead(fakeManager([t], { maxzoom: 7 }), { x: 0, y: 0 });
    expect(ids).toHaveLength(1);
    expect(ids[0].overscaledZ).toBe(10);
    expect(ids[0].canonical.z).toBe(7);
  });

  it("names a sliced overzoom tile the way the map does", () => {
    // MapLibre 6 cuts an overzoomed vector tile per visible tile, each with
    // its own z/x/y, up to the map's maxZoom less zoomLevelsToOverscale. A
    // child named as one stretched maxzoom tile would sit in the cache
    // unfound while the map parsed its own.
    const t = tileAt(10, 100, 100);
    const tm = fakeManager([t], { maxzoom: 7 });
    tm.map = { _zoomLevelsToOverscale: 4, getMaxZoom: () => 17 };
    expect(coveringMaxzoom(tm)).toBe(13);
    const ids = tilesAhead(tm, { x: 0, y: 0 });
    expect(ids).toHaveLength(4);
    expect(ids.every((id) => id.canonical.z === 11 && id.overscaledZ === 11)).toBe(true);
    // The relief is a raster: it is stretched past its maxzoom, not cut.
    expect(coveringMaxzoom({ ...tm, getSource: () => ({ type: "raster-dem", maxzoom: 12 }) })).toBe(12);
  });

  it("leaves out what the source already holds", () => {
    const tm = fakeManager([tileAt(10, 100, 100)]);
    const child = new OverscaledTileID(11, 0, 11, 200, 200);
    tm.cache.add(child, new FakeTile(child, 512));
    expect(tilesAhead(tm, { x: 0, y: 0 }).map((id) => id.key)).not.toContain(child.key);
  });
});

// A map with an event bus over the fake managers.
function fakeMap(managers, { zoom = 10 } = {}) {
  const handlers = {};
  return {
    style: { tileManagers: managers },
    getZoom: () => zoom,
    getCenter: () => ({ lng: 0, lat: 0 }),
    on(t, f) { (handlers[t] ||= []).push(f); },
    off(t, f) { handlers[t] = (handlers[t] || []).filter((h) => h !== f); },
    fire(t, e = {}) { for (const f of handlers[t] || []) f(e); },
  };
}
const flush = () => new Promise((r) => setTimeout(r, 0));
const finishAll = async (tm) => { while (tm.pending.length) { tm.pending.shift()(); await flush(); } };

describe("zoom-ahead on a map", () => {
  const nav = { deviceMemory: 8 };

  it("parses the next zoom on the first rest and leaves it in the out-of-view cache", async () => {
    const tm = fakeManager([tileAt(10, 511, 511), tileAt(10, 512, 511)]);
    const map = fakeMap({ tiles: tm });
    attachZoomAhead(map, { doc: {}, nav });
    map.fire("idle");
    await flush();
    await finishAll(tm);
    expect(tm.source.loadTile).toHaveBeenCalledTimes(8);
    // Where TileManager._addTile will find them on the zoom in.
    const child = new OverscaledTileID(11, 0, 11, 1022, 1022);
    expect(tm.cache.has(child)).toBe(true);
    expect(tm.cache.get(child).hasData()).toBe(true);
  });

  it("abandons what is in flight the moment the map moves", async () => {
    // Its jobs would queue ahead of the tiles the new view needs.
    const tm = fakeManager([tileAt(10, 511, 511)]);
    const map = fakeMap({ tiles: tm });
    attachZoomAhead(map, { doc: {}, nav, concurrency: 2 });
    map.fire("idle");
    await flush();
    expect(tm.source.loadTile).toHaveBeenCalledTimes(2);
    map.fire("movestart");
    expect(tm.source.abortTile).toHaveBeenCalledTimes(2);
    await finishAll(tm);
    // Nothing aborted is cached, and nothing after the move was started.
    expect(tm.cache.order).toHaveLength(0);
    expect(tm.source.loadTile).toHaveBeenCalledTimes(2);
  });

  it("does nothing outside the band, or while the tab is hidden", async () => {
    const tm = fakeManager([tileAt(13, 1, 1)]);
    const m2 = fakeMap({ tiles: tm }, { zoom: 13 });
    attachZoomAhead(m2, { doc: {}, nav });
    m2.fire("idle");
    const m3 = fakeMap({ tiles: tm });
    attachZoomAhead(m3, { doc: { hidden: true }, nav });
    m3.fire("idle");
    await flush();
    expect(tm.source.loadTile).not.toHaveBeenCalled();
  });

  it("runs once per rest, not on every idle", async () => {
    // idle fires again whenever anything redraws; one view is parsed once.
    const tm = fakeManager([tileAt(10, 511, 511)]);
    const map = fakeMap({ tiles: tm });
    attachZoomAhead(map, { doc: {}, nav });
    map.fire("idle");
    await flush();
    await finishAll(tm);
    map.fire("idle");
    await flush();
    expect(tm.source.loadTile).toHaveBeenCalledTimes(4);
  });

  it("skips sources nobody draws, and raster imagery", async () => {
    const unused = fakeManager([tileAt(10, 511, 511)]);
    unused.used = false;
    const raster = fakeManager([tileAt(10, 511, 511)], { type: "raster" });
    const map = fakeMap({ unused, raster });
    attachZoomAhead(map, { doc: {}, nav });
    map.fire("idle");
    await flush();
    expect(unused.source.loadTile).not.toHaveBeenCalled();
    expect(raster.source.loadTile).not.toHaveBeenCalled();
  });

  it("fills at most part of a source's cache", () => {
    // The cache also holds the zooms the person came through; zoom-ahead
    // must not evict all of them for a guess.
    const tm = fakeManager(Array.from({ length: 30 }, (_, i) => tileAt(10, 500 + i, 500)), { cacheMax: 40 });
    const map = fakeMap({ tiles: tm });
    attachZoomAhead(map, { doc: {}, nav, concurrency: 200 });
    map.fire("idle");
    return flush().then(() => {
      expect(tm.source.loadTile).toHaveBeenCalledTimes(40 * CACHE_SHARE);
    });
  });

  it("keeps the map's own copy when the map took the tile meanwhile", async () => {
    const tm = fakeManager([tileAt(10, 511, 511)]);
    const map = fakeMap({ tiles: tm });
    attachZoomAhead(map, { doc: {}, nav, concurrency: 1 });
    map.fire("idle");
    await flush();
    const first = tm.source.loadTile.mock.calls[0][0];
    // The map put its own copy of that tile in the cache.
    tm.cache.add(first.tileID, new FakeTile(first.tileID, 512));
    tm.pending.shift()();
    await flush();
    expect(tm.source.unloadTile).toHaveBeenCalledWith(first);
  });
});

describe("relief tiles parsed ahead", () => {
  // A relief tile with a DEM that records what it was stitched to.
  const relief = (x, y) => {
    const t = tileAt(11, x, y);
    t.dem = { backfillBorder: vi.fn() };
    t.neighboringTiles = {};
    for (const [dx, dy] of [[-1, 0], [1, 0], [0, -1], [0, 1], [-1, -1], [1, 1], [-1, 1], [1, -1]]) {
      t.neighboringTiles[new OverscaledTileID(11, 0, 11, x + dx, y + dy).key] = { backfilled: false };
    }
    return t;
  };

  it("stitches neighbours' edges, once", () => {
    // MapLibre does this when a tile loads next to one in view; tiles parsed
    // here skip that path, and unstitched relief draws a seam at every edge.
    const a = relief(10, 10), b = relief(11, 10);
    stitchRelief(a, b);
    expect(a.dem.backfillBorder).toHaveBeenCalledWith(b.dem, 1, 0);
    expect(a.needsHillshadePrepare).toBe(true);
    stitchRelief(a, b);
    expect(a.dem.backfillBorder).toHaveBeenCalledTimes(1);
  });

  it("leaves tiles that are not neighbours alone", () => {
    const a = relief(10, 10), far = relief(13, 10);
    stitchRelief(a, far);
    expect(a.dem.backfillBorder).not.toHaveBeenCalled();
  });
});

describe("relief parsed ahead on a map", () => {
  it("stitches the tiles it parsed to each other", async () => {
    // The zoom in draws them from the cache side by side, and MapLibre only
    // stitches a tile as it loads into view.
    const tm = fakeManager([tileAt(10, 511, 511)], { type: "raster-dem", maxzoom: 12 });
    tm.source.loadTile = vi.fn(async (tile) => {
      const { x, y } = tile.tileID.canonical;
      tile.dem = { backfillBorder: vi.fn() };
      tile.neighboringTiles = {};
      for (const [dx, dy] of [[-1, 0], [1, 0], [0, -1], [0, 1]]) {
        tile.neighboringTiles[new OverscaledTileID(11, 0, 11, x + dx, y + dy).key] = { backfilled: false };
      }
      tile.state = "loaded";
    });
    const map = fakeMap({ dem: tm });
    attachZoomAhead(map, { doc: {}, nav: { deviceMemory: 8 } });
    map.fire("idle");
    await flush();
    await flush();
    const tiles = tm.source.loadTile.mock.calls.map((c) => c[0]);
    expect(tiles).toHaveLength(4);
    // Each of the four has two neighbours among the others, both edges done.
    for (const t of tiles) expect(t.dem.backfillBorder).toHaveBeenCalledTimes(2);
  });
});

describe("zoom-ahead against the real maplibre-gl", () => {
  it("finds the tile manager's cache where TileManager._addTile looks", () => {
    // If _addTile stops taking tiles from _outOfViewCache, everything parsed
    // ahead is thrown away unseen.
    const src = TileManager.prototype._addTile.toString();
    expect(src).toMatch(/_outOfViewCache\.getAndRemove\(/);
    expect(typeof TileCache.prototype.has).toBe("function");
    expect(typeof TileCache.prototype.add).toBe("function");
  });

  it("keys a cached tile so a child built here is found by the map's own id", () => {
    const cache = new TileCache(10, () => {});
    const parent = new OverscaledTileID(10, 0, 10, 100, 200);
    const [child] = parent.children(14);
    cache.add(child, { tileID: child });
    expect(cache.getAndRemove(new OverscaledTileID(11, 0, 11, 200, 400))).toEqual({ tileID: child });
  });

  it("asks a tile for the stitching it needs where MapLibre does", () => {
    // tile_manager_raster_dem's fillBorder, mirrored by stitchRelief.
    const src = TileManager.prototype._tileLoaded.toString();
    expect(src).toMatch(/backfillDEM/);
  });

  it("reads a centre as Web Mercator, y down like tiles", () => {
    expect(mercator({ lng: 0, lat: 0 })).toEqual({ x: 0.5, y: 0.5 });
    expect(mercator({ lng: -180, lat: 85.0511287798066 }).y).toBeCloseTo(0, 6);
  });
});
