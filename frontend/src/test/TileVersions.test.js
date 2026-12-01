// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// Per-cell versions for the merged tiles (docs/merged-tiles-versions.md;
// docs/map-performance-plan.md, Phase 3D): each tile asks for its own cell's
// version, and a change reloads only the tiles whose cells moved, never the
// whole world (docs/map-performance-audit.md, F5).
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api/client', () => ({ api: { getTileVersion: vi.fn() } }));

import { api } from '../api/client';
import {
  tileVersion, versionedTileUrl, setTileVersions, currentTileVersions, parseTileVersions, diffTileVersions,
} from '../pages/maps/tileVersions';
import { webTransformRequest } from '../pages/maps/hooks/useMapInit';
import { refreshTiles } from '../pages/maps/hooks/regionDownloadUtils';
import { tileVersionChanged } from '../pages/maps/hooks/useRegionDownload';
import { attachTilePrefetch, tileUrl, networkUrl } from '../pages/maps/hooks/useTilePrefetch';

const MERGED = 'a0a0a0a0a0a0a0a0';
const TEMPLATE = `/api/tiles/merged/{z}/{x}/{y}.mvt?v=${MERGED}`;

// The doc's own example manifest, with one more cell.
const MANIFEST = {
  schema: 1,
  cell_zoom: 8,
  low: '3f9c0a1b2d4e5f60',
  default: 'a1b2c3d4e5f60718',
  cells: { '44/90': '0c1d2e3f40516273', '45/90': '8495a6b7c8d9eaf0' },
};

const answer = (cells, merged = MERGED) => ({ master_dem: 0, planet_dem_z7: 0, merged, cells });

beforeEach(() => {
  setTileVersions(null);
  api.getTileVersion.mockReset();
});

describe('a merged tile\'s version', () => {
  // The doc's examples. The backend and the Go server compute the same
  // mapping; any disagreement is a 409 for every tile in that cell.
  it('is low below z8', () => {
    expect(tileVersion(MANIFEST, 7, 22, 45)).toBe(MANIFEST.low);
    expect(tileVersion(MANIFEST, 0, 0, 0)).toBe(MANIFEST.low);
  });

  it('is its own cell\'s at z8', () => {
    expect(tileVersion(MANIFEST, 8, 44, 90)).toBe(MANIFEST.cells['44/90']);
  });

  it('is its z8 ancestor\'s cell\'s at z15', () => {
    // 5637 >> 7 = 44, 11647 >> 7 = 90
    expect(tileVersion(MANIFEST, 15, 5637, 11647)).toBe(MANIFEST.cells['44/90']);
    // 5760 >> 7 = 45
    expect(tileVersion(MANIFEST, 15, 5760, 11647)).toBe(MANIFEST.cells['45/90']);
  });

  it('is default for a cell the manifest does not list', () => {
    expect(tileVersion(MANIFEST, 12, 0, 0)).toBe(MANIFEST.default);
  });

  it('is written into the tile URL in place of the template\'s', () => {
    setTileVersions(answer(MANIFEST));
    expect(versionedTileUrl(`/api/tiles/merged/15/5637/11647.mvt?v=${MERGED}`))
      .toBe(`/api/tiles/merged/15/5637/11647.mvt?v=${MANIFEST.cells['44/90']}`);
    expect(versionedTileUrl(`/api/tiles/merged/7/22/45.mvt?v=${MERGED}`))
      .toBe(`/api/tiles/merged/7/22/45.mvt?v=${MANIFEST.low}`);
    // A template built before the version was known, and one carrying more
    // than a version, still come out as one well-formed query.
    expect(versionedTileUrl('/api/tiles/merged/8/44/90.mvt'))
      .toBe(`/api/tiles/merged/8/44/90.mvt?v=${MANIFEST.cells['44/90']}`);
    expect(versionedTileUrl(`/api/tiles/merged/8/44/90.mvt?v=${MERGED}&r=5`))
      .toBe(`/api/tiles/merged/8/44/90.mvt?v=${MANIFEST.cells['44/90']}&r=5`);
  });

  // The doc's "When the file is missing": without a manifest, every merged
  // tile uses the single merged version, which is the template's own.
  it('is the template\'s single version when there is no manifest', () => {
    setTileVersions(answer(null));
    const url = `/api/tiles/merged/15/5637/11647.mvt?v=${MERGED}`;
    expect(versionedTileUrl(url)).toBe(url);
  });

  // A schema this reader does not know means the same as no file at all.
  it('falls back when the manifest is in a form it does not know', () => {
    expect(parseTileVersions({ ...MANIFEST, schema: 2 })).toBeNull();
    expect(parseTileVersions({ ...MANIFEST, cell_zoom: 9 })).toBeNull();
    setTileVersions(answer({ ...MANIFEST, schema: 2 }));
    expect(currentTileVersions()).toBeNull();
  });
});

