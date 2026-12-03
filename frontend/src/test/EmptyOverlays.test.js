// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// The empty-overlay gate (pages/maps/hooks/useEmptyOverlays.js): a GeoJSON
// overlay with nothing in it has its layers hidden from the renderer so it
// loads no tiles, and gets them back the moment it has data.
import { afterEach, describe, expect, it, vi } from "vitest";
import { Style } from "maplibre-gl";
import { attachEmptyOverlayGate, isEmptySource } from "../pages/maps/hooks/useEmptyOverlays";

const EMPTY = { type: "FeatureCollection", features: [] };
const ONE = { type: "FeatureCollection", features: [{ type: "Feature", geometry: { type: "Point", coordinates: [0, 0] }, properties: {} }] };

// A map with GeoJSON sources held as MapLibre holds them (`_data`), layers
// with a minzoom, and an event bus.
function fakeMap({ sources, layers }) {
  const handlers = {};
  const src = Object.fromEntries(Object.entries(sources).map(([id, s]) => [id, { ...s }]));
  const lyr = Object.fromEntries(layers.map((l) => [l.id, { ...l }]));
  return {
    src, lyr,
    style: { tileManagers: Object.fromEntries(Object.keys(src).map((id) => [id, {}])), _order: layers.map((l) => l.id) },
    getSource: (id) => src[id],
    getLayer: (id) => lyr[id],
    triggerRepaint: vi.fn(),
    on(t, f) { (handlers[t] ||= []).push(f); },
    off(t, f) { handlers[t] = (handlers[t] || []).filter((h) => h !== f); },
    fire(t, e = {}) { for (const f of handlers[t] || []) f(e); },
  };
}

describe("what counts as an empty overlay", () => {
  it("is a GeoJSON collection with no features", () => {
    expect(isEmptySource({ type: "geojson", _data: { geojson: EMPTY } })).toBe(true);
    expect(isEmptySource({ type: "geojson", _data: { geojson: ONE } })).toBe(false);
    expect(isEmptySource({ type: "geojson", _data: { updateable: new Map() } })).toBe(true);
  });

  it("is never a source this cannot see into", () => {
    // Guessing empty would hide something someone asked to see; guessing
    // not empty only costs the tile jobs this saves.
    expect(isEmptySource({ type: "geojson", _data: { url: "/x.geojson" } })).toBe(false);
    expect(isEmptySource({ type: "geojson" })).toBe(false);
    expect(isEmptySource({ type: "geojson", _data: { geojson: ONE.features[0] } })).toBe(false);
    expect(isEmptySource({ type: "vector" })).toBe(false);
  });
});

describe("the empty-overlay gate", () => {
  const setup = () => fakeMap({
    sources: {
      tracks: { type: "geojson", _data: { geojson: EMPTY } },
      places: { type: "geojson", _data: { geojson: ONE } },
      tiles: { type: "vector" },
    },
    layers: [
      { id: "roads", source: "tiles", minzoom: 5 },
      { id: "tracks-line", source: "tracks", minzoom: 3 },
      { id: "tracks-label", source: "tracks" },
      { id: "places-dot", source: "places" },
    ],
  });

  it("hides only the layers of an empty overlay", () => {
    const map = setup();
    attachEmptyOverlayGate(map);
    expect(map.lyr["tracks-line"].minzoom).toBe(99);
    expect(map.lyr["tracks-label"].minzoom).toBe(99);
    expect(map.lyr["places-dot"].minzoom).toBeUndefined();
    expect(map.lyr.roads.minzoom).toBe(5);
  });

  it("gives the layers back, with their own floors, as soon as data starts loading", () => {
    // `sourcedataloading` is setData starting, with the data already in the
    // source: waiting for the worker's `sourcedata` would add its time to
    // how long a track takes to appear.
    const map = setup();
    attachEmptyOverlayGate(map);
    map.src.tracks._data = { geojson: ONE };
    map.fire("sourcedataloading", { dataType: "source", sourceId: "tracks" });
    expect(map.lyr["tracks-line"].minzoom).toBe(3);
    expect(map.lyr["tracks-label"].minzoom).toBeUndefined();
  });

  it("hides them again when the overlay is emptied", () => {
    // The hover preview fills and empties all day.
    const map = setup();
    attachEmptyOverlayGate(map);
    map.src.places._data = { geojson: EMPTY };
    map.fire("sourcedata", { dataType: "source", sourceId: "places", sourceDataType: "content" });
    expect(map.lyr["places-dot"].minzoom).toBe(99);
  });

  it("takes no notice of tile events", () => {
    // They come by the hundred on every move; a full check on each is waste.
    const map = setup();
    attachEmptyOverlayGate(map);
    map.src.tracks._data = { geojson: ONE };
    map.fire("sourcedata", { dataType: "source", sourceId: "tracks", tile: {} });
    expect(map.lyr["tracks-line"].minzoom).toBe(99);
  });

  it("leaves the layer toggles' visibility alone", () => {
    // The toggles own `visibility`; a gate that wrote it would switch on a
    // layer someone switched off.
    const map = setup();
    map.lyr["tracks-line"].visibility = "none";
    attachEmptyOverlayGate(map);
    map.src.tracks._data = { geojson: ONE };
    map.fire("sourcedataloading", {});
    expect(map.lyr["tracks-line"].visibility).toBe("none");
  });

  it("gives everything back when detached", () => {
    const map = setup();
    const detach = attachEmptyOverlayGate(map);
    detach();
    expect(map.lyr["tracks-line"].minzoom).toBe(3);
  });
});

// The real thing: a Style built over a stub map (as in RenderGate.test.js),
// with an empty GeoJSON source. What this proves: the source's `_data` is
// where and how this reads it, and the gate hides the real layer at every
// zoom and gives it back. That a source with only hidden layers loads no
// tiles is Style.update's `used` pass (RenderGate.js, "side effect"), and was
// measured in the browser: the harness's tile jobs per source.
describe("the empty-overlay gate against the real maplibre-gl", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("reads an empty overlay where MapLibre keeps it, and hides its layer until it fills", () => {
    vi.stubGlobal("Worker", class {
      postMessage() {}
      addEventListener() {}
      removeEventListener() {}
      terminate() {}
    });
    vi.stubGlobal("ImageData", class {});
    const stubMap = {
      _getMapId: () => 1,
      _requestManager: { transformRequest: (url) => ({ url }) },
      getPixelRatio: () => 1,
      setTerrain() {},
      migrateProjection() {},
    };
    const style = new Style(stubMap);
    style._load({
      version: 8,
      sources: { tracks: { type: "geojson", data: EMPTY } },
      layers: [{ id: "tracks-line", type: "line", source: "tracks" }],
    }, { validate: false });

    const source = style.tileManagers.tracks.getSource();
    expect(isEmptySource(source)).toBe(true);

    const handlers = {};
    const map = {
      style,
      getSource: (id) => style.tileManagers[id]?.getSource(),
      getLayer: (id) => style.getLayer(id),
      triggerRepaint() {},
      on(t, f) { (handlers[t] ||= []).push(f); },
      off() {},
    };
    attachEmptyOverlayGate(map);

    // Style.update counts a source used only for layers not isHidden() at
    // the camera's zoom (style.ts); a gated layer is hidden at every zoom.
    const layer = style.getLayer("tracks-line");
    expect(layer.isHidden(10)).toBe(true);
    expect(layer.isHidden(22)).toBe(true);

    source._data = { geojson: ONE };
    for (const f of handlers.sourcedataloading) f({});
    expect(layer.isHidden(10)).toBe(false);
  });
});
