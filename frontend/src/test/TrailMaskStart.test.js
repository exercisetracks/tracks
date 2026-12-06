// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// The basemap trails masked by the installed areas, on a fresh map: written
// into the first style rather than with setFilter after load, because every
// trails_* layer reads the merged `tiles` source and MapLibre 6 answers a
// setFilter there by reloading all of it (docs/map-performance-audit.md, F1).
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';

vi.mock('../api/client', () => ({ api: { getRegions: vi.fn(), getTileVersion: vi.fn() }, authHeaders: () => ({}) }));
// The tile-version watcher's refresh is another test's subject (MapFirstLoad);
// here it would only need a fuller fake map.
vi.mock('../pages/maps/hooks/regionDownloadUtils', async (importOriginal) => ({
  ...(await importOriginal()),
  refreshTiles: vi.fn(async () => {}),
  waitForTilesHealthy: vi.fn(async () => {}),
}));

import { api } from '../api/client';
import { firstStyle, firstRegions } from '../pages/maps/hooks/useMapInit';
import { useRegionDownload, fetchRegions } from '../pages/maps/hooks/useRegionDownload';
import { MERGED_SOURCE } from '../pages/maps/style';

const AREAS = [
  { id: 1, name: 'North', status: 'installed', bbox: [-117, 47, -116, 48] },
  { id: 2, name: 'South', status: 'installed', bbox: [-116.5, 46.5, -115.5, 47.5] },
  { id: 3, name: 'Pending', status: 'downloading', bbox: [-110, 40, -109, 41] },
];

// A loaded map whose layers are the style's, answering getFilter as MapLibre
// does (a copy of the layer's filter) and recording every setFilter.
function mapFrom(style) {
  const layers = new Map(style.layers.map((l) => [l.id, { ...l }]));
  const sources = {};
  return {
    isStyleLoaded: () => true,
    loaded: () => true,
    isMoving: () => false,
    on: vi.fn(), off: vi.fn(), once: vi.fn(), fire: vi.fn(),
    getLayer: (id) => layers.get(id),
    getFilter: (id) => structuredClone(layers.get(id)?.filter),
    setFilter: vi.fn((id, filter) => { layers.get(id).filter = filter; }),
    getSource: (id) => sources[id],
    addSource: vi.fn((id) => { sources[id] = { setData: vi.fn() }; }),
    addLayer: vi.fn(),
    setLayoutProperty: vi.fn(),
    setFeatureState: vi.fn(),
    layers,
  };
}

const filteredMergedLayers = (map) =>
  map.setFilter.mock.calls.map(([id]) => id).filter((id) => map.layers.get(id)?.source === MERGED_SOURCE);

describe('the trail mask on a fresh map', () => {
  beforeEach(() => {
    api.getRegions.mockReset();
    api.getTileVersion.mockReset();
    api.getRegions.mockResolvedValue(AREAS);
    api.getTileVersion.mockResolvedValue({});
  });

  // Set after load, the mask was 8 setFilters on the merged source right
  // after the first screen: one reload, and the first screen's 12 tiles parsed
  // 24 times. Built into the first style from the same list, the hook's
  // first look must find every filter already right.
  it('sends no setFilter to a tiles layer on a normal start', async () => {
    const style = firstStyle('http://localhost', null, null, await firstRegions());
    const map = mapFrom(style);
    const trails = [...map.layers.values()].filter((l) => l.id.startsWith('trails_'));
    expect(trails.length).toBeGreaterThan(0);
    expect(trails.every((l) => l.source === MERGED_SOURCE)).toBe(true);
    expect(JSON.stringify(trails[0].filter)).toContain('within');

    const { unmount } = renderHook(() => useRegionDownload(map));
    await waitFor(() => expect(map.addSource).toHaveBeenCalledWith('regions', expect.anything()));
    expect(filteredMergedLayers(map)).toEqual([]);
    unmount();
  });

  // A real change of areas still has to reach the trails, reload and all: an
  // area installed after the map was made, here.
  it('masks the trails when the areas differ from those the map was made with', async () => {
    const map = mapFrom(firstStyle('http://localhost', null, null, []));
    const { unmount } = renderHook(() => useRegionDownload(map));
    // Waited for, not read once the outlines are drawn: React 19 runs the
    // drawing effect before the list arrives, and masks on the next run.
    await waitFor(() => expect(filteredMergedLayers(map).length).toBeGreaterThan(0));
    const masked = filteredMergedLayers(map);
    expect(masked.every((id) => id.startsWith('trails_'))).toBe(true);
    unmount();
  });

  // Without the list in time, the map must still open, unmasked as it always
  // was; the hook masks the trails once its own list arrives.
  it('builds the first style unmasked when the list does not come in time', async () => {
    const regions = await firstRegions(() => new Promise(() => {}), 10);
    expect(regions).toBeNull();
    const style = firstStyle('http://localhost', null, null, regions);
    expect(JSON.stringify(style.layers.find((l) => l.id.startsWith('trails_')).filter)).not.toContain('within');
  });

  // The first style and the hook ask for the list at the same moment; sharing
  // the request is what keeps the mask from costing the page one of its own.
  it('asks the server for the list once when the map and the hook both want it', async () => {
    const [a, b] = await Promise.all([fetchRegions(), fetchRegions()]);
    expect(a).toBe(b);
    expect(api.getRegions).toHaveBeenCalledTimes(1);
  });
});
