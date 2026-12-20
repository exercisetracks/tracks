// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// ── Everything fades in ──────────────────────────────────────────────────────
// Nothing on the map should pop into view: not a layer switching on at its
// `minzoom`, and not a feature switching on at its own zoom (a minor road at its
// `min_zoom`, a public land's name at its `label_z`, a town at its grade).
// withFades() sweeps the assembled style once and rewrites every layer's opacity
// as a fade: 0 where the thing first draws, its tuned value a moment later.
//
// That moment comes before the zoom the thing is due at wherever the tiles
// allow, not after it: the zoom buttons step by whole zooms, and a name or a
// layer still at 0 exactly where a press of + lands reads as missing. So a
// layer is drawn from a fade's width below its minzoom, and a feature from a
// zoom below its grade, where its tiles already carry it. Where they do not
// (a layer at its tiles' first zoom, a feature our archives write at its grade
// to keep their tiles light), it fades in after. A filter or a label that
// admits features by zoom says itself where they start: the public-land names
// and the towns are admitted a zoom early for this.
//
// MapLibre allows `["zoom"]` only as the input of a top-level `interpolate` or
// `step`, so two zoom curves cannot be multiplied. fadeIn() builds the one curve
// that is their product instead: its stops are the union of the layer's own and
// the fade's, and each stop's output is the layer's value at that zoom times the
// fade's factor there. The layer's value between its own stops is worked out
// here, as MapLibre would (linear or exponential, or the step in force), and may
// be a data expression (a `match` on `cat`) as well as a number.
//
// A per-feature fade is a data expression too: the zoom a feature first draws at
// is read from the feature (its `gate`), bound once with `let` so the curve
// spells it out once, not once per stop. MapLibre finds the zoom curve through a
// `let`, in GL JS and in Native alike.
//
// One engine rule shapes the rest. An opacity that reads the feature as well as
// the zoom (a "composite" expression) is not evaluated at the camera's zoom:
// MapLibre evaluates it per tile at the tile's zoom and the one above, and
// interpolates between those two in the shader
// (maplibre-gl src/data/program_configuration.ts, CompositeExpressionBinder).
// So a composite fade can only run over whole zooms, from an integer to the
// next, and fadeIn gives such a curve a stop at every integer in the range a
// gate can fall in, which is also what makes each feature's fade exact. A layer
// whose curve is composite and whose minzoom is fractional would switch on part
// way up that ramp, so withFades starts it at the integer below instead.

// How far a camera fade runs, in zooms: long enough to read as a fade, short
// enough that a layer is at full strength a moment after it arrives.
export const FADE_ZOOMS = 0.6;

// A quick fade: the trails' own (QUICK_SOURCES). A feature's fade has to run
// between two whole zooms (the header), but how it runs between them is the
// curve's interpolation, which MapLibre applies in the shader too. An
// exponential base below 1 front-loads it: at 1/64 a trail is 65% in a quarter
// of a zoom after its own zoom, 89% at half a zoom, and whole at the next. Over
// a whole zoom, linearly, trails took so long to arrive that they read as slow
// tiles (the maintainer, 2026-12-19).
export const QUICK_FADE_BASE = 1 / 64;
const QUICK_SOURCES = new Set(["overlay/trails"]);

// Per-feature gates fall at integer zooms from the sources' minimum to the last
// zoom tiles are built for (15); a feature gated at 15 is full at 16.
const GATE_MAX = 15;

// The variable a gated curve binds the feature's first zoom to.
const GATE_VAR = "appears";

// A layer can say how it appears, where the sweep cannot read it from the layer
// itself: `{ from }` for the zoom it starts at, when that is not its minzoom
// (a layer whose minzoom is changed at runtime), and `{ gate }` for the zoom a
// feature starts at, or `{ gate: null }` for none. Removed from the style once
// read.
export const APPEARS = "tracks:appears";

// The opacity properties of each layer type. Hillshade and background have
// none (the relief's own handover is a crossfade of its exaggerations,
// hillshade.js).
const OPACITY_PROPS = {
  fill: ["fill-opacity"],
  line: ["line-opacity"],
  symbol: ["text-opacity", "icon-opacity"],
  circle: ["circle-opacity", "circle-stroke-opacity"],
  "fill-extrusion": ["fill-extrusion-opacity"],
  raster: ["raster-opacity"],
};

// Properties MapLibre lets read the feature. The others take a camera fade only.
const DATA_DRIVEN = new Set(["fill-opacity", "line-opacity", "text-opacity", "icon-opacity",
  "circle-opacity", "circle-stroke-opacity"]);

// What a symbol layer draws, per opacity property: a fade on text with no text
// is bytes for nothing.
const SYMBOL_PART = { "text-opacity": "text-field", "icon-opacity": "icon-image" };

