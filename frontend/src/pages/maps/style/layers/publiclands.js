// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
import { COLORS } from "../palette";
import { APPEARS } from "../fade";

// Public lands (National Forest / Wilderness / BLM / State / NP …), from the
// OSM landuse_builder's `landuse` layer. Default-on: it is the single source
// for public-land area names, which were removed from the always-on POI layer.
//
// The layer comes from one archive: the public-land PACK (`publiclands`,
// master_publiclands; `pl_landuse` in the web map's merged source), which holds
// every public-land parcel of a region, unclipped, z4-12, downloaded once for
// the whole region (docs/public-lands-plan.md). The downloaded areas' overlays
// carried their own clipped copy once, drawn beside the pack where its region
// had none; that copy is gone, and with it the per-region filter that chose
// between the two.
//
// The builder emits, per managed area:
//   • a DISSOLVED (Multi)Polygon  → one category-tinted wash + one solid boundary
//   • a single POINT (named areas only) → exactly one label, anchored in the
//     area's largest part (so a scattered forest/BLM holding isn't labelled once
//     per parcel). Unnamed areas get the colour but no label.
// Layers split on geometry type: fill/outline filter Polygon, labels filter Point.
//
// Cartography (GAIA Topo reference): a soft category-hued wash under a gentle,
// translucent boundary BAND (not a hard survey line), with the area name printed
// in a medium, clearly-green category ink — title-case, repeated ALONG the edge
// on both sides. Category identity still comes from COLOUR (BLM gold vs forest
// green vs wilderness teal) so you read the land without a legend, but the edge
// and text are lifted toward the fill so the whole thing reads soft and green
// like GAIA rather than as bold, inky, letter-spaced quad-sheet lettering.

// On the web map mergeSources moves it into the one `tiles` source, prefixed
// `pl_` (style/index.js).
const PACK = { source: "publiclands", "source-layer": "landuse" };
const IS_POLYGON = ["==", ["geometry-type"], "Polygon"];
const IS_POINT = ["==", ["geometry-type"], "Point"];
// The edges are their own lines (landuse_builder._boundary_lines), drawn only
// where one kind of land ends, not each polygon's outline with all its seams.
const IS_LINE = ["==", ["geometry-type"], "LineString"];
// The center label is the one Point per named area tagged `label`. The layer also
// carries `edge_label` sample points, which the boundary labels draw, the
// enclosing area's mirrored name among them (see buildPublicLandBoundaryLabels).
const IS_CENTER_LABEL = ["all", IS_POINT, ["==", ["get", "label"], 1]];

// A name shows from its `label_z`: the lowest zoom from which it keeps its place
// at every zoom above, ranked when the tiles are built (backend
// app.services.landuse_labels: a 120 px grid, its 3×3 neighbourhood, town names
// as blockers). A filter may read `zoom`, and MapLibre evaluates it at the
// tile's integer zoom, which is the zoom the ranks are made for: a name ranked
// for z9 is whole from z9.0. It is admitted a zoom sooner, where the tiles
// already carry it (backend tippecanoe_writer.FADE_LEAD), and fades in over
// that zoom (style/fade.js reads the start from this filter), so a press of +
// that lands on z9 finds it there. With the ranks in the tiles, nothing ranks while the
// map moves, and no name ever costs a setFilter or a source write, either of
// which reloads tiles (docs/map-performance-audit.md, F1).
//
// A point without label_z is from a pack built before the ranks were baked in.
// Unranked, its names show only from z11, the plan's fallback.
const UNRANKED_LABEL_Z = 11;
const FROM_LABEL_Z = [">=", ["zoom"], ["-", ["coalesce", ["get", "label_z"], UNRANKED_LABEL_Z], 1]];

// Each layer's id is `publiclands_pack_<name>`: the phone's layer groups
// (LayerGroups.kt) and the web's toggles (useLayerToggles) name them so.
function packLayer(name, layer) {
  return { id: `publiclands_pack_${name}`, ...PACK, ...layer };
}

