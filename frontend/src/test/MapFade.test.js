// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
import { describe, it, expect } from 'vitest';
import { createPropertyExpression, featureFilter, latest } from '@maplibre/maplibre-gl-style-spec';
import { fadeIn, withFades, FADE_ZOOMS, APPEARS } from '../pages/maps/style/fade';
import { gateByMinZoom } from '../pages/maps/style/zoomGate';
import { buildStyle } from '../pages/maps/style';

// An opacity evaluated as MapLibre's style-spec would, at [zoom], for a feature
// with [properties]. Fails the test when MapLibre would refuse the expression.
function opacityAt(type, prop, expr, zoom, properties = {}) {
  const spec = latest[`paint_${type}`][prop];
  const parsed = createPropertyExpression(expr, prop, spec);
  expect(parsed.result, `${prop}: ${JSON.stringify(parsed.value)}`).toBe('success');
  return parsed.value.evaluate({ zoom }, { type: 'Point', properties });
}
const lineAt = (expr, zoom, properties) => opacityAt('line', 'line-opacity', expr, zoom, properties);

describe('fadeIn', () => {
  it('multiplies a linear curve by the fade, and keeps its stops', () => {
    const own = ['interpolate', ['linear'], ['zoom'], 5, 0.2, 10, 0.8];
    const faded = fadeIn(own, { from: 6 });
    expect(lineAt(faded, 5.5)).toBe(0);
    expect(lineAt(faded, 6)).toBe(0);
    // Full strength a fade after it starts: the layer's own value there.
    expect(lineAt(faded, 6 + FADE_ZOOMS)).toBeCloseTo(lineAt(own, 6 + FADE_ZOOMS), 4);
    expect(lineAt(faded, 8)).toBeCloseTo(lineAt(own, 8), 4);
    expect(lineAt(faded, 10)).toBeCloseTo(0.8, 4);
  });

  // Interpolating between two points of an exponential curve, under the same
  // base, retraces it: the fade must not straighten the curve out.
  it('keeps an exponential curve exponential past the fade', () => {
    const own = ['interpolate', ['exponential', 2], ['zoom'], 4, 0, 8, 1];
    const faded = fadeIn(own, { from: 4 });
    expect(faded[1]).toEqual(['exponential', 2]);
    expect(lineAt(faded, 4)).toBe(0);
    for (const z of [5, 6, 7, 7.5]) expect(lineAt(faded, z)).toBeCloseTo(lineAt(own, z), 3);
  });

  it('keeps a step a step, with the value in force at each stop', () => {
    const own = ['step', ['zoom'], 0.3, 8, 0.9];
    const faded = fadeIn(own, { from: 6 });
    expect(lineAt(faded, 6)).toBe(0);
    expect(lineAt(faded, 6 + FADE_ZOOMS)).toBeCloseTo(0.3, 4);
    expect(lineAt(faded, 7.99)).toBeCloseTo(0.3, 2);
    expect(lineAt(faded, 8)).toBeCloseTo(0.9, 4);
    expect(lineAt(faded, 12)).toBeCloseTo(0.9, 4);
  });

  // A `match` on the category is evaluated by MapLibre per feature and per tile
  // zoom, so its fade runs over the whole zoom and has to start on an integer.
  it('scales an output that reads the feature, over a whole zoom', () => {
    const byCat = (forest, other) => ['match', ['get', 'cat'], 'forest', forest, other];
    const own = ['interpolate', ['linear'], ['zoom'], 4, byCat(0.2, 0.1), 8, byCat(0.6, 0.3)];
    const faded = fadeIn(own, { from: 6 });
    expect(lineAt(faded, 6, { cat: 'forest' })).toBe(0);
    expect(lineAt(faded, 7, { cat: 'forest' })).toBeCloseTo(0.5, 4);
    expect(lineAt(faded, 7, { cat: 'park' })).toBeCloseTo(0.25, 4);
    expect(lineAt(faded, 8, { cat: 'park' })).toBeCloseTo(0.3, 4);
    expect(() => fadeIn(own, { from: 6.5 })).toThrow(/integer/);
  });

  it('holds each feature back to its gate, and fades it in over the zoom after', () => {
    const faded = fadeIn(0.8, { from: 4, gate: ['ceil', ['get', 'min_zoom']] });
    // Bound once, not spelled out at every stop.
    expect(faded[0]).toBe('let');
    expect(lineAt(faded, 6, { min_zoom: 7 })).toBe(0);
    expect(lineAt(faded, 7, { min_zoom: 7 })).toBe(0);
    expect(lineAt(faded, 7.5, { min_zoom: 7 })).toBeCloseTo(0.4, 4);
    expect(lineAt(faded, 8, { min_zoom: 7 })).toBeCloseTo(0.8, 4);
    // A feature older than the layer fades in with the layer.
    expect(lineAt(faded, 4, { min_zoom: 2 })).toBe(0);
    expect(lineAt(faded, 5, { min_zoom: 2 })).toBeCloseTo(0.8, 4);
    // The last zoom a gate can fall on.
    expect(lineAt(faded, 15, { min_zoom: 15 })).toBe(0);
    expect(lineAt(faded, 16, { min_zoom: 15 })).toBeCloseTo(0.8, 4);
  });

  it('leaves an opacity alone when nothing starts', () => {
    const own = ['interpolate', ['linear'], ['zoom'], 5, 0, 6, 1];
    expect(fadeIn(own, {})).toBe(own);
  });
});