// The zoom each archive's features first draw at, by `source/source-layer` as
// the style names them before mergeSources. Read where the layer says nothing
// of its own (a filter or a layout gate, below). A feature is meant to be whole
// at its grade (`min_zoom`) and to fade in over the zoom before it, which it can
// only do where its tiles already hold it there:
//  • The planet basemap (Protomaps) carries `min_zoom` one above the first
//    tile that holds the feature: every tile holds features up to its own zoom
//    plus one. So a road, a lake or a county name arrives at min_zoom - 1, and
//    fades in there.
//  • Our archives write a feature into its tiles at its grade, less a lead in
//    the layers that carry it early (backend tippecanoe_writer.FADE_LEAD,
//    mirrored in OVERLAY_LEAD below). Those arrive at min_zoom - 1 too; the
//    rest arrive at their grade and fade in over the zoom after it.
// Layers on any other archive (contours, POIs, routes) have no per-feature zoom
// in their tiles, and fade in with the layer.
const OWN_ZOOM = ["ceil", ["coalesce", ["get", "min_zoom"], 0]];
const ARRIVAL = ["-", OWN_ZOOM, 1];

// tippecanoe_writer.FADE_LEAD: the overlay layers written a zoom early.
const OVERLAY_LEAD = new Set(["landuse", "shields"]);
const ours = (layer) => (OVERLAY_LEAD.has(layer) ? ARRIVAL : OWN_ZOOM);

const SOURCE_GATES = {
  "basemap/roads": ARRIVAL,
  "basemap/water": ARRIVAL,
  "basemap/places": ARRIVAL,
  "basemap/pois": ARRIVAL,
  "overlay/trails": ours("trails"),
  "overlay/water": ours("water"),
  "overlay/infra": ours("infra"),
  "overlay/areas": ours("areas"),
  // The public-land pack is written through the overlay's `landuse` layer.
  "publiclands/landuse": ours("landuse"),
  // The route shields (backend shield_points.py) ride in the same archive.
  "publiclands/shields": ours("shields"),
};

const round = (v) => Math.round(v * 10000) / 10000;
const isZoom = (e) => Array.isArray(e) && e.length === 1 && e[0] === "zoom";
const reads = (expr, op) => JSON.stringify(expr ?? null).includes(`"${op}"`);
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

/**
 * An opacity as a curve over zoom: `{ interp, stops: [[zoom, value]…], step }`,
 * or null for a shape fadeIn cannot read (a zoom curve nested in something
 * else). A constant, or a data expression that does not read the zoom, is a
 * curve with no stops.
 */
function readCurve(expr) {
  if (expr === undefined) return { interp: ["linear"], stops: [], value: 1 };
  if (!Array.isArray(expr)) return { interp: ["linear"], stops: [], value: expr };
  if (expr[0] === "interpolate" && isZoom(expr[2])) {
    const stops = [];
    for (let i = 3; i < expr.length; i += 2) stops.push([expr[i], expr[i + 1]]);
    return { interp: expr[1], stops };
  }
  if (expr[0] === "step" && isZoom(expr[1])) {
    const stops = [[-Infinity, expr[2]]];
    for (let i = 3; i < expr.length; i += 2) stops.push([expr[i], expr[i + 1]]);
    return { interp: ["linear"], stops, step: true };
  }
  if (reads(expr, "zoom")) return null;
  return { interp: ["linear"], stops: [], value: expr };
}

// How far [z] is from z0 to z1 under MapLibre's interpolation [interp].
function factor(interp, z, z0, z1) {
  const t = (z - z0) / (z1 - z0);
  if (interp[0] === "exponential" && interp[1] !== 1) {
    const b = interp[1];
    return (b ** (z - z0) - 1) / (b ** (z1 - z0) - 1);
  }
  if (interp[0] === "linear" || interp[0] === "exponential") return t;
  throw new Error(`fadeIn: cannot read a ${interp[0]} interpolation`);
}

// [v] scaled by the number [k]: a number stays a number, and an expression is
// wrapped only when it has to be.
function scale(v, k) {
  if (k === 0 || v === 0) return 0;
  if (k === 1) return v;
  return typeof v === "number" ? round(v * k) : ["*", v, round(k)];
}

function mix(a, b, t) {
  if (t <= 0 || same(a, b)) return a;
  if (t >= 1) return b;
  if (typeof a === "number" && typeof b === "number") return round(a + (b - a) * t);
  const parts = [scale(a, 1 - t), scale(b, t)].filter((p) => p !== 0);
  return parts.length === 1 ? parts[0] : ["+", ...parts];
}