describe('the map\'s transformRequest', () => {
  const ORIGIN = 'https://maps.example.org';

  it('puts the merged tile\'s own version on its URL', () => {
    setTileVersions(answer(MANIFEST));
    expect(webTransformRequest(`/api/tiles/merged/9/88/180.mvt?v=${MERGED}`, 'Tile', ORIGIN).url)
      .toBe(`pmt://${ORIGIN}/api/tiles/merged/9/88/180.mvt?v=${MANIFEST.cells['44/90']}`);
  });

  // The DEM, the other archives, the sprite and the glyphs each have one
  // version for all their tiles; rewriting theirs would ask for a version
  // the server never made.
  it('leaves every URL that is not a merged tile alone', () => {
    setTileVersions(answer(MANIFEST));
    expect(webTransformRequest('/api/tiles/master_dem/9/88/180.webp?v=17', 'Tile', ORIGIN))
      .toEqual({ url: `${ORIGIN}/api/tiles/master_dem/9/88/180.webp?v=17` });
    expect(webTransformRequest('/api/tiles/master_contours/9/88/180.mvt?v=17', 'Tile', ORIGIN))
      .toEqual({ url: `pmt://${ORIGIN}/api/tiles/master_contours/9/88/180.mvt?v=17` });
    expect(webTransformRequest('/api/tiles/basemap/9/88/180.mvt', 'Tile', ORIGIN))
      .toEqual({ url: `pmt://${ORIGIN}/api/tiles/basemap/9/88/180.mvt` });
    expect(webTransformRequest('/api/map/sprite.json?v=3', 'SpriteJSON', ORIGIN))
      .toEqual({ url: `${ORIGIN}/api/map/sprite.json?v=3` });
    expect(webTransformRequest('https://elsewhere.example/a.mvt', 'Tile', ORIGIN)).toBeUndefined();
  });
});

// Held tiles in four places: z8 cell 44/90 (listed), 45/90 (listed),
// 10/10 (unlisted), and z6 (low). Each source's in-view tiles and its
// out-of-view cache are kept apart, the way MapLibre 6.12 keeps them.
const tile = (z, x, y) => ({ tileID: { canonical: { z, x, y } } });
const IN_44_90 = [tile(12, 707, 1442), tile(10, 177, 361)];
const IN_45_90 = [tile(12, 720, 1440)];
const IN_10_10 = [tile(12, 160, 160)];
const LOW = [tile(6, 11, 22)];
const CACHED_44_90 = tile(14, 2820, 5770);
const CACHED_10_10 = tile(14, 640, 640);

function fakeCache(tiles) {
  const data = {};
  tiles.forEach((t, i) => { data[`k${i}`] = [{ value: t }]; });
  return {
    data,
    filter(fn) {
      for (const k of Object.keys(data)) {
        data[k] = data[k].filter((e) => fn(e.value));
        if (!data[k].length) delete data[k];
      }
    },
    held: () => Object.values(data).flat().map((e) => key(e.value)),
  };
}

const key = (t) => `${t.tileID.canonical.z}/${t.tileID.canonical.x}/${t.tileID.canonical.y}`;

function fakeTileManager(inView, cached) {
  const byId = new Map(inView.map((t) => [key(t), t]));
  return { getIds: () => [...byId.keys()], getTileByID: (id) => byId.get(id), _outOfViewCache: fakeCache(cached) };
}

function fakeMap() {
  const sources = {
    tiles: { tiles: [TEMPLATE], setTiles: vi.fn() },
    basemap_overview: { tiles: [TEMPLATE], setTiles: vi.fn() },
  };
  const tileManagers = {
    tiles: fakeTileManager([...IN_44_90, ...IN_45_90, ...IN_10_10, ...LOW], [CACHED_44_90, CACHED_10_10]),
    basemap_overview: fakeTileManager([tile(5, 5, 11)], [tile(4, 2, 5)]),
  };
  return {
    getStyle: () => ({ sources: { tiles: {}, basemap_overview: {} }, layers: [] }),
    getSource: (id) => sources[id],
    getLayer: () => undefined,
    addSource: vi.fn(),
    addLayer: vi.fn(),
    refreshTiles: vi.fn(),
    triggerRepaint: vi.fn(),
    style: { tileManagers },
    sources,
  };
}

