// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
import { COLORS } from "../palette";

// Public lands (National Forest / Wilderness / BLM / State / NP …), from the
// OSM landuse_builder's `landuse` layer. Default-on: it is the single source
// for public-land area names, which were removed from the always-on POI layer.
//
// The layer comes from two archives, and every layer here is built once for
// each (docs/public-lands-plan.md):
//   • the PACK (`publiclands`, master_publiclands; `pl_landuse` in the web
//     map's merged source): every public-land parcel of a region, unclipped,
//     z4-12, downloaded once for the whole region. Always drawn.
//   • the OVERLAY (`overlay`; `ov_landuse`): each downloaded area's own,
//     clipped to the area's ground. Drawn only where its region has no pack
//     installed; where it has one, the pack draws the same land without a
//     seam at the area's edge. A feature outside every region carries no
//     `region`, and is drawn.
// So each feature is drawn from one archive, chosen per feature by the region
// it was tagged with when it was built. A style cannot choose by place instead:
// MapLibre's `within` is false for every polygon, so one source's fills cannot
// be hidden where another's cover. (An overlay built before the region tags has
// none, and draws beside the pack until it is rebuilt; the OVERLAY_VERSION bump
// that brought the tags rebuilds every area.)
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

// Where each copy reads. On the web map mergeSources moves both into the one
// `tiles` source, prefixed `pl_` and `ov_` (style/index.js).
const PACK = { source: "publiclands", "source-layer": "landuse" };
const OVERLAY = { source: "overlay", "source-layer": "landuse" };
const IS_POLYGON = ["==", ["geometry-type"], "Polygon"];
const IS_POINT = ["==", ["geometry-type"], "Point"];
// The center label is the one Point per named area tagged `label`. The layer also
// carries `edge_label` sample points, which the boundary labels draw, the
// enclosing area's mirrored name among them (see buildPublicLandBoundaryLabels).
const IS_CENTER_LABEL = ["all", IS_POINT, ["==", ["get", "label"], 1]];

// A name shows from its `label_z`: the lowest zoom from which it keeps its place
// at every zoom above, ranked when the tiles are built (backend
// app.services.landuse_labels: a 120 px grid, its 3×3 neighbourhood, town names
// as blockers). A filter may read `zoom`, and MapLibre evaluates it at the
// tile's integer zoom, which is the zoom the ranks are made for: a name ranked
// for z9 shows from z9.0. With the ranks in the tiles, nothing ranks while the
// map moves, and no name ever costs a setFilter or a source write, either of
// which reloads tiles (docs/map-performance-audit.md, F1).
//
// A point without label_z is from an overlay built before the ranks were baked
// in. Unranked, its names show only from z11, the plan's fallback, until the
// overlay is rebuilt.
const UNRANKED_LABEL_Z = 11;
const FROM_LABEL_Z = [">=", ["zoom"], ["coalesce", ["get", "label_z"], UNRANKED_LABEL_Z]];

/**
 * The regions whose public-land pack is installed, from a /api/tiles/version
 * answer (`publiclands.regions`): sorted and without repeats, so one set of
 * regions always builds the same filter. The field is optional, and absent
 * means none: a server with no pack, or from before packs, leaves it out.
 */
export function packRegions(version) {
  const listed = version?.publiclands?.regions;
  if (!Array.isArray(listed)) return [];
  return [...new Set(listed.filter((r) => typeof r === "string"))].sort();
}

/** Whether two lists from packRegions name the same regions. */
export function samePackRegions(a, b) {
  return a.length === b.length && a.every((r, i) => r === b[i]);
}

// An overlay feature is drawn unless an installed pack draws its region. A
// feature outside every region has no `region`, and `has` answers for it
// first, so no engine is asked what `in` makes of a missing value (the phone's
// MapLibre Native reads these layers too).
function outsidePacks(regions) {
  return ["any", ["!", ["has", "region"]], ["!", ["in", ["get", "region"], ["literal", [...regions]]]]];
}

const andAlso = (filter, clause) => (filter[0] === "all" ? [...filter, clause] : ["all", filter, clause]);

