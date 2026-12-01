// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { featureFilter } from '@maplibre/maplibre-gl-style-spec';
import { buildSources } from '../pages/maps/style/sources';
import { buildStyle } from '../pages/maps/style';
import { buildLabels } from '../pages/maps/style/layers/labels';
import { overlayPublicLandFilters, packRegions } from '../pages/maps/style/layers/publiclands';

describe('buildSources', () => {
  it('produces standard ZXY tile URLs, not pmtiles:// protocol', () => {
    const sources = buildSources();

    expect(sources.basemap.type).toBe('vector');
    expect(sources.basemap.tiles).toBeDefined();
    expect(sources.basemap.url).toBeUndefined();
    expect(sources.basemap.tiles[0]).toMatch(/^\/api\/tiles\/basemap\/\{z\}\/\{x\}\/\{y\}\.mvt$/);
    expect(sources.basemap.attribution).toContain('OpenStreetMap');
  });

  it('defines the basemap and the single OSM overlay vector sources', () => {
    const sources = buildSources();
    expect(sources.basemap).toBeDefined();
    expect(sources.contours).toBeDefined();
    // The five former per-theme overlays are now one multi-layer `overlay` source.
    expect(sources.overlay).toBeDefined();
    expect(sources.overlay.type).toBe('vector');
    expect(sources.overlay.tiles[0]).toMatch(/^\/api\/tiles\/master_overlay\/\{z\}\/\{x\}\/\{y\}\.mvt/);
    expect(sources.overlay.minzoom).toBe(4);
    expect(sources.overlay.maxzoom).toBe(15);
    // The per-theme sources are gone — their layers now read `overlay`.
    for (const k of ['trails_osm', 'water_osm', 'areas_osm', 'infra_osm', 'landuse_osm']) {
      expect(sources[k]).toBeUndefined();
    }
    // dem is added dynamically by useRegionDownload (not in buildSources).
    expect(sources.dem).toBeUndefined();
  });

  it('uses .mvt extension for vector sources (matching go-pmtiles MVT archive type)', () => {
    const sources = buildSources();
    expect(sources.basemap.tiles[0]).toContain('.mvt');
  });

  it('has correct zoom ranges for basemap source', () => {
    const sources = buildSources();
    expect(sources.basemap.minzoom).toBe(0);
    expect(sources.basemap.maxzoom).toBe(15);
  });

  // The DEM source is NOT in buildSources — useRegionDownload adds it (and the
  // hillshade layer above) only once master_dem.pmtiles is confirmed present,
  // so a deployment without terrain data doesn't request tiles that 204.
  it('does not ship a DEM source in the base style', () => {
    const sources = buildSources();
    expect(sources.dem).toBeUndefined();
  });

});