describe('withFades', () => {
  const sources = { s: { minzoom: 0 }, packed: { minzoom: 4 } };
  const one = (layer) => withFades([layer], sources)[0];

  // The zoom buttons land on whole zooms: a layer at 0 exactly there reads as
  // missing, so it is whole at its minzoom and fades in over the stretch before.
  it('is whole at its minzoom, and fades in before it', () => {
    const out = one({ id: 'a', type: 'line', source: 's', minzoom: 7, paint: { 'line-opacity': 0.9 } });
    expect(out.minzoom).toBeCloseTo(7 - FADE_ZOOMS, 4);
    expect(lineAt(out.paint['line-opacity'], 7 - FADE_ZOOMS)).toBe(0);
    expect(lineAt(out.paint['line-opacity'], 7)).toBeCloseTo(0.9, 4);
  });

  it('fades a layer that reads the feature in over the whole zoom before its minzoom', () => {
    const byCat = ['match', ['get', 'cat'], 'forest', 0.6, 0.3];
    const out = one({ id: 'a', type: 'line', source: 's', minzoom: 7, paint: { 'line-opacity': byCat } });
    expect(out.minzoom).toBe(6);
    expect(lineAt(out.paint['line-opacity'], 6, { cat: 'forest' })).toBe(0);
    expect(lineAt(out.paint['line-opacity'], 7, { cat: 'forest' })).toBeCloseTo(0.6, 4);
  });

  // Placed with collision, a symbol still too faint to see would take the
  // room of one that is plain to see.
  it('fades a collision-placed layer in after its minzoom', () => {
    const out = one({
      id: 'a', type: 'symbol', source: 's', minzoom: 7, metadata: { 'tracks:collide': true },
      layout: { 'icon-image': 'x' }, paint: { 'icon-opacity': 1 },
    });
    expect(out.minzoom).toBe(7);
    const at = (z) => opacityAt('symbol', 'icon-opacity', out.paint['icon-opacity'], z);
    expect(at(7)).toBe(0);
    expect(at(8)).toBeCloseTo(1, 4);
  });

  it('fades a layer in where its tiles begin, when they begin above its minzoom', () => {
    const out = one({ id: 'a', type: 'fill', source: 'packed', paint: { 'fill-opacity': 0.5 } });
    const at = (z) => opacityAt('fill', 'fill-opacity', out.paint['fill-opacity'], z);
    expect(at(4)).toBe(0);
    expect(at(5)).toBeCloseTo(0.5, 4);
  });

  it('leaves a layer that draws from the first tile as it was', () => {
    const layer = { id: 'a', type: 'line', source: 's', paint: { 'line-opacity': 0.9 } };
    expect(one(layer)).toBe(layer);
  });

  // A public land's name: `zoom >= label_z` in the filter, which MapLibre
  // evaluates at the tile's integer zoom.
  it('starts a feature at the zoom gate in its filter, and leaves the filter as it was', () => {
    const filter = ['all', ['has', 'name'], ['>=', ['zoom'], ['coalesce', ['get', 'label_z'], 11]]];
    const out = one({
      id: 'names', type: 'symbol', source: 's', minzoom: 4, filter,
      layout: { 'text-field': ['get', 'name'] }, paint: { 'text-opacity': 0.9 },
    });
    expect(out.filter).toEqual(filter);
    const feature = { name: 'A', label_z: 8 };
    const passes = (z) => featureFilter(out.filter, "layers[0].filter").filter({ zoom: z }, { type: 1, properties: feature });
    expect([passes(7), passes(8)]).toEqual([false, true]);
    const at = (z) => opacityAt('symbol', 'text-opacity', out.paint['text-opacity'], z, feature);
    expect(at(8)).toBe(0);
    expect(at(9)).toBeCloseTo(0.9, 4);
  });

  // The planet basemap holds a town a zoom before its min_zoom, so it can be
  // admitted there and be whole where + lands.
  it('admits a feature early, at 0, when its gate says so, and is whole at its grade', () => {
    const out = one({
      id: 'towns', type: 'symbol', source: 's',
      layout: { 'text-field': gateByMinZoom('min_zoom', 0, ['get', 'name'], { from: 5, early: 1 }) },
      paint: { 'text-opacity': 1 },
    });
    const town = { name: 'A', min_zoom: 7 };
    const shown = (z) => String(createPropertyExpression(out.layout['text-field'], 'text-field',
      latest.layout_symbol['text-field']).value.evaluate({ zoom: z }, { type: 'Point', properties: town }));
    expect([shown(5), shown(6)]).toEqual(['', 'A']);
    const at = (z) => opacityAt('symbol', 'text-opacity', out.paint['text-opacity'], z, town);
    expect(at(6)).toBe(0);
    expect(at(7)).toBeCloseTo(1, 4);
  });

  it('starts a feature at the grade its label is gated on, lead included', () => {
    const out = one({
      id: 'towns', type: 'symbol', source: 's',
      layout: { 'text-field': gateByMinZoom('min_zoom', 10, ['get', 'name'], { from: 3, lead: 1 }) },
      paint: { 'text-opacity': 1 },
    });
    // Shown from a zoom ahead of its grade.
    const at = (z) => opacityAt('symbol', 'text-opacity', out.paint['text-opacity'], z, { name: 'A', min_zoom: 7 });
    expect(at(6)).toBe(0);
    expect(at(7)).toBeCloseTo(1, 4);
  });

  it('starts a basemap feature where its tiles first carry it, a zoom under its min_zoom', () => {
    const out = withFades([{
      id: 'lakes', type: 'symbol', source: 'basemap', 'source-layer': 'water',
      layout: { 'text-field': ['get', 'name'] }, paint: { 'text-opacity': 1 },
    }], {})[0];
    const at = (z) => opacityAt('symbol', 'text-opacity', out.paint['text-opacity'], z, { min_zoom: 6 });
    expect(at(5)).toBe(0);
    expect(at(6)).toBeCloseTo(1, 4);
  });

  // The public-land archive is written a zoom ahead of each grade
  // (backend tippecanoe_writer.FADE_LEAD).
  it('fades a public land in over the zoom before its grade, where its tiles carry it', () => {
    const out = withFades([{
      id: 'pl', type: 'fill', source: 'publiclands', 'source-layer': 'landuse', paint: { 'fill-opacity': 0.5 },
    }], { publiclands: { minzoom: 4 } })[0];
    const at = (z) => opacityAt('fill', 'fill-opacity', out.paint['fill-opacity'], z, { min_zoom: 9 });
    expect(at(8)).toBe(0);
    expect(at(9)).toBeCloseTo(0.5, 4);
  });

  it('starts a fade that reads the feature on the integer below a fractional minzoom', () => {
    const out = one({
      id: 'service', type: 'line', source: 'overlay', 'source-layer': 'trails', minzoom: 12.5,
      paint: { 'line-opacity': ['interpolate', ['linear'], ['zoom'], 12.5, 0, 13, 0.9] },
    });
    expect(out.minzoom).toBe(12);
    expect(lineAt(out.paint['line-opacity'], 12, { min_zoom: 9 })).toBe(0);
    expect(lineAt(out.paint['line-opacity'], 13, { min_zoom: 9 })).toBeCloseTo(0.9, 4);
  });

  it('reads a declared start and gate, then drops them from the style', () => {
    const out = one({
      id: 'badges', type: 'symbol', source: 's', minzoom: 9,
      metadata: { [APPEARS]: { from: 4, gate: null }, keep: true },
      layout: { 'icon-image': 'shield' }, paint: { 'icon-opacity': 1 },
    });
    expect(out.metadata).toEqual({ keep: true });
    expect(out.minzoom).toBe(9);
    const at = (z) => opacityAt('symbol', 'icon-opacity', out.paint['icon-opacity'], z);
    expect(at(4)).toBe(0);
    expect(at(5)).toBeCloseTo(1, 4);
  });

  // A hover glow must answer the pointer at once, and a hit layer is never seen.
  it('leaves feature-state and invisible opacities alone', () => {
    const hover = ['case', ['boolean', ['feature-state', 'hover'], false], 1, 0];
    const layers = [
      { id: 'hover', type: 'line', source: 's', minzoom: 8, paint: { 'line-opacity': hover } },
      { id: 'hit', type: 'line', source: 's', minzoom: 8, paint: { 'line-opacity': 0 } },
    ];
    const out = withFades(layers, sources);
    expect(out[0].paint['line-opacity']).toBe(hover);
    expect(out[1].paint['line-opacity']).toBe(0);
  });

  it('fades only the parts of a symbol it draws', () => {
    const out = one({
      id: 'icons', type: 'symbol', source: 's', minzoom: 6,
      layout: { 'icon-image': 'x' }, paint: { 'icon-opacity': 1, 'text-opacity': 1 },
    });
    expect(out.paint['text-opacity']).toBe(1);
    expect(out.paint['icon-opacity']).not.toBe(1);
  });
});