// The layer for each archive: the pack's as given, the overlay's with the region
// clause last in its filter. Pack first, so where both draw (an overlay from
// before region tags) the overlay, built to z15 where the pack stops at z12,
// lies on top.
function perArchive(name, layer, regions) {
  return [
    { id: `publiclands_pack_${name}`, ...PACK, ...layer },
    { id: `publiclands_overlay_${name}`, ...OVERLAY, ...layer, filter: andAlso(layer.filter, outsidePacks(regions)) },
  ];
}

// Fill wash by management category (`cat`) — distinct hues, kept translucent so
// terrain/contours/trails read through and overlapping categories (a wilderness
// inside a forest) deepen rather than muddy. Exported for the legend's swatches.
const DEFAULT_FILL = "#9CC6A2";
export const FILL_BY_CAT = {
  park:       "#7FC2A0",   // National/State Park — fresh green
  forest:     "#9CCB7E",   // National Forest — leaf, yellow-green
  wilderness: "#3FA097",   // Wilderness — cooler teal-green (kept distinct from forest)
  federal:    "#8FC6A6",   // generic federal protected land — soft green
  blm:        "#E9C45F",   // BLM — signature public-land gold
  state:      "#BFD45F",   // state land — bright olive
  reserve:    "#5FBFB2",   // nature reserve — teal
  military:   "#D98E84",   // military — dusty red
  tribal:     "#E0A35C",   // tribal / reservation — sienna
};