describe('buildStyle', () => {
  it('returns a valid MapLibre style spec (version 8)', () => {
    const style = buildStyle();
    expect(style.version).toBe(8);
  });

  it('has valid glyphs and sprite endpoints', () => {
    const style = buildStyle();
    expect(style.glyphs).toBe('/api/fonts/{fontstack}/{range}.pbf');
    expect(style.sprite).toBe('/api/sprite/usgs');
  });

  it('has sources with required tile URLs', () => {
    const style = buildStyle();
    expect(style.sources.basemap.tiles).toBeDefined();
    expect(style.sources.basemap.tiles[0]).toContain('/api/tiles/basemap/');
  });

  it('has layers array with all layer groups', () => {
    const style = buildStyle();
    expect(Array.isArray(style.layers)).toBe(true);
    expect(style.layers.length).toBeGreaterThan(15);

    const layerIds = style.layers.map(l => l.id);
    expect(layerIds).toContain('background');
    // hillshade is deliberately absent — added at runtime with the DEM source.
    expect(layerIds).not.toContain('hillshade');
    expect(layerIds).toContain('earth');
    expect(layerIds).toContain('water_polygons');
  });

  it('hillshade is added at runtime, not baked into the style', () => {
    // buildHillshade exists but index.js deliberately leaves it out; see the
    // comment at the top of pages/maps/style/index.js.
    const style = buildStyle();
    const hs = style.layers.find(l => l.id === 'hillshade');
    expect(hs).toBeUndefined();
  });

  // The served style takes the other branch: a native client cannot add a source
  // to its own style after load, so relief is in the document or it never
  // arrives. Naming an archive that may be absent is safe only because the
  // backend drops unservable sources and their layers before anyone sees it.
  describe('includeDem (the document the backend serves)', () => {
    it('carries both elevation sources', () => {
      const style = buildStyle('123', { includeDem: true });
      expect(style.sources.dem.type).toBe('raster-dem');
      expect(style.sources.dem.tiles[0]).toContain('/api/tiles/master_dem/');
      expect(style.sources.dem_overview.maxzoom).toBe(7);
    });

    it('cache-busts the regional DEM like every other archive', () => {
      const style = buildStyle('123', { includeDem: true });
      expect(style.sources.dem.tiles[0]).toContain('?v=123');
    });

    it('draws relief above the area fills and below the line work', () => {
      // Under the fills the shading is buried — landcover_overview alone is a
      // 55% wash from z8.5 to z13 — which reads as a DEM that never loaded.
      const ids = buildStyle('', { includeDem: true }).layers.map(l => l.id);
      const firstRoad = ids.findIndex(id => id.startsWith('roads'));
      for (const fill of ['landcover_overview', 'veg_fill', 'publiclands_pack_fill', 'publiclands_overlay_fill']) {
        expect(ids.indexOf('hillshade')).toBeGreaterThan(ids.indexOf(fill));
        expect(ids.indexOf('hillshade_overview')).toBeGreaterThan(ids.indexOf(fill));
      }
      expect(ids.indexOf('hillshade')).toBeLessThan(firstRoad);
      // Sharp regional shading above the overzoomed global relief.
      expect(ids.indexOf('hillshade')).toBeGreaterThan(ids.indexOf('hillshade_overview'));
    });

    it('crossfades the two relief layers instead of stacking them', () => {
      // Both layers are semi-transparent, so any zoom where both draw at
      // strength shades the same hills twice — and by then the overview is
      // overzoomed, so what lands on top of the sharp relief is a blurry copy
      // of it. Their exaggerations must therefore be complementary: as one
      // rises the other falls, and the total is flat across the handover.
      const layers = buildStyle('', { includeDem: true }).layers;

      const rampAt = (id) => {
        const stops = layers.find(l => l.id === id).paint['hillshade-exaggeration'];
        // ["interpolate", ["linear"], ["zoom"], z0, v0, z1, v1, ...]
        const pairs = [];
        for (let i = 3; i < stops.length; i += 2) pairs.push([stops[i], stops[i + 1]]);
        return (zoom) => {
          if (zoom <= pairs[0][0]) return pairs[0][1];
          if (zoom >= pairs[pairs.length - 1][0]) return pairs[pairs.length - 1][1];
          for (let i = 1; i < pairs.length; i++) {
            const [z0, v0] = pairs[i - 1];
            const [z1, v1] = pairs[i];
            if (zoom <= z1) return v0 + ((v1 - v0) * (zoom - z0)) / (z1 - z0);
          }
          return 0;
        };
      };

      const overview = rampAt('hillshade_overview');
      const regional = rampAt('hillshade');
      const total = overview(8);

      expect(total).toBeGreaterThan(0);
      for (const zoom of [8, 8.5, 9, 9.5, 10, 12]) {
        expect(overview(zoom) + regional(zoom)).toBeCloseTo(total, 5);
      }
      // And they really do swap ends, rather than both being flat.
      expect(overview(8)).toBeGreaterThan(overview(10));
      expect(regional(10)).toBeGreaterThan(regional(8));
      expect(overview(10)).toBe(0);
    });

    it('still references only defined sources', () => {
      const style = buildStyle('', { includeDem: true });
      const names = Object.keys(style.sources);
      style.layers.forEach(l => {
        if (l.source) expect(names).toContain(l.source);
      });
    });

    it('is off by default, so the browser is unaffected', () => {
      const ids = buildStyle().layers.map(l => l.id);
      expect(ids).not.toContain('hillshade');
      expect(ids).not.toContain('hillshade_overview');
      expect(buildStyle().sources.dem).toBeUndefined();
    });
  });


  it('references only defined source names in layers', () => {
    const style = buildStyle();
    const sourceNames = Object.keys(style.sources);
    style.layers.forEach(layer => {
      if (layer.source) {
        expect(sourceNames).toContain(layer.source);
      }
    });
  });

  it('background color is #F8F6F0 (USGS paper)', () => {
    const style = buildStyle();
    const bg = style.layers.find(l => l.id === 'background');
    expect(bg).toBeDefined();
    expect(bg.paint['background-color']).toBe('#F8F6F0');
  });

  it('contours source is vector with correct URL and zoom range', () => {
    const sources = buildSources();
    expect(sources.contours.type).toBe('vector');
    expect(sources.contours.tiles[0]).toMatch(/^\/api\/tiles\/master_contours\/\{z\}\/\{x\}\/\{y\}\.mvt/);
    expect(sources.contours.minzoom).toBe(9);
    expect(sources.contours.maxzoom).toBe(12);
  });

  it('contours layer group exists with index and intermediate layers', () => {
    const style = buildStyle();
    const ids = style.layers.map(l => l.id);
    expect(ids).toContain('contours_index');
    expect(ids).toContain('contours_intermediate');
    expect(ids).toContain('contours_labels');
  });
});