const refreshed = (map, id) => map.refreshTiles.mock.calls
  .filter(([s]) => s === id)
  .flatMap(([, ids]) => ids.map((t) => `${t.z}/${t.x}/${t.y}`))
  .sort();

async function changeTo(map, next) {
  setTileVersions(answer(MANIFEST));
  api.getTileVersion.mockResolvedValue(answer(next, 'b1b1b1b1b1b1b1b1'));
  await refreshTiles(map);
}

describe('a change of tile versions', () => {
  // The whole point of the manifest: an install in one cell reloads that
  // cell, and the rest of the world stays in memory and in the HTTP cache.
  it('reloads only the tiles held in the cells that changed', async () => {
    const map = fakeMap();
    await changeTo(map, { ...MANIFEST, cells: { ...MANIFEST.cells, '44/90': 'ffffffffffffffff' } });

    expect(refreshed(map, 'tiles')).toEqual(IN_44_90.map(key).sort());
    expect(refreshed(map, 'basemap_overview')).toEqual([]);
    // The cached copy in that cell is dropped, or the next pan would draw it
    // from memory as it was; the cached copy elsewhere is kept.
    expect(map.style.tileManagers.tiles._outOfViewCache.held()).toEqual([key(CACHED_10_10)]);
    // And the template never moves: re-pointing it reloads every tile.
    expect(map.sources.tiles.setTiles).not.toHaveBeenCalled();
    expect(map.sources.basemap_overview.setTiles).not.toHaveBeenCalled();
    // The reloads ask for the new version.
    expect(currentTileVersions().cells['44/90']).toBe('ffffffffffffffff');
  });

  // `default` covers every cell not listed. A listed cell has a version of
  // its own, which did not move, so its tiles stay.
  it('reloads the unlisted cells when default changes, but not the listed ones', async () => {
    const map = fakeMap();
    await changeTo(map, { ...MANIFEST, default: 'eeeeeeeeeeeeeeee' });

    expect(refreshed(map, 'tiles')).toEqual(IN_10_10.map(key));
    expect(map.style.tileManagers.tiles._outOfViewCache.held()).toEqual([key(CACHED_44_90)]);
    expect(refreshed(map, 'basemap_overview')).toEqual([]);
  });

  // A cell that leaves the list goes back to default: its version moved
  // although default did not.
  it('reloads a cell that has left the list', () => {
    const next = { ...MANIFEST, cells: { '45/90': MANIFEST.cells['45/90'] } };
    expect([...diffTileVersions(MANIFEST, next).cells]).toEqual(['44/90']);
  });

  // z0-7 tiles span many cells and have one version between them, read by
  // the merged source and by the overview.
  it('reloads every z0-7 tile, in both sources that read them, when low changes', async () => {
    const map = fakeMap();
    await changeTo(map, { ...MANIFEST, low: 'dddddddddddddddd' });

    expect(refreshed(map, 'tiles')).toEqual(LOW.map(key));
    expect(refreshed(map, 'basemap_overview')).toEqual(['5/5/11']);
    expect(map.style.tileManagers.basemap_overview._outOfViewCache.held()).toEqual([]);
  });

  // The five-minute poll and a tab switch must cost nothing when nothing moved.
  it('reloads nothing when the manifest has not changed', async () => {
    const map = fakeMap();
    await changeTo(map, structuredClone(MANIFEST));
    expect(map.refreshTiles).not.toHaveBeenCalled();
    expect(map.sources.tiles.setTiles).not.toHaveBeenCalled();
  });

  // With no manifest before the change there is nothing to diff: the source
  // is re-pointed as it always was, so no tile can stay stale.
  it('re-points the whole source when there was no manifest to diff against', async () => {
    const map = fakeMap();
    api.getTileVersion.mockResolvedValue(answer(MANIFEST, 'b1b1b1b1b1b1b1b1'));
    await refreshTiles(map);
    expect(map.sources.tiles.setTiles).toHaveBeenCalledWith(['/api/tiles/merged/{z}/{x}/{y}.mvt?v=b1b1b1b1b1b1b1b1']);
    expect(currentTileVersions()).toEqual(MANIFEST);
  });

  // `cells` is a fresh object on every answer. Compared by identity, every
  // poll was a change, and paid for a health check and a refresh.
  it('is not seen in an answer whose manifest holds the same versions', () => {
    expect(tileVersionChanged(answer(MANIFEST), answer(structuredClone(MANIFEST)))).toBe(false);
    expect(tileVersionChanged(answer(MANIFEST), answer({ ...MANIFEST, low: 'x' }))).toBe(true);
    expect(tileVersionChanged(answer(null), answer(null))).toBe(false);
  });

  // The installed packs' regions are a fresh object on every answer too.
  // Compared by identity, every poll would read as a change. And a field that
  // goes (absent means none) must count, or the overlay would stay filtered
  // for a pack that is no longer there.
  it('sees the public-land regions change, and only when they do', () => {
    const packs = (...regions) => ({ ...answer(null), publiclands: { regions } });
    expect(tileVersionChanged(packs('xa'), packs('xa'))).toBe(false);
    expect(tileVersionChanged(packs('xa', 'xb'), packs('xb', 'xa'))).toBe(false);
    expect(tileVersionChanged(packs('xa'), packs('xa', 'xb'))).toBe(true);
    expect(tileVersionChanged(answer(null), packs('xa'))).toBe(true);
    // The field is optional, and absent means none.
    expect(tileVersionChanged(packs('xa'), answer(null))).toBe(true);
    expect(tileVersionChanged(packs(), answer(null))).toBe(false);
  });
});

