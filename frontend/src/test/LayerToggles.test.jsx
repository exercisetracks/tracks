// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { renderHook, act } from '@testing-library/react';
import { useLayerToggles, initialToggles, layerVisibility, LAYER_GROUPS } from '../pages/maps/hooks/useLayerToggles';
import { render, screen } from '@testing-library/react';
import { buildStyle } from '../pages/maps/style';
import LayerPanel from '../pages/maps/components/LayerPanel';
import { firstStyle } from '../pages/maps/hooks/useMapInit';
import { PUBLIC_LAND_FILLS } from '../pages/maps/hooks/usePointInfo';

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
    const on = LAYER_GROUPS.find((g) => g.section && !g.default && g.layers.length);
    const off = LAYER_GROUPS.find((g) => g.section && g.default && g.layers.length);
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
    expect(badge).toMatchObject({ minzoom: 5, maxzoom: 24 });
  });

  // With Long Trails off, the emblems still marked whole ranges from z9.
  it('holds the long-trail badges back to z13 with Long Trails off', () => {
    localStorage.setItem('tracks.map.layers', JSON.stringify({ long_trails: false }));
    const badge = firstStyle('http://localhost').layers.find((l) => l.id === 'osm_trails_route_icons');
    expect(badge).toMatchObject({ minzoom: 13, maxzoom: 24 });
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

  // A layer added after the style is not in the first style, so the start
  // still has to hide it if it was left off.
  it('still hides a layer the first style did not have', () => {
    localStorage.setItem('tracks.map.layers', JSON.stringify({ poi_db_icons: false }));
    const style = firstStyle('http://localhost');
    const later = { id: 'poi_db_icons', type: 'symbol', source: 'tiles', layout: {} };
    const map = mapFrom({ ...style, layers: [...style.layers.filter((l) => l.id !== 'poi_db_icons'), later] });
    const { result } = renderHook(() => useLayerToggles(map));
    result.current.applyInitial(map);
    expect(map.setLayoutProperty).toHaveBeenCalledWith('poi_db_icons', 'visibility', 'none');
  });
});

// Public lands are drawn in four layers from the public-land pack
// (style/layers/publiclands.js), and the pieces that name their layers must
// name all of them.
describe('the public-land layers by name', () => {
  const publicLands = () => firstStyle('http://localhost').layers.filter((l) => l.id.startsWith('publiclands'));

  // A layer the toggle missed stays drawn with the toggle off, as the
  // boundary tags once did.
  it('switches every public-land layer of the style with its one toggle', () => {
    const group = LAYER_GROUPS.find((g) => g.id === 'publiclands');
    expect([...group.layers].sort()).toEqual(publicLands().map((l) => l.id).sort());
  });

  // A click reads its land type from these washes by id. Named after a
  // layer that is gone, it reads nothing, and the panel falls back to the
  // basemap's guess everywhere.
  it('reads a click\'s land from every public-land wash', () => {
    const washes = publicLands().filter((l) => l.type === 'fill').map((l) => l.id);
    expect([...PUBLIC_LAND_FILLS].sort()).toEqual(washes.sort());
  });
});

// Park and water-body names were under no switch, so they stayed on a map
// with every label turned off; Place Labels now covers every place name.
describe('place labels', () => {
  beforeEach(() => localStorage.clear());

  it('every label and icon layer in the style answers to some switch', () => {
    const switched = new Set(LAYER_GROUPS.flatMap((g) => g.layers));
    const loose = buildStyle().layers
      .filter((l) => l.type === 'symbol' && !switched.has(l.id))
      .map((l) => l.id);
    expect(loose).toEqual([]);
  });

  // Public lands are drawn always now; their names still go with the rest.
  it('a public-land name follows Place Labels', () => {
    const base = initialToggles();
    const names = ['publiclands_pack_labels', 'publiclands_pack_boundary_labels'];
    for (const id of names) {
      expect(layerVisibility({ ...base, labels: true }).get(id)).toBe('visible');
      expect(layerVisibility({ ...base, labels: false }).get(id)).toBe('none');
    }
    expect(layerVisibility({ ...base, labels: false }).get('publiclands_pack_fill')).toBe('visible');
  });

  it('the first style hides the park names when Place Labels was left off', () => {
    localStorage.setItem('tracks.map.layers', JSON.stringify({ labels: false }));
    const style = firstStyle();
    const layer = (id) => style.layers.find((l) => l.id === id);
    expect(layer('labels_parks').layout.visibility).toBe('none');
    expect(layer('publiclands_pack_labels').layout.visibility).toBe('none');
    expect(layer('publiclands_pack_fill').layout.visibility).toBe('visible');
  });
});