// The web map draws every vector archive from one source, so a tile on screen
// is one request rather than four (the Go tile server, go-pmtiles/merged). A layer
// left pointing at a source the merge removed would draw nothing, silently.
describe('buildStyle merged (the web map)', () => {
  it('reads every vector archive from one source', () => {
    const style = buildStyle('', { merged: true });
    for (const gone of ['basemap', 'overlay', 'routes_osm', 'contours', 'publiclands']) {
      expect(style.sources[gone]).toBeUndefined();
    }
    expect(style.sources.tiles.tiles[0]).toBe('/api/tiles/merged/{z}/{x}/{y}.mvt');
    const ids = new Set(Object.keys(style.sources));
    for (const layer of style.layers) {
      if (layer.source) expect(ids.has(layer.source), layer.id).toBe(true);
    }
  });

  it('names each archive layer with its archive prefix, as the backend does', () => {
    const plain = buildStyle();
    const merged = buildStyle('', { merged: true });
    const byId = Object.fromEntries(merged.layers.map((l) => [l.id, l]));
    const expectPrefix = { basemap: '', overlay: 'ov_', routes_osm: 'rt_', contours: 'ct_', publiclands: 'pl_' };
    let checked = 0;
    for (const layer of plain.layers) {
      if (!(layer.source in expectPrefix)) continue;
      expect(byId[layer.id].source).toBe('tiles');
      expect(byId[layer.id]['source-layer']).toBe(expectPrefix[layer.source] + layer['source-layer']);
      checked++;
    }
    expect(checked).toBeGreaterThan(20);
  });

  it('keys route hover on the route section, as the routes source did', () => {
    expect(buildStyle('', { merged: true }).sources.tiles.promoteId).toEqual({ rt_routes: 'feat_key' });
  });
});

// A well-used trail's name was unreadable under its own activity tracks.
describe('activity tracks under the labels', () => {
  it('draws every base-map label above the activity tracks', () => {
    const ids = buildStyle().layers.map((l) => l.id);
    const types = Object.fromEntries(buildStyle().layers.map((l) => [l.id, l.type]));
    const hover = ids.indexOf('activity_tracks_hover');
    const custom = ids.indexOf('custom_tracks_line') >= 0 ? ids.indexOf('custom_tracks_line') : ids.findIndex((id) => id.startsWith('custom_tracks'));
    const between = ids.slice(0, custom).filter((id) => types[id] === 'symbol');
    expect(between.length).toBeGreaterThan(5);
    for (const id of between) expect(ids.indexOf(id), id).toBeGreaterThan(hover);
  });

  it('keeps the courses and saved places above the labels, as before', () => {
    const ids = buildStyle().layers.map((l) => l.id);
    const lastLabel = Math.max(...buildStyle().layers.map((l, i) => (l.type === 'symbol' && !/custom|saved|fire|wildfire/.test(l.id) ? i : -1)));
    expect(ids.findIndex((id) => id.startsWith('custom_tracks'))).toBeGreaterThan(lastLabel);
  });
});

