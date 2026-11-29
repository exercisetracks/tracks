// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { renderHook } from '@testing-library/react';
import { buildStyle, MERGED_SOURCE } from '../pages/maps/style';
import { PUBLICLAND_LABEL_SOURCE } from '../pages/maps/style/sources';
import { usePublicLandLabelRank } from '../pages/maps/hooks/usePublicLandLabelRank';

// A map built from the web style, holding two named areas far enough apart to
// both win a cell at z9, and recording every call that would rebuild a layer.
function fakeMap(style) {
  const layers = new Map(style.layers.map((l) => [l.id, l]));
  const point = (name, lng, lat, extra = {}) => ({
    geometry: { type: 'Point', coordinates: [lng, lat] },
    properties: { name, label: 1, min_zoom: 8, cat: 'forest', ...extra },
  });
  const areas = [point('Gila National Forest', -108.2, 33.2), point('Aldo Leopold Wilderness', -107.6, 33.6, { cat: 'wilderness' })];
  const sources = {};
  for (const id of Object.keys(style.sources)) {
    sources[id] = style.sources[id].type === 'geojson' ? { setData: vi.fn() } : {};
  }
  const rebuilds = [];
  const record = (method) => vi.fn((id) => rebuilds.push({ method, id, source: layers.get(id)?.source }));
  return {
    sources,
    rebuilds,
    areas,
    getZoom: () => 9.4,
    getLayer: (id) => layers.get(id),
    getSource: (id) => sources[id],
    querySourceFeatures: (_src, { sourceLayer }) => (sourceLayer === 'ov_landuse' ? areas : []),
    setFilter: record('setFilter'),
    setLayoutProperty: record('setLayoutProperty'),
    setLayerZoomRange: record('setLayerZoomRange'),
    on: vi.fn(),
    off: vi.fn(),
  };
}

describe('public-land label ranking', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  // MapLibre 6 answers setFilter, setLayoutProperty and setLayerZoomRange by
  // reloading the layer's whole source. The web map keeps every archive in the
  // one `tiles` source, so a re-rank done that way re-parsed every tile on
  // screen and emptied the tile cache after almost every zoom: a city zoomed
  // back into loaded again (docs/map-performance-audit.md, F1).
  it('never rebuilds a layer of the merged source while ranking', () => {
    const map = fakeMap(buildStyle('', { merged: true }));
    renderHook(() => usePublicLandLabelRank(map, true));
    vi.advanceTimersByTime(300);

    expect(map.rebuilds.filter((r) => r.source === MERGED_SOURCE)).toEqual([]);
    // The ranking still reached the map, as data on the labels' own source.
    const written = map.sources[PUBLICLAND_LABEL_SOURCE].setData.mock.calls.at(-1)[0];
    expect(written.features.map((f) => f.properties.name).sort())
      .toEqual(['Aldo Leopold Wilderness', 'Gila National Forest']);
  });

  // The layer reads the text, ink and sort key from the point, as it did from
  // the tile, and shows each name from the zoom it was granted at: drop those
  // and the names print in the wrong colour or at every zoom.
  it('writes each granted name with its tile properties and the zoom it won', () => {
    const map = fakeMap(buildStyle('', { merged: true }));
    renderHook(() => usePublicLandLabelRank(map, true));
    vi.advanceTimersByTime(300);

    const [feature] = map.sources[PUBLICLAND_LABEL_SOURCE].setData.mock.calls.at(-1)[0].features
      .filter((f) => f.properties.name === 'Aldo Leopold Wilderness');
    expect(feature.geometry.coordinates).toEqual([-107.6, 33.6]);
    expect(feature.properties).toMatchObject({ cat: 'wilderness', min_zoom: 8, gz: 9 });
  });

  // Every pan ends in a re-rank; rewriting an unchanged source would re-tile
  // it each time for nothing.
  it('leaves the source alone when a re-rank grants nothing new', () => {
    const map = fakeMap(buildStyle('', { merged: true }));
    renderHook(() => usePublicLandLabelRank(map, true));
    vi.advanceTimersByTime(300);
    const moveend = map.on.mock.calls.find(([ev]) => ev === 'moveend')[1];
    moveend();
    vi.advanceTimersByTime(300);

    expect(map.sources[PUBLICLAND_LABEL_SOURCE].setData).toHaveBeenCalledTimes(1);
  });
});