// Fill wash by management category (`cat`), kept translucent so terrain,
// contours and trails read through. A reference map's palette (2026-12-19):
// forests a light leaf green, and a wilderness, which nearly always lies in a
// forest or park, a greyer, deeper green in the same family, so laid over the
// forest it reads as a darker patch of the same land rather than a second
// colour mixed in. Parks grey-green, BLM pale gold, state land blue, tribal
// land rose. Exported for the legend's swatches.
const DEFAULT_FILL = "#9CC6A2";
export const FILL_BY_CAT = {
  park:       "#6F9A86",   // National/State Park — grey-green
  forest:     "#8CC77A",   // National Forest — light leaf green
  wilderness: "#4E7A5E",   // Wilderness — greyer, deeper green over its forest
  federal:    "#8FC6A6",   // generic federal protected land — soft green
  blm:        "#EBCB6B",   // BLM — pale public-land gold
  state:      "#7FA8D6",   // state land — blue, apart from the federal greens
  reserve:    "#6FBFA6",   // nature reserve — green-teal
  military:   "#D98E84",   // military — dusty red
  tribal:     "#D9A3A0",   // tribal / reservation — rose
};

// Deep, saturated shade of each category — the tonal ANCHOR the softer boundary
// band and the green label ink are both derived from (mixed back toward the
// fill), so the edge and the name still read as "this is <that land>" by hue
// without being the hard, inky survey line they used to be.
const DEFAULT_EDGE = "#1C5235";
const EDGE_BY_CAT = {
  park:       "#21443A",   // National Park / Monument — deep grey-green
  forest:     "#2A4C16",   // National Forest — deep forest green
  wilderness: "#1E3A2A",   // Wilderness — deep grey-green
  federal:    "#1C5235",   // generic federal protected land — deep green
  blm:        "#6E4E0B",   // BLM — dark amber (keeps the gold identity)
  state:      "#1F4170",   // state land / state park — deep blue
  reserve:    "#0F5249",   // nature reserve / open space — deep teal
  military:   "#5E241C",   // military — dark oxblood
  tribal:     "#6B2F2B",   // tribal / reservation — deep rose
};

function mixHex(a, b, t) {
  const pa = parseInt(a.slice(1), 16), pb = parseInt(b.slice(1), 16);
  const lerp = (shift) => {
    const av = (pa >> shift) & 255, bv = (pb >> shift) & 255;
    return Math.round(av + (bv - av) * t);
  };
  return `#${[lerp(16), lerp(8), lerp(0)].map((v) => v.toString(16).padStart(2, "0")).join("")}`;
}

function matchByCat(byCat, fallback) {
  return ["match", ["get", "cat"], ...Object.entries(byCat).flat(), fallback];
}

// Derive a per-category colour by mixing the deep EDGE anchor back toward its
// own FILL wash — small t = still dark/inky, larger t = softer/lighter/greener.
function mixByCat(t) {
  return matchByCat(
    Object.fromEntries(Object.keys(FILL_BY_CAT).map(
      (cat) => [cat, mixHex(EDGE_BY_CAT[cat], FILL_BY_CAT[cat], t)])),
    mixHex(DEFAULT_EDGE, DEFAULT_FILL, t),
  );
}

const FILL = matchByCat(FILL_BY_CAT, DEFAULT_FILL);

// GAIA-style cartography (reference screenshot):
//   • The boundary is NOT a hard dark stroke but a SOFT, translucent, medium-
//     tone band in the category hue — EDGE lifted 40% of the way to the fill
//     (0.4), a little short of halfway so the band holds a little more contrast
//     against its own wash ("not by a lot", the maintainer's brief), and reads
//     as a gentle highlighter along the edge, blurred at the margins.
//   • The name is the hero: a clearly-GREEN (category-hued) MID-tone ink, drawn
//     title-case ALONG the line on both sides — EDGE lifted ~0.3 toward the
//     fill so it's unmistakably green (not near-black) yet still holds a halo'd
//     contrast over terrain. Both the center label and the along-line boundary
//     tags share this one ink so the whole system reads as one GAIA-like green.
const BAND = mixByCat(0.4);
const LABEL_INK = mixByCat(0.05);