// ── The whole style ───────────────────────────────────────────────────────────

// Left out of the sweep on purpose (fade.js, withFades).
const ALLOWED_POPS = new Set([
  // Its minzoom is moved at runtime (useLayerToggles.setBadgeZoom); the fade
  // starts at the lower of the two, so at the higher one it arrives whole.
  'osm_trails_route_icons',
]);

const PARTS = { 'text-opacity': 'text-field', 'icon-opacity': 'icon-image' };
const OPACITY = {
  fill: ['fill-opacity'], line: ['line-opacity'], symbol: ['text-opacity', 'icon-opacity'],
  circle: ['circle-opacity'], 'fill-extrusion': ['fill-extrusion-opacity'], raster: ['raster-opacity'],
};

function shows(layer, prop, zoom, properties, type = 1) {
  if (layer.filter && !featureFilter(layer.filter, `layers[${layer.id}].filter`).filter({ zoom }, { type, properties })) return false;
  if (layer.type !== 'symbol') return true;
  const part = PARTS[prop];
  const spec = latest.layout_symbol[part];
  const parsed = createPropertyExpression(layer.layout[part], part, spec);
  const v = parsed.value.evaluate({ zoom }, { type: 'Point', properties });
  return v != null && String(v) !== '';
}

function opacityProps(layer) {
  return (OPACITY[layer.type] || []).filter((p) => {
    const v = layer.paint?.[p];
    if (v === 0 || JSON.stringify(v ?? null).includes('feature-state')) return false;
    return layer.type !== 'symbol' || layer.layout?.[PARTS[p]] !== undefined;
  });
}