// MapLibre 6 drops a relative sprite URL without a word, and the web map lost
// every icon (peaks, POIs, a saved place's symbol) for weeks.
describe('the style the browser loads', () => {
  it('names its sprite by an absolute URL', async () => {
    const { webStyle } = await import('../pages/maps/hooks/useMapInit');
    const style = webStyle('https://maps.example.org');
    expect(style.sprite).toBe('https://maps.example.org/api/sprite/usgs');
    expect(() => new URL(style.sprite)).not.toThrow();
  });

  // A manifest and image cached apart, from different builds, drew every icon
  // one slot over: a park with the public-works symbol, a peak with the park's.
  it('names its sprite by the sheet\'s version, where MapLibre keeps it', async () => {
    const { webStyle } = await import('../pages/maps/hooks/useMapInit');
    const style = webStyle('https://maps.example.org', 'abc123');
    expect(style.sprite).toBe('https://maps.example.org/api/sprite/usgs?v=abc123');
    // MapLibre inserts the ratio and extension into the path, before the query.
    const u = new URL(style.sprite);
    u.pathname += '@2x.png';
    expect(u.href).toBe('https://maps.example.org/api/sprite/usgs@2x.png?v=abc123');
  });

  it('reads the legend and saved-place symbols from the same versioned sheet', async () => {
    const { spriteFile } = await import('../pages/maps/utils/sprite');
    expect(spriteFile('abc123', '@2x', 'json')).toBe('/api/sprite/usgs@2x.json?v=abc123');
    expect(spriteFile(null, '', 'png')).toBe('/api/sprite/usgs.png');
  });
});

// A city park used to read only as a place with no roads.
describe('green spaces', () => {
  it('fills parks green above the land washes, and names them', () => {
    const layers = buildStyle().layers;
    const ids = layers.map((l) => l.id);
    const parks = layers.find((l) => l.id === 'landuse_parks');
    expect(parks.filter[2][1]).toEqual(expect.arrayContaining(['park', 'golf_course', 'pitch', 'grass', 'garden']));
    for (const wash of ['landcover_overview', 'publiclands_pack_fill', 'publiclands_overlay_fill']) {
      expect(ids, wash).toContain(wash);
      expect(ids.indexOf('landuse_parks'), wash).toBeGreaterThan(ids.indexOf(wash));
    }
    expect(ids).toContain('labels_parks');
  });
});

// Inside a downloaded area the basemap drew a second line under every trail,
// and its name competed with the overlay's for the same line.
describe('basemap trails under the overlay', () => {
  it('leaves out basemap paths wholly inside the downloaded areas', async () => {
    const { maskedTrailFilters, buildTrails } = await import('../pages/maps/style/layers/trails');
    const areas = [[[[-117, 47], [-116, 47], [-116, 48], [-117, 48], [-117, 47]]]];
    const masked = maskedTrailFilters(areas);
    for (const layer of buildTrails()) {
      expect(masked[layer.id]).toEqual(['all', layer.filter,
        ['!', ['within', { type: 'MultiPolygon', coordinates: areas }]]]);
    }
    expect(maskedTrailFilters([])).toEqual(Object.fromEntries(buildTrails().map((l) => [l.id, l.filter])));
  });

  it('masks the layers the phone masks (BasemapTrailMask.kt)', async () => {
    const { buildTrails } = await import('../pages/maps/style/layers/trails');
    const fs = await import('node:fs');
    const kt = fs.readFileSync('../mobile/app/src/main/java/com/tracks/app/ui/map/BasemapTrailMask.kt', 'utf8');
    const listed = [...kt.match(/val LAYERS = listOf\(([\s\S]*?)\)/)[1].matchAll(/"([a-z_]+)"/g)].map((m) => m[1]);
    expect(listed).toEqual(buildTrails().map((l) => l.id));
  });

  it('gives every named trail more room for its name close in', () => {
    const labels = buildStyle().layers.find((l) => l.id === 'osm_trails_labels');
    expect(labels.layout['text-max-angle']).toEqual(['interpolate', ['linear'], ['zoom'], 12, 40, 15, 70]);
  });
});