/** The curve's value at [z]: the step in force, or the mix of its two neighbouring stops. */
export function valueAt(curve, z) {
  const { stops } = curve;
  if (!stops.length) return curve.value;
  if (curve.step) {
    let out = stops[0][1];
    for (const [sz, v] of stops) if (sz <= z) out = v;
    return out;
  }
  if (z <= stops[0][0]) return stops[0][1];
  for (let i = 1; i < stops.length; i++) {
    const [z1, v1] = stops[i];
    if (z <= z1) {
      const [z0, v0] = stops[i - 1];
      return mix(v0, v1, factor(curve.interp, z, z0, z1));
    }
  }
  return stops[stops.length - 1][1];
}

/**
 * [opacity] faded in: 0 at zoom [from], rising to its own value over
 * FADE_ZOOMS (over the whole zoom when the result reads the feature, see the
 * header), and 0 for each feature until the zoom its [gate] names, an integer
 * data expression, full a zoom later. [quick] front-loads a fade that reads
 * the feature into the first half of its zoom (QUICK_FADE_BASE).
 *
 * Stops below `from` are dropped: nothing draws there. A step becomes an
 * interpolate that holds each value to a hair below the next step, so it still
 * steps. Returns the opacity unchanged when there is nothing to fade.
 */
export function fadeIn(opacity, { from = null, gate = null, quick = false } = {}) {
  if (from == null && gate == null) return opacity;
  const curve = readCurve(opacity);
  if (!curve) throw new Error(`fadeIn: cannot read ${JSON.stringify(opacity)}`);
  const composite = gate != null || [curve.value, ...curve.stops.map(([, v]) => v)].some(Array.isArray);
  if (composite && from != null && !Number.isInteger(from)) {
    throw new Error(`fadeIn: a fade that reads the feature has to start at an integer zoom, not ${from}`);
  }
  const width = composite ? 1 : FADE_ZOOMS;
  const lo = from ?? 0;

  const zooms = new Set();
  for (const [z] of curve.stops) {
    if (!Number.isFinite(z)) continue;
    zooms.add(z);
    if (curve.step) zooms.add(round(z - 0.001));
  }
  if (from != null) [from, from + width].forEach((z) => zooms.add(round(z)));
  if (gate != null) {
    // A stop at every integer a gate can fall on, and none between them:
    // between integers a composite curve is never evaluated.
    for (const z of [...zooms]) if (z > lo && z < GATE_MAX + 1 && !Number.isInteger(z)) zooms.delete(z);
    for (let z = Math.floor(lo); z <= GATE_MAX + 1; z++) zooms.add(z);
  }
  const sorted = [...zooms].filter((z) => z >= lo).sort((a, b) => a - b);

  const out = [];
  for (const z of sorted) {
    const ramp = from == null ? 1 : Math.min(1, Math.max(0, (z - from) / width));
    let v = scale(valueAt(curve, z), ramp);
    if (gate != null && z <= GATE_MAX && v !== 0) v = ["case", ["<", ["var", GATE_VAR], z], v, 0];
    out.push(z, v);
  }
  // One stop is a constant; interpolate needs two.
  if (out.length === 2) out.push(out[0] + 1, out[1]);
  const interp = composite && quick ? ["exponential", QUICK_FADE_BASE]
    : curve.step ? ["linear"] : curve.interp;
  const curveOut = ["interpolate", interp, ["zoom"], ...out];
  return gate != null ? ["let", GATE_VAR, gate, curveOut] : curveOut;
}

// ── Where a layer's things first draw ─────────────────────────────────────────

// The `zoom >= X` clauses of a filter, at its top or under an `all`. MapLibre
// evaluates a filter at the tile's integer zoom, so a feature passes from the
// first integer at or above X.
function filterAppears(filter) {
  if (!Array.isArray(filter)) return {};
  if (filter[0] === "all") {
    return filter.slice(1).map(filterAppears).reduce((a, b) => ({
      from: a.from ?? b.from, gate: a.gate ?? b.gate,
    }), {});
  }
  const [op, a, b] = filter;
  const x = op === ">=" && isZoom(a) ? b : op === "<=" && isZoom(b) ? a : undefined;
  if (x === undefined) return {};
  return typeof x === "number" ? { from: x } : { gate: ["ceil", x] };
}

// An output that draws nothing: "", or a `case` all of whose outputs are "".
function isHidden(o) {
  if (o === "") return true;
  if (!Array.isArray(o) || o[0] !== "case") return false;
  const outputs = [o[o.length - 1]];
  for (let i = 2; i < o.length - 1; i += 2) outputs.push(o[i]);
  return outputs.every(isHidden);
}

/**
 * Where a symbol's text or icon first shows, from its `text-field` or
 * `icon-image`: a zoom `step` whose early outputs are empty (from), and whose
 * outputs gate each feature on its grade (zoomGate.gateByMinZoom: a `case` on
 * `grade <= zoom + lead`), which shows a feature from ceil(grade - lead).
 */