describe('what a re-rank costs the label source', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  const withUpdate = (map) => {
    map.sources[PUBLICLAND_LABEL_SOURCE].updateData = vi.fn();
    map.once = vi.fn();
    return map;
  };
  const moveend = (map) => map.on.mock.calls.find(([ev]) => ev === 'moveend')[1]();

  // setData replaces the data, so every label tile in view was laid out again
  // for each new name; with ten or so grants in a session of zooming, that
  // was about 3 s of the harness's scenario. updateData reloads only the
  // tiles the added points fall in.
  it('adds a later grant to the source rather than rewriting it', () => {
    const map = withUpdate(fakeMap(buildStyle('', { merged: true })));
    renderHook(() => usePublicLandLabelRank(map, true));
    vi.advanceTimersByTime(300);
    map.areas.push({
      geometry: { type: 'Point', coordinates: [-104.0, 36.0] },
      properties: { name: 'Carson National Forest', label: 1, min_zoom: 8, cat: 'forest' },
    });
    moveend(map);
    vi.advanceTimersByTime(300);

    const source = map.sources[PUBLICLAND_LABEL_SOURCE];
    expect(source.setData).toHaveBeenCalledTimes(1);
    expect(source.updateData).toHaveBeenCalledTimes(1);
    const { add } = source.updateData.mock.calls[0][0];
    expect(add.map((f) => f.properties.name)).toEqual(['Carson National Forest']);
    // updateData finds features by id, so every point carries its own.
    const ids = [...source.setData.mock.calls[0][0].features, ...add].map((f) => f.id);
    expect(new Set(ids).size).toBe(3);
  });

  // A rank made while the zoom's tiles were still arriving granted from part
  // of the view, then wrote again when the rest came, and each write also
  // restarted the label tiles still loading.
  it('waits for the map to finish loading before it ranks', () => {
    const map = withUpdate(fakeMap(buildStyle('', { merged: true })));
    let loading = true;
    map.loaded = () => !loading;
    renderHook(() => usePublicLandLabelRank(map, true));
    vi.advanceTimersByTime(300);
    moveend(map);
    vi.advanceTimersByTime(300);
    const source = map.sources[PUBLICLAND_LABEL_SOURCE];
    expect(source.setData).not.toHaveBeenCalled();
    // One wait, however many re-ranks asked while the tiles loaded.
    expect(map.once.mock.calls.filter(([ev]) => ev === 'idle')).toHaveLength(1);

    loading = false;
    map.once.mock.calls.find(([ev]) => ev === 'idle')[1]();
    expect(source.setData).toHaveBeenCalledTimes(1);
  });
});

describe('the public-land label layer', () => {
  // The web map draws the ranked names from their own GeoJSON source, with the
  // zoom gate written once in the style rather than set at run time.
  it('reads a source of its own on the web map, filtered by grant zoom', () => {
    const style = buildStyle('', { merged: true });
    const layer = style.layers.find((l) => l.id === 'publiclands_labels');
    expect(layer.source).toBe(PUBLICLAND_LABEL_SOURCE);
    expect(layer['source-layer']).toBeUndefined();
    expect(layer.filter).toEqual(['>=', ['zoom'], ['get', 'gz']]);
    expect(style.sources[PUBLICLAND_LABEL_SOURCE].type).toBe('geojson');
  });

  // The phone ranks against the overlay's own points (PublicLandLabelRank.kt)
  // and has no hook to fill a GeoJSON source, so the served style is unchanged.
  it('keeps reading the overlay in the served style', () => {
    const style = buildStyle('', { includeDem: true });
    const layer = style.layers.find((l) => l.id === 'publiclands_labels');
    expect(layer.source).toBe('overlay');
    expect(layer['source-layer']).toBe('landuse');
    expect(style.sources[PUBLICLAND_LABEL_SOURCE]).toBeUndefined();
  });
});