describe("features fade in and labels share space", () => {
  const layers = buildStyle("").layers;

  // Minor roads and side trails appear feature by feature (their min_zoom);
  // they used to pop in whole. Each fades over the zoom after its first.
  it("fades every road and trail line in per feature", () => {
    const roadsAndTrails = layers.filter(
      (l) => l.type === "line" && ["roads", "trails"].includes(l["source-layer"]) &&
        typeof l.paint?.["line-opacity"] !== "number",
    );
    expect(roadsAndTrails.length).toBeGreaterThan(5);
    const faded = roadsAndTrails.filter((l) => JSON.stringify(l.paint["line-opacity"]).includes('"min_zoom"'));
    expect(faded.length).toBeGreaterThan(roadsAndTrails.length * 0.7);
  });

  // A park's shelter printed over the park's own name: both collide now, and
  // the park is placed first (above), so the shelter is the one that yields.
  it("places park names before the POIs inside them, with collision on", () => {
    const park = layers.findIndex((l) => l.id === "labels_parks");
    const pois = layers.findIndex((l) => l.id === "poi_db_icons");
    expect(park).toBeGreaterThan(pois);
    for (const i of [park, pois]) {
      expect(layers[i].metadata?.["tracks:collide"]).toBe(true);
      expect(layers[i].layout["text-allow-overlap"]).not.toBe(true);
    }
  });

  // Three taps in one park printed "Drinking Water" three deep: water and
  // trailhead icons still always show, but their names now collide.
  it("always draws water and trailhead icons but culls their stacked names", () => {
    for (const id of ["poi_water_icons", "poi_trailhead_icons"]) {
      const layer = layers.find((l) => l.id === id);
      expect(layer.metadata?.["tracks:collide"]).toBe(true);
      expect(layer.layout["icon-allow-overlap"]).toBe(true);
      expect(layer.layout["text-allow-overlap"]).not.toBe(true);
    }
  });
});

