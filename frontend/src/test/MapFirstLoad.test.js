// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// What the web map asks for when it first opens, and how much it keeps: the
// client half of docs/map-performance-audit.md (F3, F4, F7, F8).
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { getWorkerCount } from 'maplibre-gl';

vi.mock('../api/client', () => ({ api: { getTileVersion: vi.fn() } }));

import { api } from '../api/client';
import { workerCountFor } from '../lib/maplibre';
import { webStyle, firstStyle, firstTileVersion, tileCacheZoomLevels } from '../pages/maps/hooks/useMapInit';
import { refreshTiles } from '../pages/maps/hooks/regionDownloadUtils';
import { buildDemSources } from '../pages/maps/style/sources';
import { buildStyle } from '../pages/maps/style';
import { overlayPublicLandFilters } from '../pages/maps/style/layers/publiclands';
import { setTileVersions } from '../pages/maps/tileVersions';

// What /api/tiles/version answers on an install with an area downloaded.
const VERSION = {
  master_dem: 1764000000,
  master_contours: 1764000001,
  master_overlay: 1764000002,
  master_routes: 1764000003,
  planet_dem_z7: 1700000000,
  master_pois: 1764000004,
  merged: '1700000005-1764000002-1764000003-1764000001-1764000004-1700000006',
};

// A map as refreshTiles and ensureDemSource see one: the style it was made
// from, its sources' current URLs, and a record of every change made to it.
function mapFrom(style) {
  const sources = {};
  for (const [id, def] of Object.entries(style.sources)) {
    sources[id] = { tiles: def.tiles ? [...def.tiles] : undefined, setTiles: vi.fn() };
  }
  const layers = [...style.layers];
  return {
    getStyle: () => ({ ...style, layers }),
    getSource: (id) => sources[id],
    getLayer: (id) => layers.find((l) => l.id === id),
    // MapLibre hands back a copy of a layer's filter, and reloads the layer's
    // whole source for each one set.
    getFilter: (id) => structuredClone(layers.find((l) => l.id === id)?.filter),
    setFilter: vi.fn((id, filter) => {
      const at = layers.findIndex((l) => l.id === id);
      if (at >= 0) layers[at] = { ...layers[at], filter };
    }),
    addSource: vi.fn((id, def) => { sources[id] = { tiles: def.tiles, setTiles: vi.fn() }; }),
    addLayer: vi.fn((layer, beforeId) => {
      const at = layers.findIndex((l) => l.id === beforeId);
      layers.splice(at < 0 ? layers.length : at, 0, layer);
    }),
    triggerRepaint: vi.fn(),
    sources,
  };
}

const repointed = (map) => Object.entries(map.sources).filter(([, s]) => s.setTiles.mock.calls.length).map(([id]) => id);

describe('tile workers', () => {
  // One worker parsed every merged tile in turn; four took the audit's
  // scenario from 11.2 s to 7.6 s. Half the cores where that is fewer, so a
  // small laptop keeps one for the page.
  it('starts four workers, or half the cores where that is fewer', () => {
    expect(workerCountFor(16)).toBe(4);
    expect(workerCountFor(8)).toBe(4);
    expect(workerCountFor(6)).toBe(3);
    expect(workerCountFor(4)).toBe(2);
    expect(workerCountFor(2)).toBe(1);
    expect(workerCountFor(1)).toBe(1);
  });

  // A browser that hides its core count must still get a pool, not zero
  // workers or NaN, which would leave the map drawing no tiles at all.
  it('starts two workers when the browser does not say how many cores it has', () => {
    expect(workerCountFor(undefined)).toBe(2);
    expect(workerCountFor(0)).toBe(2);
  });

  // The count only counts if it is set before the pool is made, which is why
  // it is set where maplibre is imported rather than where a map is built.
  it('is set on MapLibre as soon as the app imports it', () => {
    expect(getWorkerCount()).toBe(workerCountFor(navigator.hardwareConcurrency));
  });
});

