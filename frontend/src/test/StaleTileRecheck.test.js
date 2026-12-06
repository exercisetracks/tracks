// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// A merged tile the Go server refuses as stale (409) makes the web map check
// the tile versions at once and retry the tile, rather than leave it blank
// until the next version poll: 10 s while an area builds, 5 minutes idle
// (docs/merged-tiles-spec.md, "Go server deviations", 3).
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';

vi.mock('../api/client', () => ({
  api: { getTileVersion: vi.fn(), getRegions: vi.fn() },
  authHeaders: () => ({}),
}));

import { api } from '../api/client';
import { setTileVersions, currentTileVersions } from '../pages/maps/tileVersions';
import { staleMergedTile, retryErroredTiles } from '../pages/maps/hooks/regionDownloadUtils';
import { createStaleTileRecheck, RECHECK_MIN_MS } from '../pages/maps/hooks/staleTileRecheck';
import { useRegionDownload } from '../pages/maps/hooks/useRegionDownload';

const TEMPLATE = '/api/tiles/merged/{z}/{x}/{y}.mvt?v=merged0';
const MANIFEST = { schema: 1, cell_zoom: 8, low: 'l0', default: 'd0', cells: { '128/128': 'c1' } };
const answer = (cells) => ({ master_dem: 0, planet_dem_z7: 0, merged: 'merged0', cells });

const tile = (z, x, y, state = 'loaded') => ({ state, tileID: { canonical: { z, x, y } } });
const key = (t) => `${t.tileID.canonical.z}/${t.tileID.canonical.x}/${t.tileID.canonical.y}`;

// What MapLibre's TileManager fires through the map for a failed tile.
const tileError = (t, error, sourceId = 'tiles') => ({ type: 'error', sourceId, tile: t, error });
const pmt409 = () => new Error('HTTP 409');

beforeEach(() => {
  setTileVersions(null);
  api.getTileVersion.mockReset();
  api.getRegions.mockReset();
  api.getRegions.mockResolvedValue([]);
});

describe('which errors mean a stale merged tile', () => {
  const t = tile(12, 2048, 2048, 'errored');

  it('reads the 409 from the pmt protocol\'s message and from an AJAXError\'s status', () => {
    expect(staleMergedTile(tileError(t, pmt409()))).toEqual({ sourceId: 'tiles', z: 12, x: 2048, y: 2048 });
    const ajax = Object.assign(new Error('Conflict'), { status: 409, url: 'https://x/api/tiles/merged/12/2048/2048.mvt?v=c0' });
    expect(staleMergedTile(tileError(t, ajax))).not.toBeNull();
    // The z0-7 overview reads the same merged URLs.
    expect(staleMergedTile(tileError(t, pmt409(), 'basemap_overview'))).not.toBeNull();
  });

  // Anything else is not the version's doing, and must not set off checks.
  it('ignores other statuses, other sources and other URLs', () => {
    expect(staleMergedTile(tileError(t, new Error('HTTP 500')))).toBeNull();
    expect(staleMergedTile(tileError(t, Object.assign(new Error('x'), { status: 404 })))).toBeNull();
    expect(staleMergedTile(tileError(t, new Error('HTTP 4090')))).toBeNull();
    expect(staleMergedTile(tileError(t, pmt409(), 'dem'))).toBeNull();
    expect(staleMergedTile(tileError(t, Object.assign(new Error('x'), { status: 409, url: '/api/tiles/master_dem/1/0/0.png' })))).toBeNull();
    expect(staleMergedTile({ type: 'error', error: pmt409() })).toBeNull();
  });
});

describe('retrying refused tiles', () => {
  // A tile that loaded since it was refused (its cell's refresh reloaded it)
  // must not be fetched a second time.
  it('reloads only the given tiles that are still errored, once each', () => {
    const errored = tile(12, 2048, 2048, 'errored');
    const loadedSince = tile(12, 2049, 2048, 'loaded');
    const otherError = tile(12, 2050, 2048, 'errored');
    const byId = new Map([errored, loadedSince, otherError].map((t) => [key(t), t]));
    const map = {
      style: { tileManagers: { tiles: { getIds: () => [...byId.keys()], getTileByID: (id) => byId.get(id) } } },
      refreshTiles: vi.fn(),
    };
    const given = [errored, errored, loadedSince].map((t) => ({ sourceId: 'tiles', ...t.tileID.canonical }));
    retryErroredTiles(map, given);
    expect(map.refreshTiles).toHaveBeenCalledTimes(1);
    expect(map.refreshTiles).toHaveBeenCalledWith('tiles', [{ z: 12, x: 2048, y: 2048 }]);
  });
});