// The map is what it is: water, roads, trails, terrain, public lands and the
// rest are drawn always, and the menu offers only the overlays and your data.
describe('the layers the menu offers', () => {
  beforeEach(() => localStorage.clear());

  const ALWAYS = ['hillshade', 'water', 'roads', 'trails', 'landcover', 'boundaries',
    'publiclands', 'buildings', 'vegetation', 'contours'];

  it('offers no switch for what the map is made of', () => {
    for (const id of ALWAYS) expect(LAYER_GROUPS.find((g) => g.id === id).section).toBeUndefined();
  });

  // Turned off while it still had a switch, a layer would stay off for good,
  // with nothing left in the menu to bring it back.
  it('draws a layer that lost its switch even if it was saved off', () => {
    localStorage.setItem('tracks.map.layers', JSON.stringify(Object.fromEntries(ALWAYS.map((id) => [id, false]))));
    const t = initialToggles();
    for (const id of ALWAYS) expect(t[id]).toBe(true);
    const contours = firstStyle('http://localhost').layers.find((l) => l.id === 'contours_index');
    expect(contours.layout.visibility).toBe('visible');
  });

  it('lists the switches under Map elements and Your data, and nothing else', () => {
    const toggles = initialToggles();
    render(<LayerPanel groups={LAYER_GROUPS} toggles={toggles} onToggle={() => {}} is3D={false} wildfireEnabled />);
    expect(screen.getByText('Map elements')).toBeTruthy();
    expect(screen.getByText('Your data')).toBeTruthy();
    for (const label of ['Tracks', 'Waypoints', 'Activity Tracks', 'Icons', 'Place Labels']) {
      expect(screen.getByRole('button', { name: label })).toBeTruthy();
    }
    for (const label of ['Contours', 'Public Lands', 'Hillshade', 'Water']) {
      expect(screen.queryByRole('button', { name: label })).toBeNull();
    }
  });

  // Tracks and places were one switch; hidden then, the places stay hidden.
  it('keeps waypoints hidden for someone who had hidden tracks and places', () => {
    localStorage.setItem('tracks.map.layers', JSON.stringify({ custom_tracks: false }));
    expect(initialToggles()).toMatchObject({ custom_tracks: false, saved_places: false });
    localStorage.setItem('tracks.map.layers', JSON.stringify({ custom_tracks: false, saved_places: true }));
    expect(initialToggles().saved_places).toBe(true);
  });

  it('hides tracks and waypoints apart', () => {
    const vis = layerVisibility({ ...initialToggles(), custom_tracks: false, saved_places: true });
    expect(vis.get('custom_tracks_line')).toBe('none');
    expect(vis.get('saved_places_icon')).toBe('visible');
  });

  // Every icon goes with one switch: road shields and long-trail logos were
  // left on when the place icons were turned off.
  it('hides every icon with Icons, road shields and long-trail logos too', () => {
    const vis = layerVisibility({ ...initialToggles(), poi_db_icons: false });
    for (const id of ['poi_db_icons', 'poi_water_icons', 'poi_trailhead_icons', 'park_icons',
      'road_shields', 'osm_trails_route_icons']) {
      expect(vis.get(id)).toBe('none');
    }
    expect(vis.get('roads_primary_fill')).toBe('visible');
  });

  // A park's icon drew with its name, under Place Labels, so it stayed with
  // every other icon switched off; now each goes with its own switch.
  it('takes a park icon with Icons and its name with Place Labels', () => {
    const noIcons = layerVisibility({ ...initialToggles(), poi_db_icons: false });
    expect(noIcons.get('park_icons')).toBe('none');
    expect(noIcons.get('labels_parks')).toBe('visible');
    const noLabels = layerVisibility({ ...initialToggles(), labels: false });
    expect(noLabels.get('park_icons')).toBe('visible');
    expect(noLabels.get('labels_parks')).toBe('none');
  });
});
