// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
import { useEffect } from "react";
import { applyRenderGate, restoreRenderGate } from "./renderGate";

// Overlays with nothing in them cost no tile work.
//
// The style declares its GeoJSON overlays up front, empty (your tracks, saved
// places, activities, the hover preview, wildfires, smoke), and fills them
// when there is something to show. An empty GeoJSON source still has its
// layers drawn, so MapLibre still makes a tile for it: one worker job per
// tile in view, per source, on every move. On a 4K screen that is about 50
// jobs per overlay per zoom level, each answered with an empty tile that the
// main thread still has to receive, and each in the worker's queue ahead of
// the map tiles the person is waiting for (docs/map-performance-plan.md,
// phase 7).
//
// So while a GeoJSON source holds no features its layers are hidden from the
// renderer with the render gate (renderGate.js), which leaves the source with
// no visible layer: Style.update then marks it unused and MapLibre asks it for
// no tiles at all. When data arrives the layers are given back and the source
// loads tiles like any other. The gate never touches `visibility`, so the
// layer toggles (useLayerToggles) are unaffected; a layer shows when it is
// toggled on and its source has something to show.
//
// What counts as empty is read from the source's own copy of its data
// (GeoJSONSource._data, MapLibre 6.20), synchronously: a FeatureCollection
// with no features, or an updateable collection with none. A source loaded
// from a URL, or a shape this does not recognise, counts as not empty, so the
// worst a MapLibre change can do here is cost the tile jobs it saves.

/** Whether a GeoJSON source is known to hold no features. */
export function isEmptySource(source) {
  if (source?.type !== "geojson") return false;
  const d = source._data;
  if (!d || d.url) return false;
  if (d.updateable) return typeof d.updateable.size === "number" && d.updateable.size === 0;
  const g = d.geojson;
  if (!g) return false;
  if (g.type === "FeatureCollection") return Array.isArray(g.features) && g.features.length === 0;
  return false;
}

/** The layers drawn from each source, from the style's layer order. */
function layersBySource(map) {
  const out = {};
  const order = map.style?._order ?? [];
  for (const id of order) {
    let layer;
    try { layer = map.getLayer(id); } catch { continue; }
    if (!layer?.source) continue;
    (out[layer.source] ??= []).push(id);
  }
  return out;
}

/**
 * Wire the gate to a map. Returns a function that detaches it and gives every
 * gated layer back.
 */
export function attachEmptyOverlayGate(map) {
  // Per source, so filling one overlay gives back only its own layers.
  const saved = {};

  const sync = () => {
    const sources = map.style?.tileManagers;
    if (!sources) return;
    const bySource = layersBySource(map);
    for (const id of Object.keys(sources)) {
      let source;
      try { source = map.getSource(id); } catch { continue; }
      if (source?.type !== "geojson") continue;
      if (isEmptySource(source)) {
        saved[id] ??= {};
        applyRenderGate(map, bySource[id] ?? [], saved[id]);
      } else if (saved[id]) {
        restoreRenderGate(map, saved[id]);
        delete saved[id];
      }
    }
  };

  // `sourcedataloading` is setData starting: the new data is already in the
  // source, and giving the layers back now lets their tiles load alongside
  // the worker's indexing rather than after it. `sourcedata` with a content
  // or metadata change is the end of the same, and catches a source added
  // later. Tile events (they carry `tile`) change nothing here.
  const onSourceData = (e) => {
    if (e?.tile) return;
    sync();
  };
  // A new or changed style brings new layers, possibly over an empty source.
  const onStyleData = () => sync();

  map.on("sourcedataloading", onSourceData);
  map.on("sourcedata", onSourceData);
  map.on("styledata", onStyleData);
  sync();
  return () => {
    map.off("sourcedataloading", onSourceData);
    map.off("sourcedata", onSourceData);
    map.off("styledata", onStyleData);
    for (const id of Object.keys(saved)) restoreRenderGate(map, saved[id]);
  };
}

/** Hide the layers of empty GeoJSON overlays so they load no tiles. */
export function useEmptyOverlays(map, ready, enabled = true) {
  useEffect(() => {
    if (!ready || !map || !enabled) return undefined;
    return attachEmptyOverlayGate(map);
  }, [map, ready, enabled]);
}