// Public lands come from two archives (docs/public-lands-plan.md): a region's
// pack, unclipped, and each downloaded area's overlay, clipped to its ground.
// Every feature has to draw from exactly one of them. Drawn from both, each
// public land inside an area is washed twice as dark and its border banded
// twice; drawn from neither, it is gone.
describe('public lands from the pack and from the areas', () => {
  const NAMES = ['fill', 'outline', 'labels', 'boundary_labels'];
  // Region codes are ISO 3166-1 alpha-2; these two are from its user-assigned
  // range, and stand for any region.
  const PACKED = 'xa';
  const OTHER = 'xb';
  // A feature each layer draws, as MapLibre hands it to the filter: type 1 is
  // a point, 3 a polygon.
  const SAMPLE = {
    fill: [{}, { type: 3, zoom: 12 }],
    outline: [{}, { type: 3, zoom: 12 }],
    labels: [{ label: 1, label_z: 4 }, { type: 1, zoom: 12 }],
    boundary_labels: [{ edge_label: 1 }, { type: 1, zoom: 14 }],
  };
  const layerOf = (style, id) => style.layers.find((l) => l.id === id);
  const passes = (layer, properties, { type, zoom }) =>
    featureFilter(layer.filter, layer.id).filter({ zoom }, { type, properties });

  it('builds every public-land layer once from the pack and once from the overlay', () => {
    const merged = buildStyle('', { merged: true });
    const served = buildStyle('', { includeDem: true });
    const ids = merged.layers.map((l) => l.id).filter((id) => id.startsWith('publiclands'));
    expect(ids.sort()).toEqual(NAMES.flatMap((n) => [`publiclands_overlay_${n}`, `publiclands_pack_${n}`]).sort());
    for (const n of NAMES) {
      expect(layerOf(merged, `publiclands_pack_${n}`)).toMatchObject({ source: 'tiles', 'source-layer': 'pl_landuse' });
      expect(layerOf(merged, `publiclands_overlay_${n}`)).toMatchObject({ source: 'tiles', 'source-layer': 'ov_landuse' });
      expect(layerOf(served, `publiclands_pack_${n}`)).toMatchObject({ source: 'publiclands', 'source-layer': 'landuse' });
      expect(layerOf(served, `publiclands_overlay_${n}`)).toMatchObject({ source: 'overlay', 'source-layer': 'landuse' });
    }
  });

  // The pack is built z4-12. Declared deeper, every z13+ tile would be a 404
  // asked for again on every visit, as the DEM's were.
  it('reads the pack from its own archive, z4-12, overzoomed above', () => {
    const { publiclands } = buildSources('7');
    expect(publiclands).toMatchObject({ type: 'vector', minzoom: 4, maxzoom: 12 });
    expect(publiclands.tiles).toEqual(['/api/tiles/master_publiclands/{z}/{x}/{y}.mvt?v=7']);
  });

  it('hides an overlay feature only where its region has a pack installed', () => {
    const style = buildStyle('', { merged: true, packRegions: [PACKED] });
    for (const n of NAMES) {
      const [properties, at] = SAMPLE[n];
      const overlay = layerOf(style, `publiclands_overlay_${n}`);
      const pack = layerOf(style, `publiclands_pack_${n}`);
      expect(passes(overlay, { ...properties, region: PACKED }, at), n).toBe(false);
      expect(passes(overlay, { ...properties, region: OTHER }, at), n).toBe(true);
      // Land outside every region carries no region, and only an area has it.
      expect(passes(overlay, properties, at), n).toBe(true);
      expect(passes(pack, { ...properties, region: PACKED }, at), n).toBe(true);
    }
    // With no pack installed, the overlay draws all of its land, as it always did.
    const unpacked = buildStyle('', { merged: true });
    for (const n of NAMES) {
      const [properties, at] = SAMPLE[n];
      expect(passes(layerOf(unpacked, `publiclands_overlay_${n}`), { ...properties, region: PACKED }, at), n).toBe(true);
    }
  });

  // The names are ranked when the tiles are built (backend
  // app.services.landuse_labels); nothing ranks them in the browser any more,
  // so the filter alone decides which show.
  it('shows a centre name from its ranked zoom, and an unranked one from z11', () => {
    const names = layerOf(buildStyle('', { merged: true }), 'publiclands_pack_labels');
    const point = (zoom) => ({ type: 1, zoom });
    expect(passes(names, { label: 1, label_z: 7 }, point(6))).toBe(false);
    expect(passes(names, { label: 1, label_z: 7 }, point(7))).toBe(true);
    expect(passes(names, { label: 1, label_z: 7 }, point(15))).toBe(true);
    // From an overlay built before the ranks were baked in.
    expect(passes(names, { label: 1 }, point(10))).toBe(false);
    expect(passes(names, { label: 1 }, point(11))).toBe(true);
    // The centre point only: the edge samples are the boundary labels'.
    expect(passes(names, { edge_label: 1, label_z: 4 }, point(15))).toBe(false);
    expect(passes(names, { label: 1, label_z: 4 }, { type: 3, zoom: 15 })).toBe(false);
  });

  // The numbers are the plan's table ("The look"), tuned against screenshots.
  it('fades in from z4 with the state names, at the plan\'s weights', () => {
    const style = buildStyle('', { merged: true });
    for (const archive of ['pack', 'overlay']) {
      const fill = layerOf(style, `publiclands_${archive}_fill`);
      const band = layerOf(style, `publiclands_${archive}_outline`);
      const names = layerOf(style, `publiclands_${archive}_labels`);
      expect([fill.minzoom, band.minzoom, names.minzoom]).toEqual([4, 4, 4]);
      expect(fill.paint['fill-opacity']).toEqual(['interpolate', ['linear'], ['zoom'], 4, 0, 4.6, 0.22, 8.5, 0.22, 11, 0.10, 15, 0.09]);
      expect(band.paint['line-width']).toEqual(['interpolate', ['linear'], ['zoom'], 4, 0.6, 6, 1.0, 11, 2.4, 14, 3.4]);
      expect(band.paint['line-opacity']).toEqual(['interpolate', ['linear'], ['zoom'], 4, 0, 4.6, 0.65, 12, 0.85]);
      expect(names.layout['text-size']).toEqual(['interpolate', ['linear'], ['zoom'], 4, 11, 7, 12.5, 11, 14.5, 14, 17]);
      expect(names.paint['text-opacity']).toEqual(['interpolate', ['linear'], ['zoom'], 4, 0, 4.6, 0.95]);
    }
  });

  // A little more contrast than the old halfway band, "not by a lot": 40% of
  // the way from a category's deep edge to its wash. For a national forest
  // that is #2A4C16 lifted toward #9CCB7E.
  it('draws the border band 40% of the way from the deep edge to the wash', () => {
    const band = layerOf(buildStyle(), 'publiclands_pack_outline').paint['line-color'];
    expect(band[band.indexOf('forest') + 1]).toBe('#587f40');
  });

  it('lays both washes under both bands, and the names where they were', () => {
    const ids = buildStyle('', { merged: true }).layers.map((l) => l.id);
    const at = (id) => ids.indexOf(id);
    // The pack's first in each pair, so where both draw (an overlay built
    // before the region tags) the overlay's own z15 detail lies on top.
    const stack = ['fill', 'outline'].flatMap((n) => [`publiclands_pack_${n}`, `publiclands_overlay_${n}`]);
    expect(stack.map(at)).toEqual(stack.map(at).sort((a, b) => a - b));
    expect(at('publiclands_overlay_outline')).toBeLessThan(ids.findIndex((id) => id.startsWith('roads')));
    // The boundary tags collide, so they go below every other label, which
    // claims its space first; the centre names go above the place names.
    const placeNames = buildLabels().map((l) => at(l.id)).filter((i) => i >= 0);
    const edges = ['pack', 'overlay'].map((a) => at(`publiclands_${a}_boundary_labels`));
    const centres = ['pack', 'overlay'].map((a) => at(`publiclands_${a}_labels`));
    expect(placeNames.length).toBeGreaterThan(5);
    expect(Math.max(...edges)).toBeLessThan(Math.min(...placeNames));
    expect(Math.max(...placeNames)).toBeLessThan(Math.min(...centres));
  });

  // refreshTiles brings a map whose regions changed to these filters, and
  // compares before writing. Built from other code, they would differ by a
  // byte, and every check would reload the whole merged source.
  it('refilters a map to exactly what a fresh style would be built with', () => {
    const style = buildStyle('', { merged: true, packRegions: [PACKED, OTHER] });
    const filters = overlayPublicLandFilters([PACKED, OTHER]);
    expect(Object.keys(filters).sort()).toEqual(NAMES.map((n) => `publiclands_overlay_${n}`).sort());
    for (const [id, filter] of Object.entries(filters)) expect(layerOf(style, id).filter).toEqual(filter);
  });

  // The served style is generated with no region; the plan has the server
  // write the installed ones in as it serves it, and the list is in the same
  // place in every overlay filter for that.
  it('generates the served style with no region hidden, the list last in each overlay filter', () => {
    const served = buildStyle('', { includeDem: true });
    for (const n of NAMES) {
      expect(layerOf(served, `publiclands_overlay_${n}`).filter.at(-1))
        .toEqual(['any', ['!', ['has', 'region']], ['!', ['in', ['get', 'region'], ['literal', []]]]]);
    }
  });

  it('reads the installed regions from the version answer, and none from one without', () => {
    expect(packRegions(null)).toEqual([]);
    expect(packRegions({ merged: '1' })).toEqual([]);
    expect(packRegions({ publiclands: {} })).toEqual([]);
    expect(packRegions({ publiclands: { regions: PACKED } })).toEqual([]);
    // Sorted and without repeats, so one set of regions always builds one filter.
    expect(packRegions({ publiclands: { regions: [OTHER, PACKED, OTHER, 3] } })).toEqual([PACKED, OTHER]);
  });
});