// Fill + boundary — placed low in the stack (above basemap landcover and the
// hillshade, below roads/trails) so it tints the terrain without burying the
// line network. The fill comes before the outline, so the wash is never laid over the band.
//
// From z4, together with the state names: the builder grades the largest areas
// (national forests, big wildernesses) down to z4 (landuse_builder), so they
// read from the country view. Each area fades in over the zoom after the one
// its tiles first carry it at (style/fade.js).
//
// The look changes with the zoom, smoothly, in two regimes:
//  • Close in (z14 and above) the GAIA look: a faint wash, so the relief,
//    contours and trails inside the land read, under a soft, translucent band
//    in the category hue.
//  • Far out (z4-8) the land is a shape to recognise, a few pixels across, and
//    the close-in look all but vanishes there. So the wash is stronger, and the
//    edge is a thinner line in the category's deep shade that outlines the shape.
// Between them every property eases from one to the other, done by z14.
//
// ── Tuning ──────────────────────────────────────────────────────────────────
// Every number of that look is here, as zoom → value. Edit one, save, and the
// dev map reloads with it; `npm run build:map-style` (in frontend/) carries it
// to the phone's map_style.json; on a host Node older than 24, run
// `node scripts/build-map-style.mjs <out>` in the frontend container and copy
// the three files it writes into backend/app/static.
//
// Retuned 2026-12-19 after a region of overlapping forests, wildernesses and
// parcels read as a tangle of dark lines: far out the land is told by its
// colour alone, as on a reference map, and edges come in from z8.5, thin and
// soft, widening into the band close in.
export const PUBLIC_LAND_LOOK = {
  // Fill opacity of the category wash. 0 at z4: it fades in from there. At
  // most ~0.3, or it flattens the relief under it (MapStyle.test.js). Stronger
  // far out, where it carries the land with no edge to help.
  wash:        { 4: 0, 4.6: 0.3, 7: 0.28, 9: 0.2, 11: 0.1, 13: 0.03, 14: 0.01, 15: 0.001 },
  // How far the edge colour is lifted from the category's deep shade toward
  // its wash: 0 is the deep shade itself, 0.4 the soft close-in band.
  edgeLift:    { 4: 0.2, 9: 0.25, 14: 0.4 },
  // Edge width in px.
  edgeWidth:   { 4: 0.8, 9: 1, 11: 1.8, 14: 5 },
  // Edge opacity: none far out, where every edge was clutter; in from z8.5.
  edgeOpacity: { 4: 0, 8.5: 0, 10: 0.7, 12: 0.85 },
  // Edge blur in px: crisp far out, the GAIA softness close in.
  edgeBlur:    { 4: 0.5, 8: 0.55, 10: 0.6, 14: 0.8 },
  // A seam (two areas of one kind meeting, backend landuse_builder._seam_lines)
  // is the edge drawn thinner and fainter: it tells the areas apart without
  // reading as a change of land.
  seamWidth:   0.4,
  seamOpacity: 0.5,
  // The area name's text size, at the centre of the area: small, as a
  // reference map's are. Text alone: the maintainer chose no icon beside it.
  labelSize:   { 4: 11, 7: 11.5, 11: 13, 14: 15 },
  // The name repeated along the edge, from z12.5.
  edgeLabelSize: { 8: 12, 16: 14.5 },
};

// A zoom → value table as a linear zoom curve. Sorted, because an object lists
// its integer keys first: {4, 4.6, 7} comes back as 4, 7, 4.6, which MapLibre
// refuses as stops out of order.
function byZoom(table, value = (v) => v) {
  const stops = Object.entries(table).map(([z, v]) => [Number(z), v]).sort((a, b) => a[0] - b[0]);
  return ["interpolate", ["linear"], ["zoom"], ...stops.flatMap(([z, v]) => [z, value(v)])];
}