describe('the tile cache depth', () => {
  // MapLibre's five levels held 75 merged tiles, and eight screens of panning
  // had evicted where the pan began. The maintainer chose 20 where memory
  // allows and 10 elsewhere.
  it('keeps twenty zoom levels on a machine that reports 8 GB', () => {
    expect(tileCacheZoomLevels(8)).toBe(20);
  });

  it('keeps ten zoom levels on a machine that reports 4 GB', () => {
    expect(tileCacheZoomLevels(4)).toBe(10);
  });

  // Firefox and Safari have no navigator.deviceMemory at all.
  it('keeps ten zoom levels when the browser does not report its memory', () => {
    expect(tileCacheZoomLevels(undefined)).toBe(10);
  });
});

// The same install once the server writes per-cell versions
// (docs/merged-tiles-versions.md).
const WITH_CELLS = {
  ...VERSION,
  cells: { schema: 1, cell_zoom: 8, low: '3f9c0a1b2d4e5f60', default: 'a1b2c3d4e5f60718', cells: { '44/90': '0c1d2e3f40516273' } },
};

describe('the first style', () => {
  beforeEach(() => {
    setTileVersions(null);
    api.getTileVersion.mockReset();
    api.getTileVersion.mockResolvedValue(VERSION);
  });

  // Built unversioned, the first screen was downloaded twice on every page
  // load: once no-cache at the bare URL, then again when refreshTiles moved
  // the source to ?v= on load. Built by the same version, the watcher's first
  // look must find nothing to move -- not the merged tiles, not the overview
  // that reads them, not the DEM.
  it('is built at the URLs refreshTiles would set, so nothing is fetched twice', async () => {
    const style = webStyle('https://maps.example.org', null, VERSION);
    expect(style.sources.tiles.tiles[0]).toBe(`/api/tiles/merged/{z}/{x}/{y}.mvt?v=${VERSION.merged}`);
    expect(style.sources.basemap_overview.tiles[0]).toBe(style.sources.tiles.tiles[0]);

    const map = mapFrom(style);
    await refreshTiles(map);
    expect(repointed(map)).toEqual([]);
    expect(map.addSource).not.toHaveBeenCalled();
    expect(map.addLayer).not.toHaveBeenCalled();
  });

  // With a manifest the template is only the fallback, and each tile's own
  // version is applied per request, so the invariant is stronger: nothing is
  // re-pointed and no tile is reloaded, now or when `merged` later moves.
  // useMapInit hands tileVersions the answer the style was built from, which
  // is what refreshTiles' first diff is against.
  it('with a manifest, is reloaded by nothing refreshTiles does', async () => {
    api.getTileVersion.mockResolvedValue(WITH_CELLS);
    const style = webStyle('https://maps.example.org', null, WITH_CELLS);
    setTileVersions(WITH_CELLS);
    const map = { ...mapFrom(style), refreshTiles: vi.fn() };
    await refreshTiles(map);
    expect(repointed(map)).toEqual([]);
    expect(map.refreshTiles).not.toHaveBeenCalled();

    api.getTileVersion.mockResolvedValue({ ...WITH_CELLS, merged: 'moved' });
    await refreshTiles(map);
    expect(repointed(map)).toEqual([]);
  });

  // The relief has to land where ensureDemSource would have put it, or the
  // hillshade would draw over the roads or under the area fills.
  it('carries the DEM and its hillshade where ensureDemSource puts them', async () => {
    const withDem = webStyle('https://maps.example.org', null, VERSION);
    const added = mapFrom(webStyle('https://maps.example.org', null, { ...VERSION, master_dem: 0 }));
    // Same version otherwise: only the DEM is left for ensureDemSource to add.
    await refreshTiles(added);
    expect(added.addSource).toHaveBeenCalled();
    expect(withDem.layers.map((l) => l.id)).toEqual(added.getStyle().layers.map((l) => l.id));
    expect(withDem.sources.dem.tiles).toEqual(added.sources.dem.tiles);
  });

  // An install with no area has no DEM archive: naming it would 404 all session.
  it('leaves the DEM out while no area has been downloaded', () => {
    const style = webStyle('https://maps.example.org', null, { ...VERSION, master_dem: 0 });
    expect(style.sources.dem).toBeUndefined();
    expect(style.layers.some((l) => l.source === 'dem')).toBe(false);
  });

  // Without a version the map must still open, exactly as it used to.
  it('is the unversioned style when the version is not known', () => {
    const style = webStyle('https://maps.example.org');
    expect(style.sources.tiles.tiles[0]).toBe('/api/tiles/merged/{z}/{x}/{y}.mvt');
    expect(style.sources.dem).toBeUndefined();
  });
});