describe('the recheck throttle', () => {
  let clock;
  let timers;
  const fake = () => ({
    now: () => clock,
    setTimer: (fn, ms) => { const t = { fn, at: clock + ms }; timers.push(t); return t; },
    clearTimer: (t) => { timers = timers.filter((x) => x !== t); },
  });
  const advance = async (ms) => {
    clock += ms;
    for (const t of timers.filter((x) => x.at <= clock)) {
      timers = timers.filter((x) => x !== t);
      t.fn();
    }
    await Promise.resolve();
    await Promise.resolve();
  };
  const settle = () => new Promise((r) => setTimeout(r, 0));
  const t1 = { sourceId: 'tiles', z: 12, x: 1, y: 1 };
  const t2 = { sourceId: 'tiles', z: 12, x: 2, y: 1 };

  beforeEach(() => { clock = 1_000_000; timers = []; });

  // A screen of refused tiles arrives as a burst of errors: one check, and
  // all of them retried after it.
  it('checks at once on the first 409, and a burst is one check', async () => {
    const check = vi.fn().mockResolvedValue(true);
    const retry = vi.fn();
    const r = createStaleTileRecheck({ check, retry, ...fake() });
    r.poke(t1);
    r.poke(t2);
    r.poke(t1);
    await settle();
    expect(check).toHaveBeenCalledTimes(1);
    expect(retry).toHaveBeenCalledWith([t1, t2]);
  });

  // The retry is needed when nothing changed too: a tile asked for under the
  // old version just before the watcher moved on is refused after the move.
  it('retries the refused tiles after a check that found no change', async () => {
    const check = vi.fn().mockResolvedValue(false);
    const retry = vi.fn();
    const r = createStaleTileRecheck({ check, retry, ...fake() });
    r.poke(t1);
    await settle();
    expect(retry).toHaveBeenCalledWith([t1]);
  });

  it('waits out the gap for a 409 soon after a check, then checks once', async () => {
    const check = vi.fn().mockResolvedValue(true);
    const retry = vi.fn();
    const r = createStaleTileRecheck({ check, retry, ...fake() });
    r.poke(t1);
    await settle();
    await advance(1000);
    r.poke(t2);
    r.poke(t2);
    await settle();
    expect(check).toHaveBeenCalledTimes(1);
    await advance(RECHECK_MIN_MS - 1000 - 1);
    expect(check).toHaveBeenCalledTimes(1);
    await advance(1);
    await settle();
    expect(check).toHaveBeenCalledTimes(2);
    expect(retry).toHaveBeenLastCalledWith([t2]);
  });

  // A disagreement a check cannot settle must not become a request every few
  // seconds for as long as the page is open.
  it('backs off after checks that change nothing, and resets after one that does', async () => {
    const check = vi.fn().mockResolvedValue(false);
    const r = createStaleTileRecheck({ check, retry: () => {}, ...fake() });
    r.poke(t1);
    await settle();
    await advance(RECHECK_MIN_MS);
    r.poke(t1); // the gap is now twice the minimum
    await settle();
    expect(check).toHaveBeenCalledTimes(1);
    await advance(RECHECK_MIN_MS);
    await settle();
    expect(check).toHaveBeenCalledTimes(2);

    check.mockResolvedValue(true);
    await advance(4 * RECHECK_MIN_MS);
    r.poke(t1);
    await settle();
    expect(check).toHaveBeenCalledTimes(3);
    await advance(RECHECK_MIN_MS);
    r.poke(t1); // back to the minimum
    await settle();
    expect(check).toHaveBeenCalledTimes(4);
  });

  // MapLibre marks a tile errored before it reports it, so a tile refused
  // while a check runs is still errored when that check's retry comes.
  it('adds a tile refused during a check to that check\'s retry', async () => {
    let finish;
    const check = vi.fn(() => new Promise((res) => { finish = res; }));
    const retry = vi.fn();
    const r = createStaleTileRecheck({ check, retry, ...fake() });
    r.poke(t1);
    r.poke(t2);
    finish(true);
    await settle();
    expect(check).toHaveBeenCalledTimes(1);
    expect(retry).toHaveBeenCalledWith([t1, t2]);
    expect(timers).toEqual([]);
  });

  it('does nothing once disposed', async () => {
    const check = vi.fn().mockResolvedValue(true);
    const r = createStaleTileRecheck({ check, retry: () => {}, ...fake() });
    r.poke(t1);
    await settle();
    r.poke(t1);
    r.dispose();
    await advance(RECHECK_MIN_MS);
    r.poke(t1);
    await settle();
    expect(check).toHaveBeenCalledTimes(1);
    expect(timers).toEqual([]);
  });
});

