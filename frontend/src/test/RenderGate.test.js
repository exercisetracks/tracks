// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// The render-only gate (pages/maps/hooks/renderGate.js) that use3D uses to
// shed labels during a tilted pan without re-parsing the map. The first block
// checks its bookkeeping on a fake map; the second checks, against the real
// maplibre-gl package, the MapLibre internals it depends on — that block is
// the one meant to fail on an upgrade that changes them.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Map as MapLibreMap, Style } from "maplibre-gl";
import { applyRenderGate, restoreRenderGate } from "../pages/maps/hooks/renderGate";

// A map whose layers are plain objects with a minzoom, and whose public
// restyling calls throw: the gate's whole point is never to make them.
function fakeMap(layers) {
  const byId = { ...layers };
  const refuse = (name) => () => { throw new Error(`${name} reloads the source`); };
  return {
    byId,
    getLayer: (id) => byId[id],
    triggerRepaint: vi.fn(),
    setLayoutProperty: refuse("setLayoutProperty"),
    setFilter: refuse("setFilter"),
    setLayerZoomRange: refuse("setLayerZoomRange"),
  };
}

describe("render gate bookkeeping", () => {
  it("hides a layer and gives it back its own zoom floor", () => {
    // Restoring to anything but the layer's own minzoom would show labels
    // at zooms the style keeps them out of (a town name at z3).
    const map = fakeMap({ names: { minzoom: 6 }, peaks: {} });
    const saved = {};
    applyRenderGate(map, ["names", "peaks"], saved);
    expect(map.byId.names.minzoom).toBe(99);
    expect(map.byId.peaks.minzoom).toBe(99);
    restoreRenderGate(map, saved);
    expect(map.byId.names.minzoom).toBe(6);
    expect(map.byId.peaks.minzoom).toBeUndefined();
    expect(saved).toEqual({});
  });

  it("asks for a frame after gating and after restoring", () => {
    // A field write schedules nothing; without the repaint a still camera
    // would keep drawing the labels the gate just hid, or keep them hidden.
    const map = fakeMap({ names: { minzoom: 6 } });
    const saved = {};
    applyRenderGate(map, ["names"], saved);
    expect(map.triggerRepaint).toHaveBeenCalledTimes(1);
    restoreRenderGate(map, saved);
    expect(map.triggerRepaint).toHaveBeenCalledTimes(2);
  });

  it("asks for a style update, so the source's use follows its layers", () => {
    // A repaint alone left a source whose layer came back marked unused, and
    // it loaded no tiles until the next zoom: the invisible directions line.
    const map = { ...fakeMap({ line: {} }), _update: vi.fn() };
    const saved = {};
    applyRenderGate(map, ["line"], saved);
    restoreRenderGate(map, saved);
    expect(map._update.mock.calls).toEqual([[true], [true]]);
    expect(map.triggerRepaint).not.toHaveBeenCalled();
  });

  it("keeps the real floor when one gesture gates twice", () => {
    // A second gate saving the already-raised 99 would "restore" the layer to
    // 99, and its labels would never come back.
    const map = fakeMap({ names: { minzoom: 6 } });
    const saved = {};
    applyRenderGate(map, ["names"], saved);
    applyRenderGate(map, ["names"], saved);
    restoreRenderGate(map, saved);
    expect(map.byId.names.minzoom).toBe(6);
  });

  it("does not claim a layer someone else has gated", () => {
    // Saving another holder's 99 would make our restore put back 99.
    const map = fakeMap({ names: { minzoom: 99 } });
    const saved = {};
    applyRenderGate(map, ["names"], saved);
    expect(saved).toEqual({});
    expect(map.triggerRepaint).not.toHaveBeenCalled();
  });

  it("skips a layer the style does not have", () => {
    // collectHeavyLayers reads the layer order a moment before the gate; a
    // layer removed in between must not throw out of a move handler.
    const map = fakeMap({ names: { minzoom: 6 } });
    const saved = {};
    applyRenderGate(map, ["gone", "names"], saved);
    expect(Object.keys(saved)).toEqual(["names"]);
  });

  it("leaves alone a layer that was never gated", () => {
    // Restore runs on every settle and on unmount, gated or not.
    const map = fakeMap({ names: { minzoom: 6 } });
    restoreRenderGate(map, {});
    expect(map.byId.names.minzoom).toBe(6);
    expect(map.triggerRepaint).not.toHaveBeenCalled();
  });

  it("does not write onto a layer the style replaced during the gate", () => {
    // A style reload mid-pan builds new StyleLayer objects with their own
    // floors; the saved one belongs to an object nothing draws any more.
    const map = fakeMap({ names: { minzoom: 6 } });
    const saved = {};
    applyRenderGate(map, ["names"], saved);
    const replacement = { minzoom: 99 };
    map.byId.names = replacement;
    restoreRenderGate(map, saved);
    expect(replacement.minzoom).toBe(99);
    expect(saved).toEqual({});
  });

  it("lets a zoom range set during the gate win over the saved floor", () => {
    // setLayerZoomRange (or a setStyle diff) mid-pan is a newer decision than
    // the one the gate remembered.
    const map = fakeMap({ names: { minzoom: 6 } });
    const saved = {};
    applyRenderGate(map, ["names"], saved);
    map.byId.names.minzoom = 8;
    restoreRenderGate(map, saved);
    expect(map.byId.names.minzoom).toBe(8);
  });
});

