// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { renderHook, act } from '@testing-library/react';
import { useLayerToggles, initialToggles, LAYER_GROUPS } from '../pages/maps/hooks/useLayerToggles';
import { firstStyle } from '../pages/maps/hooks/useMapInit';

// The map used to open on the defaults every time, so a person who always
// wanted activity tracks on switched them on at every visit.
describe('remembered layer choices', () => {
  beforeEach(() => localStorage.clear());

  it('opens a fresh browser on the defaults', () => {
    const t = initialToggles();
    for (const g of LAYER_GROUPS) expect(t[g.id]).toBe(g.default);
  });

  it('opens the way the layers were last left', () => {
    const map = { setLayoutProperty: vi.fn(), setLayerZoomRange: vi.fn() };
    const group = LAYER_GROUPS.find((g) => !g.default);
    const { result } = renderHook(() => useLayerToggles(map));
    act(() => result.current.setVisibility(group.id, true));
    const again = renderHook(() => useLayerToggles(map));
    expect(again.result.current.toggles[group.id]).toBe(true);
  });

  it('ignores a saved group that no longer exists, and a broken entry', () => {
    localStorage.setItem('tracks.map.layers', JSON.stringify({ retired_group: true }));
    expect(initialToggles().retired_group).toBeUndefined();
    localStorage.setItem('tracks.map.layers', '{not json');
    const t = initialToggles();
    for (const g of LAYER_GROUPS) expect(t[g.id]).toBe(g.default);
  });
});

describe('the saved layer choices on a fresh map', () => {
  beforeEach(() => localStorage.clear());

  // A map whose layers are the first style's, answering the getters MapLibre
  // does, and recording each call that would reload a layer's source.
  function mapFrom(style) {
    const layers = new Map(style.layers.map((l) => [l.id, l]));
    return {
      getLayer: (id) => layers.get(id),
      getLayoutProperty: (id, name) => layers.get(id)?.layout?.[name],
      setLayoutProperty: vi.fn(),
      setLayerZoomRange: vi.fn(),
    };
  }

  // Applied after the first screen, the saved choices were setLayoutProperty
  // calls, and MapLibre answers each by reloading the layer's source: on the
  // merged `tiles` source that re-parsed the first screen's tiles a second
  // time (docs/map-performance-audit.md, F2). Built into the style, they cost
  // nothing.
  it('builds the first style with the saved visibility already in it', () => {
    const on = LAYER_GROUPS.find((g) => !g.default && g.layers.length);
    const off = LAYER_GROUPS.find((g) => g.default && g.layers.length);
    localStorage.setItem('tracks.map.layers', JSON.stringify({ [on.id]: true, [off.id]: false }));
    const style = firstStyle('http://localhost');
    const byId = new Map(style.layers.map((l) => [l.id, l]));
    for (const id of on.layers.filter((i) => byId.has(i))) expect(byId.get(id).layout.visibility).toBe('visible');
    for (const id of off.layers.filter((i) => byId.has(i))) expect(byId.get(id).layout.visibility).toBe('none');
  });

  // The same, for a choice that is not visibility: the badges' zoom floor
  // follows Long Trails, and a setLayerZoomRange reloads the source too.
  it('builds the long-trail badges with the zoom floor their toggle sets', () => {
    localStorage.setItem('tracks.map.layers', JSON.stringify({ long_trails: true }));
    const badge = firstStyle('http://localhost').layers.find((l) => l.id === 'osm_trails_route_icons');
    expect(badge).toMatchObject({ minzoom: 4, maxzoom: 24 });
  });

  it('writes nothing on start when the style already says it', () => {
    const groups = LAYER_GROUPS.filter((g) => g.layers.length);
    localStorage.setItem('tracks.map.layers', JSON.stringify(
      Object.fromEntries(groups.map((g, i) => [g.id, i % 2 === 0]))));
    const map = mapFrom(firstStyle('http://localhost'));
    const { result } = renderHook(() => useLayerToggles(map));
    result.current.applyInitial(map);
    expect(map.setLayoutProperty).not.toHaveBeenCalled();
    expect(map.setLayerZoomRange).not.toHaveBeenCalled();
  });

  // A layer added after the style (the relief, once its archive exists) is not
  // in the first style, so the start still has to hide it if it was left off.
  it('still hides a layer the first style did not have', () => {
    localStorage.setItem('tracks.map.layers', JSON.stringify({ hillshade: false }));
    const style = firstStyle('http://localhost');
    const relief = { id: 'hillshade', type: 'hillshade', source: 'dem', layout: {} };
    const map = mapFrom({ ...style, layers: [...style.layers.filter((l) => l.id !== 'hillshade'), relief] });
    const { result } = renderHook(() => useLayerToggles(map));
    result.current.applyInitial(map);
    expect(map.setLayoutProperty).toHaveBeenCalledWith('hillshade', 'visibility', 'none');
  });
});