// The map as useRegionDownload sees it: events, the merged source, and its
// tile manager. refreshTiles marks the tiles it reloads as loading, as
// MapLibre does.
function fakeMap(tiles) {
  const listeners = {};
  const byId = new Map(tiles.map((t) => [key(t), t]));
  const map = {
    on: (type, fn) => { (listeners[type] ||= new Set()).add(fn); },
    off: (type, fn) => { listeners[type]?.delete(fn); },
    once: (type, fn) => {
      const w = (e) => { map.off(type, w); fn(e); };
      map.on(type, w);
    },
    fire: (e) => { for (const fn of [...(listeners[e.type] ?? [])]) fn(e); },
    loaded: () => true,
    isStyleLoaded: () => false,
    isMoving: () => false,
    getStyle: () => ({ sources: { tiles: {} }, layers: [] }),
    getSource: (id) => (id === 'tiles' ? source : undefined),
    getLayer: () => undefined,
    addSource: vi.fn(),
    addLayer: vi.fn(),
    triggerRepaint: vi.fn(),
    refreshTiles: vi.fn((id, ids) => {
      for (const { z, x, y } of ids) {
        const t = byId.get(`${z}/${x}/${y}`);
        if (t) t.state = 'loading';
      }
    }),
    style: { tileManagers: { tiles: { getIds: () => [...byId.keys()], getTileByID: (id) => byId.get(id), _outOfViewCache: { filter: () => {} } } } },
  };
  const source = { tiles: [TEMPLATE], setTiles: vi.fn() };
  return map;
}

describe('the version watcher on a 409', () => {
  let fetchBefore;
  beforeEach(() => {
    fetchBefore = globalThis.fetch;
    // waitForTilesHealthy's probe, before a refresh.
    globalThis.fetch = vi.fn().mockResolvedValue({ ok: true });
  });
  afterEach(() => { globalThis.fetch = fetchBefore; });

  async function mounted(tiles) {
    api.getTileVersion.mockResolvedValue(answer(MANIFEST));
    const map = fakeMap(tiles);
    const hook = renderHook(() => useRegionDownload(map));
    await waitFor(() => expect(currentTileVersions()).toEqual(MANIFEST));
    await waitFor(() => expect(api.getTileVersion).toHaveBeenCalledTimes(3)); // load refresh, first check's refresh, first check
    api.getTileVersion.mockClear();
    return { map, hook };
  }

  // The cell moved on the server: the check finds it at once (not at the
  // 5-minute poll), and the refused tile is reloaded under the new version by
  // the cell refresh, without a second retry.
  it('checks the versions at once and reloads the refused tile under the new one', async () => {
    const refused = tile(12, 2048, 2048, 'errored');
    const { map, hook } = await mounted([refused, tile(12, 0, 0)]);
    api.getTileVersion.mockResolvedValue(answer({ ...MANIFEST, cells: { '128/128': 'c2' } }));

    map.fire(tileError(refused, pmt409()));

    await waitFor(() => expect(currentTileVersions().cells['128/128']).toBe('c2'));
    await waitFor(() => expect(map.refreshTiles).toHaveBeenCalled());
    expect(map.refreshTiles).toHaveBeenCalledTimes(1);
    expect(map.refreshTiles).toHaveBeenCalledWith('tiles', [{ z: 12, x: 2048, y: 2048 }]);
    hook.unmount();
  });

  // Nothing moved (the tile was asked for under the old version just before
  // the watcher moved on): the refused tile is still retried.
  it('retries a refused tile whose version did not change', async () => {
    const refused = tile(12, 2048, 2048, 'errored');
    const { map, hook } = await mounted([refused]);

    map.fire(tileError(refused, pmt409()));

    await waitFor(() => expect(map.refreshTiles).toHaveBeenCalledWith('tiles', [{ z: 12, x: 2048, y: 2048 }]));
    expect(api.getTileVersion).toHaveBeenCalledTimes(1);
    hook.unmount();
  });

  it('stops listening when the map goes', async () => {
    const refused = tile(12, 2048, 2048, 'errored');
    const { map, hook } = await mounted([refused]);
    hook.unmount();
    map.fire(tileError(refused, pmt409()));
    await new Promise((r) => setTimeout(r, 10));
    expect(api.getTileVersion).not.toHaveBeenCalled();
    expect(map.refreshTiles).not.toHaveBeenCalled();
  });
});