function layoutAppears(expr) {
  if (!Array.isArray(expr) || expr[0] !== "step" || !isZoom(expr[1])) return {};
  const outs = [[-Infinity, expr[2]]];
  for (let i = 3; i < expr.length; i += 2) outs.push([expr[i], expr[i + 1]]);
  const first = outs.findIndex(([, o]) => !isHidden(o));
  if (first < 0) return {};
  const appears = first > 0 ? { from: outs[first][0] } : {};
  // The lead is read off a stop with a zoom of its own: the first output covers
  // everything below the first stop.
  const at = outs.findIndex(([, o], i) => i > 0 && Array.isArray(o) && o[0] === "case" && o[1]?.[0] === "<=");
  if (at > 0) {
    const [z, [, [, grade, k]]] = outs[at];
    const lead = round(k - z);
    appears.gate = ["ceil", lead ? ["-", grade, lead] : grade];
  }
  return appears;
}

/**
 * Every layer of [layers] with its opacity faded in (fadeIn), from where the
 * layer and each of its features first draw:
 *  • the layer: its minzoom, or its source's when that is higher, where the
 *    tiles begin; no fade from 0;
 *  • a feature: a zoom gate in the filter (`zoom >= label_z`), a gate in the
 *    symbol's text or icon (layoutAppears), or else its archive's (SOURCE_GATES).
 *
 * Left as they are: an opacity that reads feature-state (a hover or selection
 * glow, which must answer at once, and is 0 until then), and one that is 0 (a
 * hit layer, drawn only to be queried).
 */
export function withFades(layers, sources = {}) {
  return layers.map((layer) => {
    const props = (OPACITY_PROPS[layer.type] || []).filter((p) =>
      layer.type !== "symbol" || layer.layout?.[SYMBOL_PART[p]] !== undefined)
      .filter((p) => p !== "circle-stroke-opacity" || layer.paint?.["circle-stroke-width"] !== undefined);
    const { [APPEARS]: declared = {}, ...metadata } = layer.metadata || {};
    let out = layer.metadata?.[APPEARS]
      ? { ...layer, metadata }
      : layer;
    if (out.metadata && !Object.keys(out.metadata).length) {
      out = { ...out };
      delete out.metadata;
    }
    if (!props.length) return out;

    const sourceMin = sources[layer.source]?.minzoom ?? 0;
    const declaredMin = layer.minzoom ?? 0;
    const filtered = filterAppears(layer.filter);
    const sourceKey = `${layer.source}/${layer["source-layer"]}`;
    const sourceGate = SOURCE_GATES[sourceKey];
    const quick = QUICK_SOURCES.has(sourceKey);
    // A layer whose own minzoom is where it starts (no filter or label holds
    // it later) is whole there and fades in over the stretch before it, as
    // far down as its tiles go: the zoom buttons land on whole zooms, and a
    // layer at 0 exactly where + lands reads as missing. Symbols too: every
    // one is placed with collision, so one still faint takes its room a little
    // early, but only from labels stacked under it, which give way to it
    // anyway (see Symbol placement in ./index.js).
    const early = declared.from == null && declaredMin > sourceMin;
    const paint = { ...(layer.paint || {}) };
    let minzoom = layer.minzoom;
    let changed = false;
    for (const prop of props) {
      const cur = paint[prop];
      if (cur === 0 || reads(cur, "feature-state")) continue;
      const laid = layer.type === "symbol" ? layoutAppears(layer.layout[SYMBOL_PART[prop]]) : {};
      let gate = "gate" in declared ? declared.gate : (filtered.gate ?? laid.gate ?? sourceGate ?? null);
      if (!DATA_DRIVEN.has(prop)) gate = null;
      const curve = readCurve(cur);
      const composite = gate != null || (curve && [curve.value, ...curve.stops.map(([, v]) => v)].some(Array.isArray));
      const held = Math.max(filtered.from ?? 0, laid.from ?? 0);
      let from;
      if (declared.from != null) from = Math.max(declared.from, held);
      else if (early && held <= declaredMin) {
        from = composite ? Math.ceil(declaredMin) - 1 : round(declaredMin - FADE_ZOOMS);
        from = Math.max(from, sourceMin);
      } else from = Math.max(declaredMin, sourceMin, held);
      from = from || null;
      if (composite && from != null && !Number.isInteger(from)) {
        // See the header: started at the integer below, so it is 0 where it
        // switches on.
        from = Math.floor(from);
      }
      // A declared start is the layer's own business (its range is moved at
      // runtime); otherwise the layer has to be drawn from where it fades in.
      if (declared.from == null && from != null && minzoom > from) minzoom = from;
      const faded = fadeIn(cur, { from, gate, quick });
      if (faded !== cur) {
        paint[prop] = faded;
        changed = true;
      }
    }
    if (!changed) return out;
    const result = { ...out, paint };
    if (minzoom !== layer.minzoom) result.minzoom = minzoom;
    return result;
  });
}
