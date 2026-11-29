// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
import { useEffect, useRef } from "react";
import { vectorRef } from "../style";
import { PUBLICLAND_LABEL_SOURCE } from "../style/sources";
import { cellKey } from "../utils/labelRank";

// Deterministic thinning for the public-land area names (publiclands_labels).
// Their baked min_zoom grade alone isn't enough: adjacent Wilderness/Study
// Areas often share a grade, so at that zoom they'd all print at once and
// overlap (collision culling is disabled style-wide — see withStablePlacement).
// The center-label points live in vector tiles, so unlike the POI GeoJSON they
// can't be re-graded before they reach the map; instead this hook queries the
// loaded tiles and grants each name a slot in the same world-aligned grid
// labelRank.js uses. Town names (basemap places) claim their cells first, so an
// area name can never sit on a city label; then candidates claim cells in
// importance order (min_zoom grade, then name as a stable tie-break).
//
// Grants are MONOTONIC within the session: once a name has won a slot at some
// zoom, tiles loaded by later panning can never steal it — a visible label
// never disappears under you. Zooming out hides grants made at deeper zooms
// (grantedZoom > zoom), which is just the density gate running in reverse.
//
// The result reaches the map as DATA, never as a filter: the label layer reads
// a GeoJSON source of its own (PUBLICLAND_LABEL_SOURCE), and this hook writes
// one point per granted name into it, tagged with `gz`, the zoom it was
// granted at. The layer's static filter (zoom >= gz, publiclands.js) does the
// zoom gating, so the source is rewritten only when a grant is added. It used
// to be a setFilter on the merged `tiles` layer, and MapLibre 6 answers any
// filter or layout change by reloading the layer's source: on `tiles`, which
// carries the whole map, that re-parsed every tile on screen and emptied the
// cache after almost every zoom (docs/map-performance-audit.md, F1).
//
// What a write costs, and why it is made the way it is. Each write reloads
// this source's tiles and empties its cache of out-of-view tiles (MapLibre
// 6.12, TileManager.reload), and the harness (frontend/perf) put that at about
// 3 s of its 31-step scenario, with ten or eleven writes in it. Two things
// made it dear, and both are answered here:
//   • A rank ran 250 ms after the camera stopped, while the new zoom's tiles
//     were still arriving. It granted from what had loaded (and from the last
//     zoom's tiles still standing in for the rest), then again once the rest
//     came: often two writes for one move, and every write also restarted the
//     label tiles still loading. Now a rank that finds the map still loading
//     waits for `idle`, so it reads the whole view once, and writes once.
//   • setData replaces the data, so every label tile in view was re-tiled and
//     laid out again for a handful of new names. After the first write to a
//     map, names are added with updateData, which reloads only the tiles the
//     new points fall in (GeoJSONSource.shouldReloadTile); that needs a
//     feature id on every point, which each grant is given once.
// Not answered: any write still empties the source's out-of-view cache, so
// returning to ground left before a later grant lays its labels out again.
// The only cure is fewer writes, and a grant that is due is not put off.
// Moving the source's maxzoom down to share tiles across zooms was rejected:
// overzoomed points snap to the coarser tile's grid, and the names would move
// by a pixel or two.
//
// One difference from the filter: that matched by NAME, so two separate areas
// sharing a granted name both printed, though only one had claimed a cell. Now
// only the point that won the cell is drawn, which is what the grid intended.
const LAYER_ID = "publiclands_labels";
const CELL_PX = 120; // ~footprint of one wrapped area name + halo, screen px
const MIN_Z = 6; // publiclands_labels minzoom
const MAX_Z = 17;
const DEF_GRADE = 9; // grade assumed when a feature lacks min_zoom
const IS_CENTER_LABEL = ["all",
  ["==", ["geometry-type"], "Point"], ["==", ["get", "label"], 1]];

/** A cell key and its eight neighbours. */
function neighbourhood(key) {
  const [x, y] = key.split(":").map(Number);
  const out = [];
  for (let dx = -1; dx <= 1; dx++) for (let dy = -1; dy <= 1; dy++) out.push(`${x + dx}:${y + dy}`);
  return out;
}

