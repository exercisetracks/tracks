// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
import { describe, it, expect, vi } from 'vitest';
import {
  attachTilePrefetch, tilesToPrefetch, tileUrl, networkUrl, heldTiles, ByteBudget, CONCURRENCY,
} from '../pages/maps/hooks/useTilePrefetch';

const MERGED = '/api/tiles/merged/{z}/{x}/{y}.mvt?v=1';
const DEM = '/api/tiles/master_dem/{z}/{x}/{y}.webp?v=2';

// A view at z10 covering columns 100-101 and rows 200-201, part of each.
const RECT = { minX: 100.2 / 1024, maxX: 101.8 / 1024, minY: 200.2 / 1024, maxY: 201.8 / 1024 };

function lngLat(mx, my) {
  return [mx * 360 - 180, (Math.atan(Math.sinh(Math.PI * (1 - 2 * my))) * 180) / Math.PI];
}

// A map with the merged source (and the relief, if asked), the web map's own
// transformRequest shape (vector tiles wrapped as pmt://), and events that
// tests fire by hand.
function fakeMap({ zoom = 10.3, rect = RECT, dem = false, held = [], transform } = {}) {
  const handlers = {};
  const sources = { tiles: { tiles: [MERGED], minzoom: 0, maxzoom: 15, tileSize: 512 } };
  if (dem) sources.dem = { tiles: [DEM], minzoom: 8, maxzoom: 12, tileSize: 512, roundZoom: true };
  const [west, north] = lngLat(rect.minX, rect.minY);
  const [east, south] = lngLat(rect.maxX, rect.maxY);
  const tiles = new Map(held.map(([z, x, y]) => [`${z}/${x}/${y}`, { tileID: { canonical: { z, x, y } } }]));
  const defaultTransform = (url) => ({
    url: url.includes('.mvt') ? `pmt://http://localhost${url}` : `http://localhost${url}`,
  });
  return {
    getZoom: () => zoom,
    getBounds: () => ({ getWest: () => west, getEast: () => east, getNorth: () => north, getSouth: () => south }),
    getSource: (id) => sources[id],
    getPixelRatio: () => 1,
    style: { tileManagers: { tiles: { getIds: () => [...tiles.keys()], getTileByID: (k) => tiles.get(k) } } },
    _requestManager: { transformRequest: (url, type) => (transform ?? defaultTransform)(url, type) },
    on: (ev, fn) => { (handlers[ev] ??= []).push(fn); },
    off: (ev, fn) => { handlers[ev] = (handlers[ev] ?? []).filter((f) => f !== fn); },
    fire: (ev) => (handlers[ev] ?? []).forEach((f) => f()),
  };
}

const ok = (bytes = 1000) => ({
  ok: true, status: 200, headers: { get: () => null }, arrayBuffer: async () => new ArrayBuffer(bytes),
});

async function flush() {
  for (let i = 0; i < 5; i++) await new Promise((r) => setTimeout(r, 0));
}

function setup(mapOpts = {}, opts = {}) {
  const map = fakeMap(mapOpts);
  const fetchImpl = opts.fetchImpl ?? vi.fn(async () => ok());
  const detach = attachTilePrefetch(map, {
    fetchImpl, doc: { hidden: false }, nav: {}, base: 'http://localhost/maps',
    prefetched: new Set(), ...opts, fetchImpl,
  });
  return { map, fetchImpl, detach };
}

