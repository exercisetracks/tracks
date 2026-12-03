// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later

// Hide map layers from the renderer without touching their tiles.
//
// Why this exists: every public way MapLibre (6.12) offers to hide a layer —
// setLayoutProperty("visibility"), setFilter, setLayerZoomRange — goes through
// Style._updateLayer, which marks the layer's whole source for reload. The
// TileManager then empties its out-of-view cache and re-parses every in-view
// tile of that source in the worker. On the web map's merged `tiles` source
// that is the whole map, and use3D's motion LOD did it twice per tilted pan:
// once to hide the labels and once to bring them back, so they returned only
// after a second full re-parse, 1.3–1.5 s after a 300 ms pan
// (docs/map-performance-audit.md, F2 and §4.1 item 2).
//
// What it does instead: raise the layer's `minzoom` on the main thread's own
// StyleLayer object to a zoom no camera reaches, and put the saved value back
// afterwards. MapLibre reads `minzoom` at render time — StyleLayer.isHidden()
// for drawing and querying, and placement checks the zoom range too — so the
// layer stops being drawn or placed on the next frame. The worker is never
// told: the tiles keep their buckets, nothing reloads, and the labels are back
// on the first frame after the restore.
//
// What it relies on, all of it MapLibre internals rather than API:
//   - map.getLayer(id) returns the live StyleLayer (style._layers[id]), not a
//     copy, so a write to it is seen by the renderer;
//   - that object's `minzoom` is a plain field read by isHidden() each frame;
//   - writing the field queues no source reload.
// src/test/RenderGate.test.js checks all three against the real maplibre-gl
// package, so an upgrade that changes any of them fails a test instead of
// silently leaving labels hidden or bringing the re-parse back. Keep every
// piece of that knowledge in this file.
//
// Side effect worth knowing: while a source has no visible layer at all,
// Style.update marks it unused and its tiles move to the out-of-view cache;
// they come back from there, unparsed, on restore. That happened with
// visibility "none" too, so it is not new.
//
// Which sources are in use is worked out only in Style.update, and the map
// runs that only on a frame with the style marked dirty: a zoom, a style
// edit, never a pan or a plain repaint. So a gate change asks for exactly
// that (map._update(true), what MapLibre's own zoom handler calls). With only
// a repaint, a source whose last layer came back stayed "unused" and loaded no
// tiles until the next zoom: the directions line, set onto an overlay the
// empty-overlay gate had hidden (useEmptyOverlays), was invisible.

// Above any zoom the map can reach (maxZoom tops out at 24), so isHidden()
// is true for the gated layer at every camera position.
const GATED_MINZOOM = 99;

// Hide each of `ids` from the renderer, remembering its zoom floor in `saved`
// (a plain object the caller keeps, id → { layer, minzoom }) for
// restoreRenderGate. Safe to call repeatedly within one gesture: an id
// already in `saved` is skipped, so its real floor is never overwritten with
// GATED_MINZOOM. Missing layers are skipped.
export function applyRenderGate(map, ids, saved) {
  let changed = false;
  for (const id of ids) {
    if (saved[id]) continue;
    let layer;
    try { layer = map.getLayer(id); } catch { continue; }
    if (!layer) continue;
    // Already at the gated floor but not ours to restore (someone else gated
    // it): leave it, or we would "restore" it to GATED_MINZOOM forever.
    if (layer.minzoom === GATED_MINZOOM) continue;
    saved[id] = { layer, minzoom: layer.minzoom };
    layer.minzoom = GATED_MINZOOM;
    changed = true;
  }
  // The renderer only re-reads minzoom when it draws a frame, and nothing
  // about a field write schedules one.
  if (changed) redrawStyle(map);
}

// Put back every zoom floor held in `saved` and empty it. A layer is left
// alone when it is no longer the object that was gated (the style was
// replaced or the layer re-added: the new one already has its own floor), or
// when its floor is no longer GATED_MINZOOM (something set a zoom range in
// between, e.g. a setStyle diff, and that value wins).
export function restoreRenderGate(map, saved) {
  let changed = false;
  for (const id of Object.keys(saved)) {
    const entry = saved[id];
    delete saved[id];
    let live;
    try { live = map.getLayer(id); } catch { continue; }
    if (!live || live !== entry.layer) continue;
    if (live.minzoom !== GATED_MINZOOM) continue;
    live.minzoom = entry.minzoom;
    changed = true;
  }
  if (changed) redrawStyle(map);
}

// A frame that re-evaluates the style, so each source's "used" follows its
// layers (see the top of this file); a plain repaint where that is missing.
function redrawStyle(map) {
  if (typeof map._update === "function") map._update(true);
  else map.triggerRepaint?.();
}