// The real thing. A whole maplibregl.Map cannot be built here (it needs
// WebGL), but its Style can: given a stub map and inert workers it loads a
// style synchronously and builds real StyleLayer objects. The gate is then
// driven through the real Map.prototype.getLayer, the same call it makes in
// the app.
//
// What this proves: that getLayer hands back the live StyleLayer, that
// raising its minzoom makes the real isHidden() true at every zoom and that
// restoring brings back its own behaviour, and that doing so queues no
// source reload — while setLayoutProperty("visibility") on the same style
// does, which is both the cost the gate avoids and the evidence that the
// "no reload" assertion is looking at the right place.
//
// What it does not prove: that the painter and the symbol placement read
// isHidden() / minzoom each frame (render/painter.ts, pauseable_placement.ts).
// That was measured in the browser (map-performance-audit §3.4) and needs a
// browser to check again after an upgrade.
describe("render gate against the real maplibre-gl", () => {
  let style;

  beforeEach(() => {
    // Style's constructor starts the worker pool and broadcasts to it. Workers
    // that never answer are enough: nothing here waits on one. ImageData is
    // referenced by the message serializer and jsdom has none.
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
    style = new Style(stubMap);
    style._load({
      version: 8,
      // Inline tile URLs, so loading the source fetches no TileJSON.
      sources: { tiles: { type: "vector", tiles: ["https://example.invalid/{z}/{x}/{y}.pbf"] } },
      layers: [{
        id: "names", type: "symbol", source: "tiles", "source-layer": "place",
        minzoom: 6, layout: { "text-field": "{name}" },
      }],
    }, { validate: false });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  // The helper's view of the map: the real public getLayer, plus a repaint.
  const mapOver = (s) => ({
    getLayer: (id) => MapLibreMap.prototype.getLayer.call({ style: s }, id),
    triggerRepaint: () => {},
  });

  it("hides the layer at every zoom and restores its own floor", () => {
    const layer = style.getLayer("names");
    expect(layer.isHidden(14)).toBe(false);
    expect(layer.isHidden(4)).toBe(true);

    const map = mapOver(style);
    expect(map.getLayer("names")).toBe(layer);

    const saved = {};
    applyRenderGate(map, ["names"], saved);
    expect(layer.isHidden(14)).toBe(true);
    expect(layer.isHidden(24)).toBe(true);

    restoreRenderGate(map, saved);
    expect(layer.isHidden(14)).toBe(false);
    expect(layer.isHidden(4)).toBe(true);
  });

  it("tells the worker the layer's real floor while it is gated", () => {
    // The worker builds no geometry for a layer hidden at the tile's zoom. A
    // layer gated before its copy reached the worker (the directions line,
    // added empty) went out at minzoom 99, and its line never drew.
    const saved = {};
    applyRenderGate(mapOver(style), ["names"], saved);
    expect(style.getLayer("names").isHidden(14)).toBe(true);
    expect(style.getLayer("names").serialize().minzoom).toBe(6);
    // What _updateWorkerLayers sends, and getStyle() returns.
    expect(style._serializeByIds(["names"])[0].minzoom).toBe(6);

    restoreRenderGate(mapOver(style), saved);
    expect(Object.prototype.hasOwnProperty.call(style.getLayer("names"), "serialize")).toBe(false);
    expect(style.getLayer("names").serialize().minzoom).toBe(6);
  });

  it("sends a layer added without a floor to the worker without one", () => {
    style.addLayer({ id: "route", type: "line", source: "tiles", "source-layer": "transportation" }, undefined, { validate: false });
    const saved = {};
    applyRenderGate(mapOver(style), ["route"], saved);
    expect(style.getLayer("route").isHidden(14)).toBe(true);
    const [sent] = style._serializeByIds(["route"]);
    expect(sent.minzoom).toBeUndefined();
    expect(style.getLayer("route").isHidden(14, true)).toBe(true);
    restoreRenderGate(mapOver(style), saved);
    expect(style.getLayer("route").isHidden(14)).toBe(false);
  });

  it("sends a zoom range set during the gate, not the floor it saved", () => {
    const saved = {};
    applyRenderGate(mapOver(style), ["names"], saved);
    style.setLayerZoomRange("names", 9, 24);
    expect(style.getLayer("names").serialize().minzoom).toBe(9);
    restoreRenderGate(mapOver(style), saved);
    expect(style.getLayer("names").minzoom).toBe(9);
  });

  it("drops its serialize from a layer the style replaced during the gate", () => {
    const saved = {};
    const gated = style.getLayer("names");
    applyRenderGate(mapOver(style), ["names"], saved);
    style.removeLayer("names");
    restoreRenderGate(mapOver(style), saved);
    expect(Object.prototype.hasOwnProperty.call(gated, "serialize")).toBe(false);
  });

  it("has an _update(true) that marks the style dirty and asks for a frame", () => {
    // Style.update, the only place a source's `used` is worked out, runs only
    // on a frame with the style dirty.
    const fake = { style: { _loaded: true }, triggerRepaint: vi.fn() };
    MapLibreMap.prototype._update.call(fake, true);
    expect(fake._styleDirty).toBe(true);
    expect(fake.triggerRepaint).toHaveBeenCalled();
  });

  it("queues no reload of the layer's source, where visibility does", () => {
    const saved = {};
    applyRenderGate(mapOver(style), ["names"], saved);
    restoreRenderGate(mapOver(style), saved);
    expect(style._updatedSources).toEqual({});
    expect(style._updatedLayers).toEqual({});

    // The control: the public way to hide it marks the whole source for a
    // reload, which is the re-parse of every tile the gate exists to avoid.
    style.setLayoutProperty("names", "visibility", "none");
    expect(style._updatedSources).toEqual({ tiles: "reload" });
  });
});