describe('the prefetch with per-cell versions', () => {
  // A prefetched URL that differs from MapLibre's by a byte is paid for and
  // never used. MapLibre builds a tile's URL from the template and passes it
  // through transformRequest; the prefetch must do exactly the same.
  it('fetches the URL MapLibre would request, with each tile\'s own version', async () => {
    // z10 view over columns 100-101, rows 200-201: cells 25/50 and around.
    const cells = { schema: 1, cell_zoom: 8, low: 'l'.repeat(16), default: 'd'.repeat(16), cells: { '25/50': 'c'.repeat(16) } };
    setTileVersions(answer(cells));
    const rect = { minX: 100.2 / 1024, maxX: 101.8 / 1024, minY: 200.2 / 1024, maxY: 201.8 / 1024 };
    const lngLat = (mx, my) => [mx * 360 - 180, (Math.atan(Math.sinh(Math.PI * (1 - 2 * my))) * 180) / Math.PI];
    const [west, north] = lngLat(rect.minX, rect.minY);
    const [east, south] = lngLat(rect.maxX, rect.maxY);
    const handlers = {};
    const origin = 'http://localhost';
    const map = {
      getZoom: () => 10.3,
      getBounds: () => ({ getWest: () => west, getEast: () => east, getNorth: () => north, getSouth: () => south }),
      getSource: (id) => (id === 'tiles' ? { tiles: [TEMPLATE], minzoom: 0, maxzoom: 15, tileSize: 512 } : undefined),
      getPixelRatio: () => 1,
      style: { tileManagers: {} },
      _requestManager: { transformRequest: (url, type) => webTransformRequest(url, type, origin) },
      on: (ev, fn) => { (handlers[ev] ??= []).push(fn); },
      off: () => {},
    };
    const fetchImpl = vi.fn(async () => ({ headers: { get: () => null }, arrayBuffer: async () => new ArrayBuffer(10) }));
    attachTilePrefetch(map, { fetchImpl, doc: { hidden: false }, nav: {}, base: `${origin}/maps`, prefetched: new Set() });
    handlers.idle.forEach((f) => f());
    for (let i = 0; i < 5; i++) await new Promise((r) => setTimeout(r, 0));

    const urls = fetchImpl.mock.calls.map((c) => c[0]);
    // What MapLibre requests for a tile: the template's URL, transformed.
    const maplibre = (t) => networkUrl(webTransformRequest(tileUrl([TEMPLATE], t), 'Tile', origin).url, origin);
    expect(urls).toContain(maplibre({ z: 11, x: 201, y: 401 }));
    expect(maplibre({ z: 11, x: 201, y: 401 })).toBe(`${origin}/api/tiles/merged/11/201/401.mvt?v=${'c'.repeat(16)}`);
    // A ring tile in the next cell over takes default, not the template's.
    expect(urls).toContain(`${origin}/api/tiles/merged/10/99/199.mvt?v=${'d'.repeat(16)}`);
    expect(urls.some((u) => u.includes(MERGED))).toBe(false);
  });
});
