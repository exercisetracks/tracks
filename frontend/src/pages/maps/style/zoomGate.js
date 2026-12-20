// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// Deterministic per-feature zoom gating — what thins the map, so collision
// has little left to do. Collision alone re-places symbols based on what
// else is in the viewport: panning reshuffles which labels win, so the map
// "reflows" as you move. It now only settles clashes between kinds of label
// (Symbol placement in ./index.js). Layers with a baked per-feature
// importance grade (min_zoom for places/POIs/public lands, tier for trail
// badges — lower = more important) gate each feature on it directly: a symbol
// renders iff zoom >= its grade. The visible set at a given zoom is a pure
// function of the data, so panning never changes it, and zooming in densifies
// by importance exactly like collision used to — minus the shuffling.
//
// MapLibre only allows ["zoom"] at the top level of an expression, so the
// grade-vs-zoom comparison can't be written directly. gateByMinZoom() builds
// the legal equivalent: a top-level ["step", ["zoom"], …] with one output per
// integer zoom, each a ["case"] comparing the feature's grade to that zoom
// literal. (Symbol layout re-evaluates at integer zooms, so integer steps lose
// nothing.)
//
//   prop    feature property holding the grade (e.g. "min_zoom", "tier")
//   def     grade assumed when the property is missing
//   value   expression to emit when the feature qualifies — or a function
//           (z) => expr for values that themselves vary by zoom band
//   from/to integer zoom range to enumerate (clamp to the layer's own range;
//           below `from` the `from` case applies)
//   hidden  emitted when the feature doesn't qualify ("" = no text/icon)
//   lead    zooms ahead of its grade a feature shows (parks: one ahead)
//   early   zooms sooner still the feature is admitted, to fade in there and be
//           whole where it shows (style/fade.js reads both off the gate).
//           Only where the tiles already carry it then: the planet basemap
//           holds a feature a zoom before its min_zoom, so 1 suits a lead of
//           0 there; a park, shown a zoom ahead, arrives just as it shows.
export function gateByMinZoom(prop, def, value, { from = 3, to = 16, hidden = "", lead = 0, early = 0 } = {}) {
  const valueAt = typeof value === "function" ? value : () => value;
  const caseFor = (z) =>
    ["case", ["<=", ["coalesce", ["get", prop], def], z + lead + early], valueAt(z), hidden];
  const step = ["step", ["zoom"], caseFor(from)];
  for (let z = from + 1; z <= to; z++) step.push(z, caseFor(z));
  return step;
}