const WASH = byZoom(PUBLIC_LAND_LOOK.wash);
const EDGE_INK = byZoom(PUBLIC_LAND_LOOK.edgeLift, mixByCat);
const IS_SEAM = ["==", ["get", "seam"], 1];
const EDGE_WIDTH = byZoom(PUBLIC_LAND_LOOK.edgeWidth,
  (v) => ["case", IS_SEAM, v * PUBLIC_LAND_LOOK.seamWidth, v]);
const EDGE_OPACITY = byZoom(PUBLIC_LAND_LOOK.edgeOpacity,
  (v) => ["case", IS_SEAM, v * PUBLIC_LAND_LOOK.seamOpacity, v]);
const EDGE_BLUR = byZoom(PUBLIC_LAND_LOOK.edgeBlur);

export function buildPublicLands() {
  return [
    packLayer("fill", {
      type: "fill",
      minzoom: 4,
      filter: IS_POLYGON,
      paint: { "fill-color": FILL, "fill-opacity": WASH },
    }),
    packLayer("outline", {
      type: "line",
      minzoom: 8,
      filter: IS_LINE,
      layout: { "line-join": "round", "line-cap": "round" },
      paint: {
        "line-color": EDGE_INK,
        "line-width": EDGE_WIDTH,
        "line-opacity": EDGE_OPACITY,
        "line-blur": EDGE_BLUR,
      },
    }),
  ];
}

// Area-name labels — one POINT per named area (geometry filter), stacked between
// the lesser labels and the leading ones (see Symbol placement in ../index.js). GAIA look: the
// name is a title-case, MEDIUM-GREEN (category-hued) label — same green as the
// along-line boundary tags below so the whole public-land system reads as one
// piece. This is the low/mid-zoom name (boundary tags only kick in at z12); it
// carries the area before you're close enough for the along-the-edge repeats.
//
// Density is owned by the baked rank (FROM_LABEL_Z above) — the min_zoom grade
// alone can't thin same-grade adjacent areas; collision only settles a clash
// with another kind of label. From z4 with the wash, so a name ranked that low
// shows as soon as its area does.
export function buildPublicLandLabels() {
  return [packLayer("labels", {
    type: "symbol",
    minzoom: 4,
    filter: ["all", IS_CENTER_LABEL, FROM_LABEL_Z],
    layout: {
      "symbol-placement": "point",
      "text-field": ["coalesce", ["get", "name"], ["get", "land_type"]],
      "text-font": ["Noto Sans Regular"],
      // The area's main name, clearly above the along-edge tags close in
      // (PUBLIC_LAND_LOOK.labelSize).
      "text-size": byZoom(PUBLIC_LAND_LOOK.labelSize),
      // GAIA prints the name in title case (as-tagged), not the old upright
      // letter-spaced caps — a hair of tracking keeps it airy without shouting.
      "text-letter-spacing": 0.02,
      "text-max-width": 8,
      "text-padding": 6,
      // Lower min_zoom = bigger/more important area = wins collisions.
      "symbol-sort-key": ["get", "min_zoom"],
    },
    paint: {
      "text-color": LABEL_INK,
      "text-halo-color": COLORS.background,
      "text-halo-width": 1.6,
      "text-halo-blur": 0.4,
      "text-opacity": ["interpolate", ["linear"], ["zoom"], 4, 0, 4.6, 0.95],
    },
  })];
}

// Boundary labels: the area name repeated periodically ALONG its own edge — the
// classic quad-sheet "whose land this is right at the line" convention, curving
// with the boundary so it's obvious which line each name belongs to.