// Where a region's public-land pack is installed, the overlay's copy of that
// land is filtered out (style/layers/publiclands.js). The filter is on the
// merged source, where each setFilter reloads every tile, so the first style
// carries the regions the version names, and refreshTiles writes the filters
// only when the installed regions change: once, when a pack comes or goes.
describe('the first style with a public-land pack', () => {
  const WITH_PACK = { ...VERSION, publiclands: { regions: ['xa'] } };
  const overlayIds = Object.keys(overlayPublicLandFilters([]));
  const filterOf = (map, id) => map.getFilter(id);

  beforeEach(() => {
    localStorage.clear();
    setTileVersions(null);
    api.getTileVersion.mockReset();
  });

  it('carries the installed regions, so nothing is refiltered after load', async () => {
    api.getTileVersion.mockResolvedValue(WITH_PACK);
    const map = mapFrom(firstStyle('https://maps.example.org', null, WITH_PACK, []));
    for (const [id, filter] of Object.entries(overlayPublicLandFilters(['xa']))) expect(filterOf(map, id)).toEqual(filter);
    await refreshTiles(map);
    expect(map.setFilter).not.toHaveBeenCalled();
  });

  it('refilters each overlay layer once when a pack is installed, and never a pack layer', async () => {
    const map = mapFrom(webStyle('https://maps.example.org', null, VERSION));
    api.getTileVersion.mockResolvedValue(WITH_PACK);
    await refreshTiles(map);
    expect(map.setFilter.mock.calls.map(([id]) => id).sort()).toEqual([...overlayIds].sort());
    for (const [id, filter] of Object.entries(overlayPublicLandFilters(['xa']))) expect(filterOf(map, id)).toEqual(filter);

    // The next checks name the same regions: nothing more to write.
    map.setFilter.mockClear();
    api.getTileVersion.mockResolvedValue(structuredClone(WITH_PACK));
    await refreshTiles(map);
    expect(map.setFilter).not.toHaveBeenCalled();
  });

  // The field is optional: a server without packs, or from before them,
  // leaves it out, and that means no pack, not "unknown".
  it('reads a version without the field as no pack, and puts the overlay back when it goes', async () => {
    const plain = webStyle('https://maps.example.org', null, VERSION);
    for (const [id, filter] of Object.entries(overlayPublicLandFilters([]))) {
      expect(plain.layers.find((l) => l.id === id).filter).toEqual(filter);
    }
    const map = mapFrom(webStyle('https://maps.example.org', null, WITH_PACK));
    api.getTileVersion.mockResolvedValue(VERSION);
    await refreshTiles(map);
    expect(map.setFilter).toHaveBeenCalledTimes(overlayIds.length);
    for (const [id, filter] of Object.entries(overlayPublicLandFilters([]))) expect(filterOf(map, id)).toEqual(filter);
  });
});

describe('fetching the version for the first style', () => {
  it('answers the version map the server gave', async () => {
    await expect(firstTileVersion(async () => VERSION)).resolves.toEqual(VERSION);
  });

  // A failed version request must not stop the map opening; it opens
  // unversioned and refreshTiles catches up after load, as before.
  it('answers null when the request fails', async () => {
    await expect(firstTileVersion(async () => { throw new Error('HTTP 502'); })).resolves.toBeNull();
  });

  // A hung endpoint must not hold the map back for longer than the wait.
  it('answers null when the server does not answer in time', async () => {
    await expect(firstTileVersion(() => new Promise(() => {}), 10)).resolves.toBeNull();
  });
});

describe('the regional DEM source', () => {
  // master_dem holds z8-12. Declared to z16, every z13+ terrain tile was an
  // uncached 404 -- 332 of 708 requests in the audit's scenario -- for a tile
  // MapLibre then stretched from z12 anyway.
  it('stops at z12, where the archive does, in the browser and the served style', () => {
    expect(buildDemSources('1').dem.maxzoom).toBe(12);
    expect(buildStyle('1', { includeDem: true }).sources.dem.maxzoom).toBe(12);
  });
});