// A feature each zoom-gated layer draws, apart from its grade. A layer gated
// anew needs one here, or the test below names it.
const GATED_FEATURES = {
  labels_place_locality: { kind: 'locality' },
  poi_db_icons: { kind: 'peak' },
  labels_parks: { kind: 'park' },
  publiclands_pack_labels: { label: 1 },
  poi_water_icons: { kind: 'well' },
  road_shields: { network: 'US:I', shield_text: '5' },
};

describe('the style fades everything in', () => {
  const style = buildStyle('', { includeDem: true });
  const zoomGated = (layer) => {
    const json = JSON.stringify([layer.filter, layer.layout?.['text-field'], layer.layout?.['icon-image']]);
    return json.includes('["zoom"]') && /label_z|min_zoom|icon_zoom|tier/.test(json);
  };

  it('fades in every layer that starts above its tiles', () => {
    const pops = [];
    for (const layer of style.layers) {
      if (ALLOWED_POPS.has(layer.id)) continue;
      const start = layer.minzoom ?? 0;
      if (start <= (style.sources[layer.source]?.minzoom ?? 0)) continue;
      for (const prop of opacityProps(layer)) {
        // A feature that is not gated itself: the layer is what starts here.
        const v = opacityAt(layer.type, prop, layer.paint?.[prop] ?? 1, start, { min_zoom: 0, label_z: 0, tier: 0 });
        if (v !== 0) pops.push(`${layer.id} ${prop} = ${v} at z${start}`);
      }
    }
    expect(pops).toEqual([]);
  });

  // Each feature at a grade a few zooms into its layer: it must not show at
  // all, or show at 0, where it first shows, and be on its way a zoom later.
  it('fades in every feature at the zoom its filter or label first shows it at', () => {
    const pops = [];
    let checked = 0;
    for (const layer of style.layers) {
      if (ALLOWED_POPS.has(layer.id) || !zoomGated(layer)) continue;
      const start = Math.max(layer.minzoom ?? 0, style.sources[layer.source]?.minzoom ?? 0);
      const grade = Math.min(Math.ceil(start) + 3, 13);
      const properties = { ...GATED_FEATURES[layer.id], name: 'A', min_zoom: grade, label_z: grade, icon_zoom: grade };
      for (const prop of opacityProps(layer)) {
        const first = [...Array(17).keys()].find((z) => z >= start && shows(layer, prop, z, properties));
        if (first === undefined) {
          pops.push(`${layer.id} ${prop}: no feature in GATED_FEATURES draws`);
          continue;
        }
        checked++;
        const at = (z) => opacityAt(layer.type, prop, layer.paint?.[prop] ?? 1, z, properties);
        if (at(first) !== 0) pops.push(`${layer.id} ${prop} = ${at(first)} at z${first}`);
        else if (!(at(first + 1) > 0)) pops.push(`${layer.id} ${prop} never fades in after z${first}`);
      }
    }
    expect(pops).toEqual([]);
    expect(checked).toBeGreaterThanOrEqual(Object.keys(GATED_FEATURES).length);
  });

  // Wells and drinking water speckled whole valleys from z10, ahead of every
  // other icon. Springs keep that head start; the other two wait for their
  // rank, as the icons around them do, and come in by z15 regardless.
  it('shows springs from z10 and wells and drinking water at their rank', () => {
    const layer = style.layers.find((l) => l.id === 'poi_water_icons');
    const icon = (properties, z) => shows(layer, 'icon-opacity', z, properties)
      && opacityAt(layer.type, 'icon-opacity', layer.paint['icon-opacity'], z, properties);
    expect(icon({ kind: 'spring', icon_zoom: 14 }, 11)).toBe(1);
    for (const kind of ['well', 'drinking_water']) {
      expect(icon({ kind, icon_zoom: 13 }, 12), kind).toBeFalsy();
      expect(icon({ kind, icon_zoom: 13 }, 14), kind).toBe(1);
      // Never given a cell by the ranking grid: still drawn, close in.
      expect(icon({ kind, icon_zoom: 116 }, 14), kind).toBeFalsy();
      expect(icon({ kind, icon_zoom: 116 }, 16), kind).toBe(1);
    }
  });

  // What a press of + finds: a name or an area due at the zoom it lands on is
  // there, whole, having faded in over the zoom before.
  it('shows each feature whole at its grade where its tiles carry it a zoom early', () => {
    // [layer, property, feature, grade, geometry type, its full opacity there]
    const cases = [
      ['publiclands_pack_labels', 'text-opacity', { label: 1, name: 'A', label_z: 8 }, 8, 1, 0.2],
      // The wash is light by design (publiclands.js), about 0.14 at z8.
      ['publiclands_pack_fill', 'fill-opacity', { cat: 'forest', min_zoom: 8 }, 8, 3, 0.1],
      // Edges are lines, and come in from z8.5 (publiclands.js): a z10 one is
      // carried by the z9 tiles at nothing, and is on its way at z10.
      ['publiclands_pack_outline', 'line-opacity', { cat: 'forest', edge: 1, min_zoom: 10 }, 10, 2, 0.2],
      ['labels_place_locality', 'text-opacity', { kind: 'locality', name: 'A', min_zoom: 8 }, 8, 1, 0.2],
    ];
    for (const [id, prop, properties, grade, type, whole] of cases) {
      const layer = style.layers.find((l) => l.id === id);
      const at = (z) => opacityAt(layer.type, prop, layer.paint[prop], z, properties);
      expect(shows(layer, prop, grade - 1, properties, type), `${id} at z${grade - 1}`).toBe(true);
      expect(at(grade - 1), id).toBe(0);
      expect(at(grade), id).toBeGreaterThan(whole);
    }
  });

  // Over a whole zoom, linearly, trails took so long to come in that they
  // read as tiles still loading. They are front-loaded into the first half of
  // it; everything else keeps its even fade.
  it('fades a trail in over the first half of its zoom', () => {
    const trails = style.layers.filter((l) => l.source === 'overlay' && l['source-layer'] === 'trails'
      && l.type === 'line' && l.paint?.['line-opacity'] !== 0);
    expect(trails.length).toBeGreaterThan(0);
    const feature = { kind: 'path', min_zoom: 12 };
    for (const layer of trails) {
      const at = (z) => lineAt(layer.paint['line-opacity'], z, feature);
      if (!(at(13) > 0)) continue;   // a layer this feature is not drawn by
      expect(at(12), layer.id).toBe(0);
      expect(at(12.5) / at(13), layer.id).toBeGreaterThan(0.85);
    }
    const road = style.layers.find((l) => l.source === 'basemap' && l['source-layer'] === 'roads'
      && l.type === 'line' && Array.isArray(l.paint?.['line-opacity']));
    const r = (z) => lineAt(road.paint['line-opacity'], z, { kind: 'minor_road', min_zoom: 13 });
    expect(r(12.5) / r(13)).toBeLessThan(0.7);
  });

  // Placed by MapLibre along the road lines, shields slid along the road at
  // every zoom. They are points the server placed (shield_points.py), each
  // drawn from the zoom before its own, fading in there.
  it('draws each shield at its own place, fading in over the zoom before its own', () => {
    const layer = style.layers.find((l) => l.id === 'road_shields');
    expect([layer.source, layer['source-layer']]).toEqual(['publiclands', 'shields']);
    expect(layer.layout['symbol-placement'] ?? 'point').toBe('point');
    expect(JSON.stringify(layer.filter)).toContain('min_zoom');
    const at = (z) => lineAt(layer.paint['icon-opacity'], z, { network: 'US:I', shield_text: '5', min_zoom: 9 });
    expect(at(8)).toBe(0);
    expect(at(8.5)).toBeGreaterThan(0);
    expect(at(9)).toBe(1);
  });

  // MapLibre has to parse every curve per tile; a fade must not balloon it.
  it('keeps every faded opacity a modest expression', () => {
    for (const layer of style.layers) {
      for (const prop of opacityProps(layer)) {
        expect(JSON.stringify(layer.paint?.[prop] ?? 1).length, `${layer.id} ${prop}`).toBeLessThan(6000);
      }
    }
  });
});