// Boundary labels from the baked sample POINTS (landuse_builder dissolve_groups),
// ONE layer that draws the whole GAIA duet: each area's own name on the INSIDE of
// its border (self, inward `side`) AND, for a nested area, its enclosing area's
// name mirrored to the OUTSIDE (host, outward `side` + `boundary_host`). The baked
// `side` already resolves inward-vs-outward per sample, so a single offset
// expression places each correctly — a Wilderness reads "Glacier Peak Wilderness"
// inside and "Okanogan-Wenatchee National Forest" outside, across the same line.
//
// Rotated to each sample's baked bearing rather than curved along the line: the
// host mirror can't come from line-placement (the enclosing forest's ring isn't
// AT the child's border — it's a separate, far-away polygon), and with big
// forests present, line-placing every polygon's own ring both fights the nested
// name for the shared edge and litters the rectangular region-clip edges. Curving
// would need the backend to emit the boundary as line segments tagged self/host.
// Self and host share the SAME anchor (host is baked on the child's ring at the
// self sample points), so they'd stack and collide — one gets culled, and it's
// always the enclosing forest's HOST name that loses, leaving nested wildernesses
// with no outside label. A wider push (each name well clear of the line, hence
// well clear of its opposite twin) + tiny padding lets BOTH survive.
// Asymmetric perpendicular offsets: an area's OWN name (self, inward) is pushed
// firmly INSIDE its boundary so it reads as clearly belonging to that land rather
// than straddling/overshooting the line (the "labels extend beyond the area"
// problem). The mirrored enclosing name (host, outward) only needs to clear the
// line, so it sits closer — which also keeps the self/host pair from stacking.
const SELF_OFFSET_EMS = 1.95;
const HOST_OFFSET_EMS = 1.2;
export function buildPublicLandBoundaryLabels() {
  return [packLayer("boundary_labels", {
    type: "symbol",
    // At the bottom of the labels (see Symbol placement in style/index.js):
    // an area's name repeats round its whole edge, and placed before the
    // other names a small park in a city printed its name half a dozen times
    // over itself, its neighbours and the streets.
    // No per-feature fade: an edge sample carries its area's grade, not the
    // zoom it is emitted from, and every one is in the tiles well before the
    // layer starts. The layer itself fades in from its minzoom.
    metadata: { [APPEARS]: { gate: null } },
    // Kick in a half-step later so the boundary spans enough screen pixels for
    // the name to sit cleanly inside rather than crowding the edge. Below this
    // the always-inside centered label (publiclands_*_labels) carries the name.
    minzoom: 12.5,
    filter: ["all", IS_POINT, ["==", ["get", "edge_label"], 1]],
    layout: {
      "text-field": ["coalesce", ["get", "name"], ["get", "land_type"]],
      "text-font": ["Noto Sans Regular"],
      // Quieter than the centered area name, and less prone to overshooting
      // the boundary (PUBLIC_LAND_LOOK.edgeLabelSize).
      "text-size": byZoom(PUBLIC_LAND_LOOK.edgeLabelSize),
      "text-letter-spacing": 0.01,
      // Baked `side`: self=inward, host=outward. Self is pushed well inside;
      // host clears the line just enough to print outside.
      "text-offset": ["case", ["==", ["get", "side"], 1],
                      ["literal", [0, -SELF_OFFSET_EMS]],
                      ["literal", [0, HOST_OFFSET_EMS]]],
      // Bearing precomputed per sample (already flipped to never render upside
      // down — see _bearing_for_text); "map" locks it to the line's direction.
      "text-rotate": ["get", "bearing"],
      "text-rotation-alignment": "map",
      "text-pitch-alignment": "map",
      // Thins the dense along-edge repeats by ~a third: consecutive same-side
      // labels sit close along the ring, so a wider collision box drops every
      // few. The self/host pair are separated PERPENDICULAR to the line by
      // ~3em (SELF+HOST offsets), well clear of this padding, so the outside
      // host mirror still survives.
      "text-padding": 5,
      "text-optional": true,
      "text-allow-overlap": false,
      "text-ignore-placement": false,
      // Bigger/more important areas (lower min_zoom) win collisions.
      "symbol-sort-key": ["get", "min_zoom"],
    },
    paint: {
      // Same medium-green category ink as the center label, so the name reads
      // identically whether centered or running along the edge (GAIA look).
      "text-color": LABEL_INK,
      "text-halo-color": COLORS.background,
      "text-halo-width": 1.8,
      "text-opacity": ["interpolate", ["linear"], ["zoom"], 12.5, 0, 13.1, 0.95],
    },
  })];
}
