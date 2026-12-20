// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { featureFilter, createPropertyExpression, latest } from '@maplibre/maplibre-gl-style-spec';
import { buildSources } from '../pages/maps/style/sources';
import { buildStyle } from '../pages/maps/style';
import { buildLabels, buildLeadingLabels } from '../pages/maps/style/layers/labels';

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

    it('draws relief above the ground fills and below the line work', () => {
      // Under the fills the shading is buried — landcover_overview alone is a
      // 55% wash from z8.5 to z13 — which reads as a DEM that never loaded.
      const ids = buildStyle('', { includeDem: true }).layers.map(l => l.id);
      const firstRoad = ids.findIndex(id => id.startsWith('roads'));
      for (const fill of ['landcover_overview', 'veg_fill', 'landuse_parks']) {
        expect(ids.indexOf('hillshade')).toBeGreaterThan(ids.indexOf(fill));
        expect(ids.indexOf('hillshade_overview')).toBeGreaterThan(ids.indexOf(fill));
      }
      expect(ids.indexOf('hillshade')).toBeLessThan(firstRoad);
      // Sharp regional shading above the overzoomed global relief.
      expect(ids.indexOf('hillshade')).toBeGreaterThan(ids.indexOf('hillshade_overview'));
    });

    it('tints the relief with public land rather than bleaching it off the peaks', () => {
      // Under the hillshade, its white highlight washed the land's colour off
      // every sunlit face, and the peaks seemed to rise out of the land.
      const ids = buildStyle('', { includeDem: true }).layers.map(l => l.id);
      for (const pl of ['publiclands_pack_fill', 'publiclands_pack_outline']) {
        expect(ids.indexOf(pl)).toBeGreaterThan(ids.indexOf('hillshade'));
        expect(ids.indexOf(pl)).toBeLessThan(ids.findIndex(id => id.startsWith('roads')));
      }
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
    // The archive's first zoom (backend CONTOUR_MIN_ZOOM): one later and its
    // z8 tiles would never be asked for.
    expect(sources.contours.minzoom).toBe(8);
    expect(sources.contours.maxzoom).toBe(12);
  });

  it('contours layer group exists with index and intermediate layers', () => {
    const style = buildStyle();
    const ids = style.layers.map(l => l.id);
    expect(ids).toContain('contours_index');
    expect(ids).toContain('contours_intermediate');
    expect(ids).toContain('contours_labels');
  });

  it('contour lines start with their archive, at z8', () => {
    const style = buildStyle();
    for (const id of ['contours_index', 'contours_intermediate']) {
      expect(style.layers.find(l => l.id === id).minzoom).toBe(buildSources().contours.minzoom);
    }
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
describe('land cover', () => {
  // Overzoomed from z7, its edges sit well off the shore, and drawn over the
  // water it tinted whole sounds green.
  it('lies under the water, which stops it at the shore', () => {
    const ids = buildStyle('').layers.map((l) => l.id);
    const water = ids.indexOf('water_polygons');
    expect(water).toBeGreaterThan(0);
    for (const id of ['landcover', 'landcover_overview']) {
      expect(ids.indexOf(id)).toBeGreaterThanOrEqual(0);
      expect(ids.indexOf(id)).toBeLessThan(water);
    }
  });
});

describe('green spaces', () => {
  it('fills parks green above the ground washes, and names them', () => {
    const layers = buildStyle().layers;
    const ids = layers.map((l) => l.id);
    const parks = layers.find((l) => l.id === 'landuse_parks');
    expect(parks.filter[2][1]).toEqual(expect.arrayContaining(['park', 'golf_course', 'pitch', 'grass', 'garden']));
    // Not above the public-land wash: that tints the relief, which an opaque
    // meadow on a mountainside must not cover (index.js).
    for (const wash of ['landcover_overview', 'veg_fill']) {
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

  // A route shield printed on a town's name, and an airstrip's name on a
  // trailhead's: both were drawn with allow-overlap, so neither gave way.
  it("places every point label with collision", () => {
    const point = layers.filter((l) => l.type === "symbol"
      && !String(l.layout?.["symbol-placement"] || "point").startsWith("line"));
    expect(point.length).toBeGreaterThan(15);
    for (const l of point) {
      expect([l.id, l.layout["text-allow-overlap"]]).not.toEqual([l.id, true]);
      expect([l.id, l.layout["text-ignore-placement"]]).not.toEqual([l.id, true]);
    }
  });

  // MapLibre places the top layer first, so the stack is the priority: town
  // names and trailheads win, a park beats the shelter inside it, and the
  // public-land names and shields sit between.
  it("stacks the labels in priority order, the winner on top", () => {
    const order = ["labels_place_locality", "poi_trailhead_icons", "poi_water_icons",
      "publiclands_pack_labels", "road_shields", "labels_parks", "park_icons", "poi_db_icons",
      "labels_water_lakes", "labels_water_gnis", "labels_roads_minor"];
    const at = order.map((id) => layers.findIndex((l) => l.id === id));
    expect(at.every((i) => i >= 0)).toBe(true);
    for (let k = 1; k < at.length; k++) expect([order[k], at[k]]).toEqual([order[k], Math.min(at[k], at[k - 1])]);
  });

  // Three taps in one park printed "Drinking Water" three deep: water and
  // trailhead icons always show, and keep their room, but their names give way.
  it("always draws water and trailhead icons but culls their stacked names", () => {
    for (const id of ["poi_water_icons", "poi_trailhead_icons", "saved_places_icon"]) {
      const layer = layers.find((l) => l.id === id);
      expect(layer.layout["icon-allow-overlap"]).toBe(true);
      expect(layer.layout["icon-ignore-placement"]).not.toBe(true);
      expect(layer.layout["text-allow-overlap"]).not.toBe(true);
    }
  });

  // A reservoir in an area's own OSM extract printed its name a second time,
  // in POI ink, under the basemap's water-lettered one.
  it("names an OSM water body with the water names, not the POIs", () => {
    const water = { type: "Point", properties: { kind: "water", name: "Lake" } };
    const draws = (id) => featureFilter(layers.find((l) => l.id === id).filter, `layers.${id}.filter`)
      .filter({ zoom: 14 }, water);
    expect(draws("labels_water_gnis")).toBe(true);
    expect(draws("poi_db_icons")).toBe(false);
  });
});

// Public lands come from one archive, the public-land pack
// (docs/public-lands-plan.md). The downloaded areas' overlays carried their own
// copy once, filtered out region by region where a pack was installed; that
// copy and its filter are gone.
describe('public lands from the pack', () => {
  const NAMES = ['fill', 'outline', 'labels', 'boundary_labels'];
  const layerOf = (style, id) => style.layers.find((l) => l.id === id);
  const passes = (layer, properties, { type, zoom }) =>
    featureFilter(layer.filter, layer.id).filter({ zoom }, { type, properties });
  // A paint property as MapLibre evaluates it at [zoom] for a feature.
  const paintAt = (layer, prop, zoom, properties = {}) => {
    const expr = createPropertyExpression(layer.paint[prop], prop, latest[`paint_${layer.type}`][prop]);
    expect(expr.result, prop).toBe('success');
    return expr.value.evaluate({ zoom }, { type: 'Polygon', properties });
  };

  // Two wildernesses side by side read as one: the border between areas of
  // one kind was not drawn. It is now, softer than where the land changes.
  it('draws a seam between two areas of one kind thinner and fainter than an edge', () => {
    const outline = layerOf(buildStyle(''), 'publiclands_pack_outline');
    for (const z of [10, 12, 14]) {
      for (const prop of ['line-width', 'line-opacity']) {
        const edge = paintAt(outline, prop, z, { cat: 'wilderness', edge: 1 });
        const seam = paintAt(outline, prop, z, { cat: 'wilderness', seam: 1 });
        expect(seam).toBeGreaterThan(0);
        expect(seam).toBeLessThan(edge);
      }
    }
  });

  // The ids are the ones the phone's layer groups (LayerGroups.kt) and the web
  // toggles name, so they did not change when the overlay's copies went.
  it('builds every public-land layer once, from the pack', () => {
    const merged = buildStyle('', { merged: true });
    const served = buildStyle('', { includeDem: true });
    const ids = merged.layers.map((l) => l.id).filter((id) => id.startsWith('publiclands'));
    expect(ids.sort()).toEqual(NAMES.map((n) => `publiclands_pack_${n}`).sort());
    for (const n of NAMES) {
      expect(layerOf(merged, `publiclands_pack_${n}`)).toMatchObject({ source: 'tiles', 'source-layer': 'pl_landuse' });
      expect(layerOf(served, `publiclands_pack_${n}`)).toMatchObject({ source: 'publiclands', 'source-layer': 'landuse' });
    }
    expect(served.layers.some((l) => l.source === 'overlay' && l['source-layer'] === 'landuse')).toBe(false);
    // No region is filtered any more.
    expect(JSON.stringify(served.layers.filter((l) => l.id.startsWith('publiclands')))).not.toContain('"region"');
  });

  // The pack is built z4-12. Declared deeper, every z13+ tile would be a 404
  // asked for again on every visit, as the DEM's were.
  it('reads the pack from its own archive, z4-12, overzoomed above', () => {
    const { publiclands } = buildSources('7');
    expect(publiclands).toMatchObject({ type: 'vector', minzoom: 4, maxzoom: 12 });
    expect(publiclands.tiles).toEqual(['/api/tiles/master_publiclands/{z}/{x}/{y}.mvt?v=7']);
  });

  // The names are ranked when the tiles are built (backend
  // app.services.landuse_labels); nothing ranks them in the browser any more,
  // so the filter alone decides which show.
  // The zoom buttons step by whole zooms: a name due at z7 has to be whole
  // there, so it is admitted at z6, where the tiles carry it, to fade in.
  it('admits a centre name a zoom before its ranked zoom, and is whole at it', () => {
    const names = layerOf(buildStyle('', { merged: true }), 'publiclands_pack_labels');
    const point = (zoom) => ({ type: 1, zoom });
    expect(passes(names, { label: 1, label_z: 7 }, point(5))).toBe(false);
    expect(passes(names, { label: 1, label_z: 7 }, point(6))).toBe(true);
    expect(passes(names, { label: 1, label_z: 7 }, point(15))).toBe(true);
    const opacity = (zoom) => paintAt(names, 'text-opacity', zoom, { label: 1, label_z: 7 });
    expect(opacity(6)).toBe(0);
    expect(opacity(7)).toBeCloseTo(0.95, 4);
    // From a pack built before the ranks were baked in.
    expect(passes(names, { label: 1 }, point(9))).toBe(false);
    expect(passes(names, { label: 1 }, point(10))).toBe(true);
    // The centre point only: the edge samples are the boundary labels'.
    expect(passes(names, { edge_label: 1, label_z: 4 }, point(15))).toBe(false);
    expect(passes(names, { label: 1, label_z: 4 }, { type: 3, zoom: 15 })).toBe(false);
  });

  // The maintainer: barely there at the country view, right at z14. So close
  // in it is exactly what it was, and further out it carries more weight the
  // further out it is, easing smoothly from one to the other.
  describe('a look that changes with the zoom', () => {
    const style = buildStyle('', { merged: true });
    const fill = layerOf(style, 'publiclands_pack_fill');
    const band = layerOf(style, 'publiclands_pack_outline');
    const forest = { cat: 'forest', min_zoom: 4 };
    const lum = (c) => 0.2126 * c.r + 0.7152 * c.g + 0.0722 * c.b;

    it('closes in on a soft band in the category hue', () => {
      // 40% of the way from a forest's deep edge (#2A4C16) to its wash.
      const c = paintAt(band, 'line-color', 14, forest);
      expect([c.r, c.g, c.b].map((v) => Math.round(v * 255))).toEqual([0x51, 0x7d, 0x3e]);
    });

    // The wash lies over the hillshade (index.js). Strong enough to hide the
    // shading, it would flatten every mountain inside public land.
    it('stays light enough at every zoom for the relief to read through it', () => {
      for (let z = 4; z <= 18; z += 0.25) {
        expect(paintAt(fill, 'fill-opacity', z, forest), `z${z}`).toBeLessThanOrEqual(0.3);
      }
    });

    it('carries more weight further out: a stronger wash and a darker edge', () => {
      for (const z of [5, 7, 9, 11]) {
        expect(paintAt(fill, 'fill-opacity', z, forest), `wash z${z}`)
          .toBeGreaterThan(paintAt(fill, 'fill-opacity', 14, forest));
      }
      expect(lum(paintAt(band, 'line-color', 5, forest))).toBeLessThan(lum(paintAt(band, 'line-color', 14, forest)));
    });

    // Close in, the edge is the band that says where the land is; far out it
    // only outlines a shape a few pixels across.
    it('widens and softens the edge close in', () => {
      expect(paintAt(band, 'line-width', 14, forest)).toBeGreaterThan(paintAt(band, 'line-width', 5, forest));
      expect(paintAt(band, 'line-blur', 14, forest)).toBeGreaterThan(paintAt(band, 'line-blur', 5, forest));
    });

    it('eases down with the zoom, never back up, between z5 and z14', () => {
      let prev = { wash: Infinity, dark: -Infinity };
      for (let z = 5; z <= 14; z += 0.25) {
        const wash = paintAt(fill, 'fill-opacity', z, forest);
        const dark = lum(paintAt(band, 'line-color', z, forest));
        expect(wash, `z${z}`).toBeLessThanOrEqual(prev.wash + 1e-9);
        expect(dark, `z${z}`).toBeGreaterThanOrEqual(prev.dark - 1e-9);
        prev = { wash, dark };
      }
    });
  });

  it('lays the wash under the band, and the names where they were', () => {
    const ids = buildStyle('', { merged: true }).layers.map((l) => l.id);
    const at = (id) => ids.indexOf(id);
    expect(at('publiclands_pack_fill')).toBeLessThan(at('publiclands_pack_outline'));
    expect(at('publiclands_pack_outline')).toBeLessThan(ids.findIndex((id) => id.startsWith('roads')));
    // The boundary tags repeat round a whole edge, so they go below every
    // other label, which claims its space first; the centre names go between
    // the lesser labels and the leading ones (water, trailheads, towns).
    const lesser = buildLabels().map((l) => at(l.id)).filter((i) => i >= 0);
    const leading = buildLeadingLabels().map((l) => at(l.id)).filter((i) => i >= 0);
    expect(lesser.length).toBeGreaterThan(5);
    expect(leading.length).toBeGreaterThan(3);
    expect(at('publiclands_pack_boundary_labels')).toBeLessThan(Math.min(...lesser));
    expect(Math.max(...lesser)).toBeLessThan(at('publiclands_pack_labels'));
    expect(at('publiclands_pack_labels')).toBeLessThan(Math.min(...leading));
  });
});

// An unnamed trailhead or viewpoint once read "Trailhead" / "Viewpoint", which
// said nothing the icon did not and took the space a real name needed.
describe('trailhead and viewpoint labels', () => {
  const layerOf = (id) => [...buildLabels(), ...buildLeadingLabels()].find((l) => l.id === id);
  const textAt = (layer, zoom, properties) => {
    const spec = latest[`layout_${layer.type}`]['text-field'];
    const expr = createPropertyExpression(layer.layout['text-field'], 'text-field', spec);
    expect(expr.result).toBe('success');
    const v = expr.value.evaluate({ zoom }, { type: 'Point', properties });
    return typeof v === 'string' ? v : v.toString();
  };

  it('draws a trailhead by its own name, and an unnamed one with no label', () => {
    const layer = layerOf('poi_trailhead_icons');
    expect(textAt(layer, 14, { kind: 'trailhead', name: 'Ocean Ridge Trailhead' })).toBe('Ocean Ridge Trailhead');
    expect(textAt(layer, 14, { kind: 'trailhead' })).toBe('');
  });

  it('draws a viewpoint by its own name, and an unnamed one with no label', () => {
    const layer = layerOf('poi_db_icons');
    const at = { min_zoom: 10, label_zoom: 10 };
    expect(textAt(layer, 16, { ...at, kind: 'viewpoint', name: 'Gull Point' })).toBe('Gull Point');
    expect(textAt(layer, 16, { ...at, kind: 'viewpoint' })).toBe('');
  });

  it('still labels other unnamed kinds by what they are', () => {
    const layer = layerOf('poi_db_icons');
    expect(textAt(layer, 16, { min_zoom: 10, label_zoom: 10, kind: 'mine_shaft' })).toBe('Mine Shaft');
  });
});
