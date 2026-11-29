// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// Per-tile versions for the web map's merged tiles (docs/merged-tiles-versions.md;
// docs/map-performance-plan.md, Phase 3D).
//
// A merged tile is cached forever under the `v` in its URL. That used to be
// one version for the whole world, so an area install changed every tile URL
// and the browser refetched the planet with it (docs/map-performance-audit.md,
// F5). The server now versions each z8 cell on its own, and this module is the
// browser's copy of that manifest: the map's transformRequest writes each
// tile's own version into its URL from here, and refreshTiles diffs the old
// manifest against the new one to reload only the tiles that changed.
//
// It is module state rather than React state because transformRequest is a
// plain callback MapLibre calls for every tile, outside any render, and the
// web app has one planning map at a time. useMapInit sets it from the version
// the first style is built with, before the map makes a request; refreshTiles
// moves it on.
//
// The mapping must agree exactly with the backend (app.services.map_store) and
// the Go tile server: a tile asked for under a version the server does not
// hold for it is refused with a 409, and one cached under the wrong version
// stays wrong for good.

const CELL_ZOOM = 8;

let manifest = null;

/**
 * The manifest from a `/api/tiles/version` answer's `cells`, or null when it
 * is missing or in a form this reader does not know. Null is not an error: it
 * means every merged tile uses the single `merged` version, as before the
 * manifest existed (the doc's "When the file is missing").
 */
export function parseTileVersions(cells) {
  if (!cells || typeof cells !== "object") return null;
  if (cells.schema !== 1 || cells.cell_zoom !== CELL_ZOOM) return null;
  if (typeof cells.low !== "string" || typeof cells.default !== "string") return null;
  if (!cells.cells || typeof cells.cells !== "object") return null;
  return cells;
}

/** The manifest the map is requesting tiles under now, or null. */
export function currentTileVersions() {
  return manifest;
}

/**
 * Replace the manifest from a version answer (or null to drop it). Returns
 * the manifest now in force.
 */
export function setTileVersions(version) {
  manifest = parseTileVersions(version?.cells);
  return manifest;
}

/**
 * A tile's version under a manifest: `low` below z8, else its z8 ancestor's
 * cell, or `default` for a cell the manifest does not list.
 */
export function tileVersion(m, z, x, y) {
  if (z < CELL_ZOOM) return m.low;
  const s = z - CELL_ZOOM;
  return m.cells[`${x >> s}/${y >> s}`] ?? m.default;
}

// Only the merged tile itself: /api/tiles/merged/{z}/{x}/{y}.mvt, with or
// without its `?v=`. Anchored, so a DEM, a sprite or another archive's URL
// never matches.
const MERGED_PREFIX = "/api/tiles/merged/";
const MERGED_TILE = /^\/api\/tiles\/merged\/(\d+)\/(\d+)\/(\d+)\.mvt(?:\?v=[^&#]*)?/;

/**
 * A merged tile URL with the tile's own version in place of the template's.
 * Anything else, and every URL while there is no manifest, comes back
 * unchanged, so the single version the source was built with applies.
 *
 * This runs on the main thread for every request the map makes, so it stays
 * cheap: a prefix test turns away everything but merged tiles before the
 * regex runs, and a merged tile costs one match and one string.
 */
export function versionedTileUrl(url) {
  const m = manifest;
  if (!m || !url.startsWith(MERGED_PREFIX)) return url;
  const hit = MERGED_TILE.exec(url);
  if (!hit) return url;
  const z = +hit[1];
  const v = tileVersion(m, z, +hit[2], +hit[3]);
  // Whatever followed the version stays; a query that had no `v` before it
  // joins with `&`, so the URL stays one query string.
  let rest = url.slice(hit[0].length);
  if (rest[0] === "?") rest = "&" + rest.slice(1);
  return `${MERGED_PREFIX}${hit[1]}/${hit[2]}/${hit[3]}.mvt?v=${v}${rest}`;
}

/** Whether two manifests give every tile the same version. Null equals null. */
export function sameTileVersions(a, b) {
  if (a === b) return true;
  if (!a || !b) return false;
  if (a.low !== b.low || a.default !== b.default) return false;
  const ka = Object.keys(a.cells);
  if (ka.length !== Object.keys(b.cells).length) return false;
  return ka.every((k) => a.cells[k] === b.cells[k]);
}

/**
 * What moved between two manifests:
 * - `cells`: the listed cells (in either) whose version is different now. A
 *   cell that left the list compares its old version against `default`, which
 *   is where it went; one that joined compares the old `default` against its
 *   own;
 * - `listed`: every cell listed in either, so a cell not here follows `default`;
 * - `default`: whether `default` moved, which changes every unlisted cell;
 * - `low`: whether the z0-7 version moved.
 */
export function diffTileVersions(prev, next) {
  const listed = new Set([...Object.keys(prev.cells), ...Object.keys(next.cells)]);
  const cells = new Set();
  for (const k of listed) {
    if ((prev.cells[k] ?? prev.default) !== (next.cells[k] ?? next.default)) cells.add(k);
  }
  return { cells, listed, default: prev.default !== next.default, low: prev.low !== next.low };
}

/** Whether a tile's version moved, under a diff from diffTileVersions. */
export function tileChanged(diff, z, x, y) {
  if (z < CELL_ZOOM) return diff.low;
  const s = z - CELL_ZOOM;
  const key = `${x >> s}/${y >> s}`;
  return diff.listed.has(key) ? diff.cells.has(key) : diff.default;
}

/** Whether a diff moved anything at all. */
export function anyTileChanged(diff) {
  return diff.low || diff.default || diff.cells.size > 0;
}