export function usePublicLandLabelRank(map, ready) {
  const grantedRef = useRef(new Map()); // name -> { id, gz, lng, lat, props }
  const timerRef = useRef(null);

  useEffect(() => {
    if (!ready || !map) return;
    const granted = grantedRef.current;
    // The ids this map's source holds. A new map (or a remount) starts with an
    // empty source, so grants kept from before are written to it on the first
    // pass even if that pass grants nothing new.
    const written = new Set();
    let waitingForIdle = false;

    const recompute = () => {
      const source = map.getSource(PUBLICLAND_LABEL_SOURCE);
      if (!map.getLayer(LAYER_ID) || !source) return;
      const z = Math.max(MIN_Z, Math.min(MAX_Z, Math.floor(map.getZoom())));
      const taken = new Set();
      // Visible town names block their cells first.
      const places = vectorRef(map, "basemap", "places");
      for (const f of map.querySourceFeatures(places.source, {
        sourceLayer: places.sourceLayer, filter: ["==", ["get", "kind"], "locality"],
      })) {
        if (f.geometry?.type !== "Point") continue;
        if ((f.properties?.min_zoom ?? 0) > z) continue;
        taken.add(cellKey(f.geometry.coordinates[0], f.geometry.coordinates[1], z, CELL_PX));
      }
      // Already-granted names keep their cells.
      for (const g of granted.values()) {
        if (g.gz <= z) taken.add(cellKey(g.lng, g.lat, z, CELL_PX));
      }
      // New candidates from the loaded tiles (dedupe tile-buffer copies by name).
      const seen = new Set();
      const cands = [];
      const landuse = vectorRef(map, "overlay", "landuse");
      for (const f of map.querySourceFeatures(landuse.source, {
        sourceLayer: landuse.sourceLayer, filter: IS_CENTER_LABEL,
      })) {
        const name = f.properties?.name ?? f.properties?.land_type;
        if (name == null || seen.has(name) || granted.has(name)) continue;
        seen.add(name);
        if (f.geometry?.type !== "Point") continue;
        cands.push({
          name, grade: f.properties?.min_zoom ?? DEF_GRADE, c: f.geometry.coordinates,
          // The layer reads name/land_type (text), cat (ink) and min_zoom (sort
          // key) from the point, as it did from the tile; keep them all.
          props: { ...f.properties },
        });
      }
      cands.sort((a, b) => (a.grade - b.grade) || (a.name < b.name ? -1 : 1));
      for (const cand of cands) {
        if (Math.ceil(cand.grade) > z) continue; // not important enough yet
        const key = cellKey(cand.c[0], cand.c[1], z, CELL_PX);
        // Its neighbours too, not just its own cell: a wrapped area name is
        // about a cell wide, so two in adjacent cells print into each other
        // (three conservation areas along one river did exactly that).
        if (neighbourhood(key).some((k) => taken.has(k))) continue;
        taken.add(key);
        // Grants are never taken back, so the count so far is a unique id.
        granted.set(cand.name, { id: granted.size, gz: z, lng: cand.c[0], lat: cand.c[1], props: cand.props });
      }
      const fresh = [...granted.values()].filter((g) => !written.has(g.id));
      if (!fresh.length) return;
      const feature = (g) => ({
        type: "Feature",
        id: g.id,
        geometry: { type: "Point", coordinates: [g.lng, g.lat] },
        properties: { ...g.props, gz: g.gz },
      });
      // The first write to this map's source is the whole set, ids included,
      // which updateData needs to find on every feature already there; after
      // it, only the new names, so only their tiles are laid out again.
      if (written.size === 0) {
        source.setData({ type: "FeatureCollection", features: fresh.map(feature) });
      } else {
        source.updateData({ add: fresh.map(feature) });
      }
      for (const g of fresh) written.add(g.id);
    };

    // A rank while tiles are still loading would grant from part of the view
    // and write again when the rest came, so it waits until MapLibre is idle:
    // every tile in view loaded and the camera still. `loaded` is absent only
    // on a stand-in map, which is taken as settled.
    const onIdle = () => {
      waitingForIdle = false;
      recompute();
    };
    const settle = () => {
      if (map.loaded?.() === false) {
        if (!waitingForIdle) {
          waitingForIdle = true;
          map.once("idle", onIdle);
        }
        return;
      }
      recompute();
    };
    const schedule = () => {
      clearTimeout(timerRef.current);
      timerRef.current = setTimeout(settle, 250);
    };
    const onSourceData = (e) => {
      if (["overlay", "basemap", "tiles"].includes(e.sourceId) && e.isSourceLoaded) schedule();
    };
    map.on("moveend", schedule);
    map.on("zoomend", schedule);
    map.on("sourcedata", onSourceData);
    schedule();
    return () => {
      clearTimeout(timerRef.current);
      if (waitingForIdle) map.off("idle", onIdle);
      map.off("moveend", schedule);
      map.off("zoomend", schedule);
      map.off("sourcedata", onSourceData);
    };
  }, [map, ready]);
}