describe('which tiles to prefetch', () => {
  // The three guesses at the next move: four tiles of the centre one zoom in,
  // the nine one zoom out that hold the view, and the twelve just around it.
  // Zoom in comes first because it is the move with the most new tiles.
  it('takes the view one zoom in, one zoom out and the ring around it', () => {
    const tiles = tilesToPrefetch(RECT, 10);
    const at = (z) => tiles.filter((t) => t.z === z);
    expect(at(11)).toHaveLength(4);
    expect(at(9)).toHaveLength(9);
    expect(at(10)).toHaveLength(12);
    expect(tiles[0].z).toBe(11);
    // The ring never includes the tiles on screen, which MapLibre already has.
    expect(at(10).some((t) => t.x >= 100 && t.x <= 101 && t.y >= 200 && t.y <= 201)).toBe(false);
  });

  // A level outside the source's range has no tiles (below minzoom) or is the
  // maxzoom tile overzoomed (above it), already on screen: fetching either is
  // a 404 or a duplicate.
  it('keeps to the source\'s minzoom and maxzoom', () => {
    expect(tilesToPrefetch(RECT, 10, { maxzoom: 10 }).some((t) => t.z === 11)).toBe(false);
    expect(tilesToPrefetch(RECT, 10, { minzoom: 10 }).some((t) => t.z === 9)).toBe(false);
    expect(tilesToPrefetch(RECT, 13, { minzoom: 8, maxzoom: 12 })).toEqual([]);
  });

  // Where zoom-ahead runs it fetches the zoom in itself, through MapLibre;
  // fetched here as well, every one of those tiles would cross the network
  // twice at once.
  it('leaves the zoom in to zoom-ahead where it runs', async () => {
    expect(tilesToPrefetch(RECT, 10, { zoomIn: false }).some((t) => t.z === 11)).toBe(false);
    const { map, fetchImpl } = setup({ zoom: 10.3 }, { skipZoomIn: (z) => z >= 8 && z < 12 });
    map.fire('idle');
    await flush();
    const urls = fetchImpl.mock.calls.map((c) => c[0]);
    expect(urls.length).toBeGreaterThan(0);
    expect(urls.some((u) => u.includes('/merged/11/'))).toBe(false);
  });

  it('caps the list nearest the centre first', () => {
    const tiles = tilesToPrefetch(RECT, 10, {}, 3);
    expect(tiles).toHaveLength(3);
    expect(tiles.every((t) => t.z === 11)).toBe(true);
  });

  // The relief stops at z12; above it MapLibre stretches the z12 tile, so a
  // map at z13 must ask for no relief at all, only the merged tiles.
  it('fetches no relief tiles above the relief\'s maxzoom', async () => {
    const { map, fetchImpl } = setup({ zoom: 13.4, dem: true });
    map.fire('idle');
    await flush();
    const urls = fetchImpl.mock.calls.map((c) => c[0]);
    expect(urls.length).toBeGreaterThan(0);
    expect(urls.some((u) => u.includes('master_dem'))).toBe(false);
  });

  it('fetches relief tiles within the relief\'s range', async () => {
    const { map, fetchImpl } = setup({ zoom: 10.3, dem: true });
    map.fire('idle');
    await flush();
    const urls = fetchImpl.mock.calls.map((c) => c[0]);
    expect(urls).toContain('http://localhost/api/tiles/master_dem/11/201/401.webp?v=2');
    // Shared out under the one cap, not starved by the merged tiles.
    expect(urls.length).toBeLessThanOrEqual(64);
  });

  it('builds the URL MapLibre builds from the template', () => {
    expect(tileUrl([MERGED], { z: 10, x: 100, y: 200 })).toBe('/api/tiles/merged/10/100/200.mvt?v=1');
    expect(tileUrl(['/t/{z}/{x}/{y}{ratio}.png'], { z: 1, x: 0, y: 0 }, { scheme: 'tms', pixelRatio: 2 }))
      .toBe('/t/1/0/1@2x.png');
  });
});