// Deep, saturated shade of each category — the tonal ANCHOR the softer boundary
// band and the green label ink are both derived from (mixed back toward the
// fill), so the edge and the name still read as "this is <that land>" by hue
// without being the hard, inky survey line they used to be.
const DEFAULT_EDGE = "#1C5235";
const EDGE_BY_CAT = {
  park:       "#114B30",   // National Park / Monument — deep green
  forest:     "#2A4C16",   // National Forest — deep forest green
  wilderness: "#0B3F44",   // Wilderness — deep teal (distinct from forest's warm green)
  federal:    "#1C5235",   // generic federal protected land — deep green
  blm:        "#6E4E0B",   // BLM — dark amber (keeps the gold identity)
  state:      "#41500D",   // state land / state park — dark olive (was too light)
  reserve:    "#0F5249",   // nature reserve / open space — deep teal
  military:   "#5E241C",   // military — dark oxblood
  tribal:     "#5E380F",   // tribal / reservation — dark sienna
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
const LABEL_INK = mixByCat(0.3);

// Fill + boundary — placed low in the stack (above basemap landcover, below
// roads/trails) so it tints the terrain without burying the line network.
// Both fills come before both outlines, so neither archive's wash is laid over
// the other's boundary band.
//
// From z4, fading in over z4-4.6 together with the state names: the builder
// grades the largest areas (national forests, big wildernesses) down to z4
// (landuse_builder), so they read from the country view.
export function buildPublicLands({ regions = [] } = {}) {
  const fill = {
    type: "fill",
    minzoom: 4,
    filter: IS_POLYGON,
    paint: {
      "fill-color": FILL,
      // Hold a readable wash across the overview (you're reading extent, not
      // terrain), then from z8.5 fade well down so the relief/contours/trails
      // inside the public land read clearly once you've zoomed in to use them.
      "fill-opacity": ["interpolate", ["linear"], ["zoom"],
        4, 0, 4.6, 0.22, 8.5, 0.22, 11, 0.10, 15, 0.09],
    },
  };
  const outline = {
    type: "line",
    minzoom: 4,
    filter: IS_POLYGON,
    layout: { "line-join": "round", "line-cap": "round" },
    paint: {
      // GAIA reference: a soft, medium-tone, translucent band in the category
      // hue — a wider, gently-blurred highlighter along the edge, NOT a bold
      // dark survey stroke. The band colour is EDGE lifted toward the fill.
      "line-color": BAND,
      // Thinner below z6: the smallest areas drawn at z4-5 are about 10 px
      // square (the builder's grades 4 and 5), and a 1 px band rings them
      // heavily.
      "line-width": ["interpolate", ["linear"], ["zoom"], 4, 0.6, 6, 1.0, 11, 2.4, 14, 3.4],
      "line-opacity": ["interpolate", ["linear"], ["zoom"], 4, 0, 4.6, 0.65, 12, 0.85],
      // Gently soft margins — present and readable as a line, but never the hard
      // hairline of a survey stroke (GAIA's edge is soft but clearly a line).
      "line-blur": ["interpolate", ["linear"], ["zoom"], 6, 0.6, 14, 0.5],
    },
  };
  return [...perArchive("fill", fill, regions), ...perArchive("outline", outline, regions)];
}

// Area-name labels — one POINT per named area (geometry filter), placed with the
// other labels (after them so place/POI names win collisions). GAIA look: the
// name is a title-case, MEDIUM-GREEN (category-hued) label — same green as the
// along-line boundary tags below so the whole public-land system reads as one
// piece. This is the low/mid-zoom name (boundary tags only kick in at z12); it
// carries the area before you're close enough for the along-the-edge repeats.
//
// With collision disabled style-wide (withStablePlacement), density is owned by
// the baked rank (FROM_LABEL_Z above) — the min_zoom grade alone can't thin
// same-grade adjacent areas. From z4 with the wash, so a name ranked that low
// shows as soon as its area does.
export function buildPublicLandLabels({ regions = [] } = {}) {
  return perArchive("labels", {
    type: "symbol",
    minzoom: 4,
    filter: ["all", IS_CENTER_LABEL, FROM_LABEL_Z],
    layout: {
      "symbol-placement": "point",
      "text-field": ["coalesce", ["get", "name"], ["get", "land_type"]],
      "text-font": ["Noto Sans Regular"],
      // The area's main name, so a size up on the old 11→15.5 ramp (the
      // maintainer's brief): it starts at 11 at the country view and ends
      // clearly above the along-edge tags (13.5 at most) close in.
      "text-size": ["interpolate", ["linear"], ["zoom"], 4, 11, 7, 12.5, 11, 14.5, 14, 17],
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
      "text-halo-width": 2.0,
      "text-halo-blur": 0.4,
      "text-opacity": ["interpolate", ["linear"], ["zoom"], 4, 0, 4.6, 0.95],
    },
  }, regions);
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
export function buildPublicLandBoundaryLabels({ regions = [] } = {}) {
  return perArchive("boundary_labels", {
    type: "symbol",
    // Collision-placed, unlike the other point labels (see COLLIDE in
    // style/index.js): an area's name repeats round its whole edge, and with
    // nothing culling the repeats a small park in a city printed its name
    // half a dozen times over itself, its neighbours and the streets.
    metadata: { "tracks:collide": true },
    // Kick in a half-step later so the boundary spans enough screen pixels for
    // the name to sit cleanly inside rather than crowding the edge. Below this
    // the always-inside centered label (publiclands_*_labels) carries the name.
    minzoom: 12.5,
    filter: ["all", IS_POINT, ["==", ["get", "edge_label"], 1]],
    layout: {
      "text-field": ["coalesce", ["get", "name"], ["get", "land_type"]],
      "text-font": ["Noto Sans Regular"],
      // A hair smaller than before so the along-edge tags are quieter than the
      // centered area name and less prone to overshooting the boundary.
      "text-size": ["interpolate", ["linear"], ["zoom"], 8, 11, 16, 13.5],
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
  }, regions);
}

/**
 * The overlay's public-land layers' filters for [regions] (packRegions), by
 * layer id: what buildStyle writes for the same regions, built by the same
 * code, so a map made before the regions were known, or one whose regions have
 * changed, is brought to them by a setFilter that leaves it exactly as a fresh
 * style would be (regionDownloadUtils, applyPackRegions). The pack's layers
 * have no region clause and are never refiltered.
 */
export function overlayPublicLandFilters(regions) {
  const layers = [
    ...buildPublicLands({ regions }),
    ...buildPublicLandLabels({ regions }),
    ...buildPublicLandBoundaryLabels({ regions }),
  ];
  return Object.fromEntries(layers.filter((l) => l.source === OVERLAY.source).map((l) => [l.id, l.filter]));
}