describe('the prefetch on the wire', () => {
  // The cache is keyed by the exact URL. Merged tiles are versioned one by
  // one in transformRequest (TileVersions.test.js), so a URL built without it
  // would be fetched, paid for, and never asked for by MapLibre.
  it('applies the map\'s transformRequest, unwrapping the pmt protocol', async () => {
    const transform = vi.fn(async (url) => ({ url: `pmt://http://localhost${url}&cell=abc` }));
    const { map, fetchImpl } = setup({ transform });
    map.fire('idle');
    await flush();
    expect(transform).toHaveBeenCalledWith(expect.stringContaining('/api/tiles/merged/'), 'Tile');
    const urls = fetchImpl.mock.calls.map((c) => c[0]);
    expect(urls).toContain('http://localhost/api/tiles/merged/11/201/401.mvt?v=1&cell=abc');
    expect(urls.every((u) => u.startsWith('http://localhost/api/tiles/merged/') && u.endsWith('&cell=abc'))).toBe(true);
    expect(fetchImpl.mock.calls[0][1].priority).toBe('low');
  });

  it('leaves a protocol that does not wrap an http URL alone', () => {
    expect(networkUrl('pmt://http://h/a.mvt', 'http://h/')).toBe('http://h/a.mvt');
    expect(networkUrl('/a.webp', 'http://h/maps')).toBe('http://h/a.webp');
    expect(networkUrl('opfs://pack/a.mvt', 'http://h/')).toBe(null);
  });

  // Someone on a metered link pays for every prefetched byte; past the
  // minute's budget the prefetch must stop, not just slow down.
  it('stops fetching when the minute\'s byte budget is spent', async () => {
    const budget = new ByteBudget(2500);
    const { map, fetchImpl } = setup({}, { budget, concurrency: 1 });
    map.fire('idle');
    await flush();
    expect(fetchImpl).toHaveBeenCalledTimes(3);
  });

  it('frees the budget as the window rolls on', () => {
    let now = 0;
    const budget = new ByteBudget(100, 60_000, () => now);
    budget.spend(150);
    expect(budget.exhausted()).toBe(true);
    now = 60_001;
    expect(budget.exhausted()).toBe(false);
  });

  // A hidden tab has nobody about to move the map, and Save-Data is the
  // person asking for fewer bytes: both mean no prefetch at all.
  it('does nothing while the tab is hidden', async () => {
    const { map, fetchImpl } = setup({}, { doc: { hidden: true } });
    map.fire('idle');
    await flush();
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it('does nothing when Save-Data is on', async () => {
    const { map, fetchImpl } = setup({}, { nav: { connection: { saveData: true } } });
    map.fire('idle');
    await flush();
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  // Once the camera moves, the guess was for a view nobody stayed on, and its
  // fetches would queue ahead of the tiles the new view needs.
  it('aborts everything outstanding when the map moves again', async () => {
    const signals = [];
    const fetchImpl = vi.fn((_url, { signal }) => {
      signals.push(signal);
      return new Promise((_res, rej) => signal.addEventListener('abort', () => rej(new Error('aborted'))));
    });
    const { map } = setup({}, { fetchImpl });
    map.fire('idle');
    await flush();
    expect(signals).toHaveLength(CONCURRENCY);
    map.fire('movestart');
    await flush();
    expect(signals.every((s) => s.aborted)).toBe(true);
    // And nothing more starts once they are aborted.
    expect(fetchImpl).toHaveBeenCalledTimes(CONCURRENCY);
  });

  it('waits for a move to end before prefetching again', async () => {
    const { map, fetchImpl } = setup();
    map.fire('idle');
    await flush();
    const n = fetchImpl.mock.calls.length;
    map.fire('idle'); // a repaint, not a settle
    await flush();
    expect(fetchImpl).toHaveBeenCalledTimes(n);
  });
});

describe('never fetching a tile twice', () => {
  // A tile MapLibre holds is drawn from memory; fetching it again is bytes for
  // nothing.
  it('skips tiles MapLibre already holds', async () => {
    const { map, fetchImpl } = setup({ held: [[11, 201, 401], [10, 99, 199]] });
    map.fire('idle');
    await flush();
    const urls = fetchImpl.mock.calls.map((c) => c[0]);
    expect(urls.some((u) => u.includes('/11/201/401.mvt'))).toBe(false);
    expect(urls.some((u) => u.includes('/10/99/199.mvt'))).toBe(false);
    expect(urls.some((u) => u.includes('/11/202/402.mvt'))).toBe(true);
  });

  it('reads both the tiles in view and the out-of-view cache', () => {
    const tile = (z, x, y) => ({ tileID: { canonical: { z, x, y } } });
    const tm = {
      getIds: () => ['a'], getTileByID: () => tile(10, 1, 2),
      _outOfViewCache: { data: { b: [{ value: tile(9, 3, 4) }] } },
    };
    expect([...heldTiles(tm)].sort()).toEqual(['10/1/2', '9/3/4']);
  });

  it('fetches each URL once per session, within a settle and across settles', async () => {
    const prefetched = new Set();
    const { map, fetchImpl } = setup({}, { prefetched });
    map.fire('idle');
    await flush();
    const first = fetchImpl.mock.calls.map((c) => c[0]);
    expect(new Set(first).size).toBe(first.length);
    map.fire('movestart');
    map.fire('moveend');
    map.fire('idle');
    await flush();
    expect(fetchImpl).toHaveBeenCalledTimes(first.length);
  });
});
