// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// Label layers for the self-hosted map style. buildLabels() returns the
// MapLibre symbol-layer definitions (POI / place / water / contour text) plus
// the shared label expressions used across them — notably NAME_OR_KIND, which
// falls back to a friendly per-kind label when an OSM feature has no `name`.
// Colours come from ../palette so text stays in sync with the rest of the style;
// the kind→label map mirrors backend routes/poi.py `_kind_label`.
import { COLORS } from "../palette";
import { gateByMinZoom } from "../zoomGate";
import { APPEARS } from "../fade";

// A route's shield kind from its network ("US:I", "US:US", "US:CA",
// "US:CA:Business", …), as the sprite names them (road_shields.py).
const SHIELD_NET = ["coalesce", ["get", "network"], ""];
const SHIELD_KIND = ["case",
  // Exact: the server keeps only a route's own network in the US (backend
  // shield_points._signed), never a business loop's `US:I:Business:Loop`.
  ["==", SHIELD_NET, "US:I"], "interstate",
  ["==", SHIELD_NET, "US:US"], "us",
  ["==", ["slice", SHIELD_NET, 0, 3], "US:"], "state",
  "other"];
const SHIELD_LEN = ["length", ["to-string", ["get", "shield_text"]]];

// Friendly fallback label per kind, so a POI icon carries text even when OSM
// has no `name` (a bare shaft reads "Mine Shaft", etc.). Mirrors backend
// routes/poi.py `_kind_label`, which the point card and search still use.
//
// Trailheads and viewpoints are left out on purpose: their icons already say
// what they are, and an unnamed one labelled "Trailhead" or "Viewpoint" crowded
// out the names of the ones that have them (about half of all viewpoints have
// none). Unnamed, they draw the icon alone.
const KIND_LABELS = {
  peak: "Peak", camp_site: "Campground", campground: "Campground",
  spring: "Spring", hot_spring: "Hot Spring", well: "Well",
  drinking_water: "Drinking Water", mine: "Mine", mine_shaft: "Mine Shaft",
  quarry: "Quarry", cave: "Cave", falls: "Falls",
  ranger_station: "Ranger Station",
  picnic_site: "Picnic Area", shelter: "Shelter", wilderness_hut: "Hut",
  alpine_hut: "Alpine Hut", information: "Information", boat_ramp: "Boat Ramp",
  winter_rec: "Winter Recreation", monument: "Monument", tower: "Tower",
  substation: "Substation", power_plant: "Power Plant",
  gaging_station: "Gaging Station", pumping_plant: "Pumping Plant",
  tank: "Tank", aerodrome: "Airport", school: "School",
  place_of_worship: "Church", cemetery: "Cemetery", hospital: "Hospital",
  fuel: "Fuel", parking: "Parking", toilets: "Restroom",
  nature_reserve: "Nature Reserve", protected_area: "Protected Area",
  gap: "Gap", arroyo: "Arroyo", rapids: "Rapids", island: "Island",
  canal: "Canal", range: "Range",
};

// MapLibre expression: the feature's name, or its kind's friendly label if blank.
const KIND_LABEL_MATCH = ["match", ["get", "kind"],
  ...Object.entries(KIND_LABELS).flat(), ""];
const NAME_OR_KIND = ["case",
  ["all", ["has", "name"], ["!=", ["get", "name"], ""]], ["get", "name"],
  KIND_LABEL_MATCH,
];

// ── Importance-scaled sizing ──────────────────────────────────────────────────
// Scale a label/icon size by BOTH zoom and a per-feature importance property
// (population_rank for places, min_zoom for POIs) so major places read large and
// minor ones small. MapLibre forbids nesting a `["zoom"]` expression inside
// arithmetic, so we can't just multiply two ramps — instead we build a top-level
// zoom interpolate whose VALUE at each zoom stop is itself a data-driven
// interpolate (base × importance-multiplier baked into the stops).
//   zoomStops: [[zoom, baseSize], …]   dataStops: [[propValue, multiplier], …]
function sizeByZoomAnd(prop, def, zoomStops, dataStops) {
  const zi = ["interpolate", ["linear"], ["zoom"]];
  for (const [z, base] of zoomStops) {
    const di = ["interpolate", ["linear"], ["coalesce", ["get", prop], def]];
    for (const [v, mul] of dataStops) di.push(v, Math.round(base * mul * 100) / 100);
    zi.push(z, di);
  }
  return zi;
}

const WATER_NAME = ["coalesce", ["get", "name:en"], ["get", "name"]];
// Water bodies the POI index holds (from GNIS); drawn as water names, not POIs.
// Wells and drinking water show at the zoom their icon wins in the server's
// ranking grid (`icon_zoom`, backend poi_tiles.rank), as poi_db_icons does,
// but by z15 whatever the ranking said: the grid can leave a fountain beside
// a more important point unshown for good, and these still must not be lost.
const WATER_RANK = ["min", ["coalesce", ["get", "icon_zoom"], 5], 15];
const IS_SPRING = ["==", ["get", "kind"], "spring"];

// A zoom step for poi_water_icons' icon and name: a spring's from the layer's
// first zoom, a well's or drinking water's from WATER_RANK. Not
// gateByMinZoom, whose hidden output cannot differ by kind; the layer
// declares the same gate to the fades (APPEARS) for the same reason.
function springOrRanked(valueAt, from = 10, to = 16) {
  const at = (z) => ["case", ["any", IS_SPRING, ["<=", WATER_RANK, z]], valueAt(z), ""];
  const step = ["step", ["zoom"], at(from)];
  for (let z = from + 1; z <= to; z++) step.push(z, at(z));
  return step;
}

// `water` is a lake or reservoir in the area's own OSM extract. Drawn among
// the POIs, in POI ink, it printed a second copy of the name the basemap
// already gives the lake in water lettering.
const WATER_POI_KINDS = ["lake", "reservoir", "water", "bay", "sea", "strait", "gulf"];

// Green spaces named from the basemap's own points (labels_parks). Not nature
// reserves: inside downloaded areas those are named by the public-lands layer,
// once per area, and a second name would sit beside it.
const PARK_LABEL_KINDS = ["park", "garden", "golf_course", "dog_park", "recreation_ground", "village_green"];
const PARK_FILTER = ["all", ["in", ["get", "kind"], ["literal", PARK_LABEL_KINDS]], ["has", "name"]];

/**
 * The lower-priority point labels and the street names, lowest first: MapLibre
 * places the top layer first, so each of these goes round the ones stacked
 * over it (see Symbol placement in ../index.js). The public-land names go over
 * these, and buildLeadingLabels over those.
 */
export function buildLabels() {
  return [
    // Street names: residential, unclassified and living streets from z14,
    // where the basemap first carries their names (its z13 tiles drop them),
    // and named service roads (alleys, a park's access road) from z16, where
    // there is room for them beside the streets they leave. Without this layer
    // a town's grid of streets had no names at all: only the through roads
    // above were labelled.
    {
      id: "labels_roads_minor",
      source: "basemap",
      "source-layer": "roads",
      type: "symbol",
      minzoom: 14,
      filter: ["all",
        ["==", ["get", "kind"], "minor_road"],
        ["has", "name"],
        ["any",
          ["!=", ["get", "kind_detail"], "service"],
          [">=", ["zoom"], 16]]],
      layout: {
        "text-field": ["get", "name"],
        "text-font": ["Noto Sans Regular"],
        "text-size": ["interpolate", ["linear"], ["zoom"], 14, 9.5, 17, 11.5],
        "symbol-placement": "line",
      },
      paint: {
        "text-color": COLORS.labels.road,
        "text-halo-color": COLORS.background,
        "text-halo-width": 2,
        "text-opacity": ["interpolate", ["linear"], ["zoom"], 14, 0, 14.25, 1],
      },
    },
    {
      id: "labels_roads_major",
      source: "basemap",
      "source-layer": "roads",
      type: "symbol",
      minzoom: 12,
      filter: ["in", ["get", "kind"], ["literal", ["highway", "major_road"]]],
      layout: {
        "text-field": ["get", "name"],
        "text-font": ["Noto Sans Regular"],
        "text-size": 10,
        "symbol-placement": "line",
      },
      paint: {
        "text-color": COLORS.labels.road,
        "text-halo-color": COLORS.background,
        "text-halo-width": 2,
        // Fade road labels in over a quarter zoom (12 → 12.25) like the road lines.
        "text-opacity": ["interpolate", ["linear"], ["zoom"], 12, 0, 12.25, 1],
      },
    },
    // USGS names for lakes the basemap leaves unlabelled (OSM has no label
    // point for Coeur d'Alene Lake, for one). GNIS names every pond, so these
    // go under the basemap's own lake names: where both name one lake in about
    // the same place, the basemap's is placed first and this copy is culled.
    {
      id: "labels_water_gnis",
      source: "pois",
      "source-layer": "pois",
      type: "symbol",
      minzoom: 11,
      filter: ["in", ["get", "kind"], ["literal", WATER_POI_KINDS]],
      layout: {
        "text-field": ["get", "name"],
        "text-font": ["Noto Sans Italic"],
        "text-size": ["interpolate", ["linear"], ["zoom"], 11, 11, 15, 13],
        "text-max-width": 7,
        "text-padding": 6,
      },
      paint: {
        "text-color": COLORS.labels.water,
        "text-halo-color": COLORS.background,
        "text-halo-width": 1.2,
      },
    },
    {
      id: "labels_water_lakes",
      source: "basemap",
      "source-layer": "water",
      type: "symbol",
      minzoom: 4,
      filter: ["all", ["==", ["geometry-type"], "Point"],
        ["any",
          ["in", ["get", "kind"], ["literal", ["lake", "reservoir"]]],
          ["all", ["==", ["get", "kind"], "water"],
            ["in", ["get", "kind_detail"], ["literal", ["lake", "reservoir", "basin", "lagoon"]]]]]],
      layout: {
        "text-field": WATER_NAME,
        "text-font": ["Noto Sans Italic"],
        // Bigger lakes have earlier label points (min_zoom), so size follows.
        "text-size": ["interpolate", ["linear"], ["zoom"], 5, 10, 10, 12, 14, 14],
        "text-max-width": 7,
      },
      paint: {
        "text-color": COLORS.labels.water,
        "text-halo-color": COLORS.background,
        "text-halo-width": 1.2,
      },
    },
    {
      id: "labels_water_seas",
      source: "basemap",
      "source-layer": "water",
      type: "symbol",
      minzoom: 2,
      filter: ["all", ["==", ["geometry-type"], "Point"],
        ["in", ["get", "kind"], ["literal", ["sea", "bay", "strait", "gulf"]]]],
      layout: {
        "text-field": WATER_NAME,
        "text-font": ["Noto Sans Italic"],
        "text-size": ["interpolate", ["linear"], ["zoom"], 2, 10, 8, 15],
        "text-letter-spacing": 0.1,
        "text-max-width": 8,
        "symbol-placement": "point",
      },
      paint: {
        "text-color": COLORS.labels.water,
        "text-halo-color": COLORS.background,
        "text-halo-width": 1,
      },
    },
    // ── Water names ─────────────────────────────────────────────────────────
    // From the basemap's own label points, which Protomaps puts in the `water`
    // layer (not `places`, where these used to look, finding nothing): oceans
    // carry only `name:en`; seas, gulfs and bays `kind` sea/bay; named lakes
    // and reservoirs are points with `kind` "water" and a `kind_detail` — the
    // lake *polygons* have no names at all, which is why no lake was ever
    // labelled. English first, so the Gulf of Mexico is not "Golfo de México".
    // These are in the planet basemap downloaded at setup (and a phone's world
    // pack), so they show everywhere, not only in downloaded areas.
    {
      id: "labels_water_ocean",
      source: "basemap",
      "source-layer": "water",
      type: "symbol",
      minzoom: 0,
      filter: ["all", ["==", ["geometry-type"], "Point"], ["==", ["get", "kind"], "ocean"]],
      layout: {
        "text-field": WATER_NAME,
        "text-font": ["Noto Sans Italic"],
        "text-size": ["interpolate", ["linear"], ["zoom"], 1, 11, 6, 18],
        "text-letter-spacing": 0.2,
        "text-max-width": 8,
        "symbol-placement": "point",
      },
      paint: {
        "text-color": COLORS.labels.water,
        "text-halo-color": COLORS.background,
        "text-halo-width": 1,
      },
    },
    // POI icons and labels from poi_search DB (rendered via usePoiFeatures GeoJSON source).
    // Uses USGS quad-sheet style: raw symbol icons with name/elevation labels below.
    {
      id: "poi_db_icons",
      source: "pois",
      "source-layer": "pois",
      type: "symbol",
      // The grid ranking (poi_tiles) thins these against each other, but it
      // knows nothing of the basemap's park names, so a park's shelter or
      // picnic site printed over the park's own name. Stacked under
      // labels_parks, a clashing icon gives way to the park; text-optional
      // keeps the icon when only its name has no room.
      // Exclude place-label kinds — they are already rendered by the basemap's
      // labels_place_locality/labels_place_county layers with correct coordinates.
      // Showing them here would produce duplicate labels at wrong positions.
      // Water sources (spring/well/drinking_water) are excluded too — they get a
      // dedicated always-on-top layer (poi_water_icons) so hikers never lose them
      // to icon-collision in dense areas.
      // Public-land AREA kinds (National Forest=forest, Wilderness/State Park=
      // nature_reserve, protected_area, national_park) are excluded — they now show
      // ONLY via the default-on Public Lands layer (one clean dissolved label per
      // area), so they don't linger as POI labels when Public Lands is toggled off.
      // `park` (small leisure parks) and `information` kiosks stay as real POIs.
      // `trailhead` is excluded here too — it gets a dedicated always-on-top
      // layer (poi_trailhead_icons) so trailheads are never culled by icon
      // collision, the same treatment water sources get.
      filter: ["!", ["in", ["get", "kind"], ["literal", [
        "locality", "neighbourhood", "macrohood", "microhood",
        "administrative", "country", "region", "county", "borough", "pseudo",
        "spring", "well", "drinking_water", "trailhead",
        "national_park", "protected_area", "nature_reserve", "forest", "wilderness",
        // Water bodies are named by labels_water_gnis, in water lettering.
        ...WATER_POI_KINDS,
      ]]]],
      layout: {
        // Deterministic density: the places archive bakes an `icon_zoom` grade
        // into every feature (backend poi_tiles.rank) — the zoom at which the
        // icon wins a slot in a world-aligned grid, importance-first. That gate
        // does nearly all the thinning, so collision (on for this layer, see
        // its metadata) has little left to do and seldom reshuffles on a pan.
        "icon-image": gateByMinZoom("icon_zoom", 5, ["match", ["get", "kind"],
          "peak",           "peak",
          "camp_site",      "campground",
          "campground",     "campground",
          "wilderness_hut", "alpine_hut",
          "alpine_hut",     "alpine_hut",
          "mine",           "mine",
          "mine_shaft",     "mine_shaft",
          "quarry",         "quarry",
          "cave",           "cave",
          "spring",         "spring",
          "hot_spring",     "spring",
          "well",           "well",
          "tank",           "tank",
          "gaging_station", "gaging_station",
          "pumping_plant",  "pumping_plant",
          "tower",          "tower",
          "substation",     "substation",
          "power_plant",    "substation",
          "falls",          "falls",
          "boat_ramp",      "boat_ramp",
          "winter_rec",     "winter_rec",
          "benchmark",      "benchmark",
          "spot_elevation", "spot_elevation",
          "monument",       "monument",
          "viewpoint",      "viewpoint",
          "information",    "information",
          "picnic_site",    "picnic",
          "shelter",        "shelter",
          "ranger_station", "ranger_station",
          "parking",        "parking",
          "cemetery",       "cemetery",
          "place_of_worship", "place_of_worship",
          "trailhead",      "trailhead",
          "park",           "park",
          "national_park",  "park",
          "nature_reserve", "park",
          "protected_area", "park",
          "forest",         "forest",
          "locality",       "townspot",
          "aerodrome",      "aerodrome",
          "fuel",           "fuel",
          "hospital",       "hospital",
          "school",         "school",
          "restaurant",     "restaurant",
          "cafe",           "cafe",
          "fast_food",      "fast_food",
          "bar",            "bar",
          "pub",            "bar",
          "supermarket",    "supermarket",
          "convenience",    "convenience",
          "drinking_water", "drinking_water",
          "toilets",        "toilets",
          "library",        "library",
          "museum",         "museum",
          "theatre",        "theatre",
          ""
        ], { from: 4 }),
        // Icons grow gently with zoom for a hand-drawn topo feel, and are scaled
        // by importance (baked min_zoom, lower = more prominent) so a major peak
        // or landmark draws a larger icon than an incidental POI.
        "icon-size": sizeByZoomAnd("min_zoom", 13,
          [[8, 0.75], [12, 0.95], [16, 1.2]], [[6, 1.18], [11, 1.0], [15, 0.92]]),
        // Peaks: name above, elevation below. Benchmarks: "BM <ele>". Spot
        // elevations: bare elevation. Everything else: name only — the classic
        // USGS control-point treatment.
        // Peaks: name (or "Peak") above, elevation below. Benchmarks: "BM <ele>".
        // Spot elevations: bare elevation. Everything else: name, falling back to
        // a friendly type label so no icon is ever left unnamed.
        // Labels take up a lot of visual space at overview zooms — hold every
        // POI name back until z12, same threshold as the water/trailhead
        // layers below, so the map reads as icons-only until you're zoomed
        // in enough to want names. From z12 the name renders only once the
        // feature's baked `label_zoom` grid grade (ranked on the server,
        // backend app.services.poi_tiles) is reached, so a downtown full of
        // same-importance shops fills in name-by-name as you zoom instead of
        // printing all at once.
        "text-field": gateByMinZoom("label_zoom", 12, (z) => z < 12 ? "" : ["case",
            ["all", ["==", ["get", "kind"], "peak"], ["!=", ["get", "ele_ft"], null]],
            ["format",
              NAME_OR_KIND, {"font-scale": 1.0},
              "\n", {},
              ["concat", ["to-string", ["round", ["get", "ele_ft"]]], " ft"],
              {"font-scale": 0.8}
            ],
            ["all", ["==", ["get", "kind"], "benchmark"], ["!=", ["get", "ele_ft"], null]],
            ["concat", "BM ", ["to-string", ["round", ["get", "ele_ft"]]]],
            ["==", ["get", "kind"], "spot_elevation"],
            ["case", ["!=", ["get", "ele_ft"], null],
              ["concat", ["to-string", ["round", ["get", "ele_ft"]]]], ""],
            NAME_OR_KIND
          ], { from: 11 }),
        // Serif italic is the classic USGS treatment for natural-feature names.
        "text-font": ["Noto Sans Italic"],
        // Scaled by importance (baked min_zoom) so a prominent peak/landmark name
        // reads larger than an incidental POI, matching its larger icon above.
        "text-size": sizeByZoomAnd("min_zoom", 13,
          [[8, 11.5], [12, 12.5], [16, 14.5]], [[6, 1.18], [11, 1.0], [15, 0.9]]),
        "text-anchor": "top",
        "text-offset": [0, 1.1],
        "text-max-width": 8,
        "text-optional": true,
        // Lower min_zoom = more important = render on top when symbols collide.
        "symbol-sort-key": ["get", "min_zoom"],
      },
      paint: {
        // Appear early (z5→6) so named features show up at overview zooms.
        "icon-opacity": ["interpolate", ["linear"], ["zoom"], 5, 0, 6, 1],
        "text-color": COLORS.labels.poi,
        "text-halo-color": COLORS.background,
        "text-halo-width": 1.5,
        // Text itself only exists from z12 (see text-field step above); this
        // just gives it a quick fade-in rather than a hard pop-in.
        "text-opacity": ["interpolate", ["linear"], ["zoom"], 12, 0, 12.5, 1],
      },
    },
    // A park's icon and its name are two layers, so the Icons switch takes
    // the icon and Place Labels the name (useLayerToggles), as every other
    // icon and name are split. Both above poi_db_icons so they are placed
    // first: where a park and a point inside it compete, the park wins.
    {
      id: "park_icons",
      source: "basemap",
      "source-layer": "pois",
      type: "symbol",
      minzoom: 9,
      filter: PARK_FILTER,
      layout: {
        "icon-image": gateByMinZoom("min_zoom", 15, "park", { from: 9, lead: 1 }),
        "icon-size": ["interpolate", ["linear"], ["zoom"], 10, 0.75, 14, 0.95],
        "symbol-sort-key": ["get", "min_zoom"],
      },
    },
    {
      id: "labels_parks",
      source: "basemap",
      "source-layer": "pois",
      type: "symbol",
      minzoom: 9,
      filter: PARK_FILTER,
      layout: {
        // A zoom ahead of the basemap's own grade, so parks are among the first
        // names a city shows: what someone planning a walk looks for.
        "text-field": gateByMinZoom("min_zoom", 15, ["get", "name"], { from: 9, lead: 1 }),
        "text-font": ["Noto Sans Italic"],
        "text-size": ["interpolate", ["linear"], ["zoom"], 10, 11, 14, 12.5, 16, 14],
        "text-max-width": 7,
        // Under where the icon is, whether or not it is shown.
        "text-anchor": "top",
        "text-offset": [0, 0.9],
        // Bigger parks (an earlier basemap grade) on top where they overlap.
        "symbol-sort-key": ["get", "min_zoom"],
      },
      paint: {
        "text-color": COLORS.labels.park,
        "text-halo-color": COLORS.background,
        "text-halo-width": 1.5,
      },
    },
    // Route numbers on their shields (sprite: road_shields.py), inside the
    // areas only, as the place icons are. Each shield is a point the server
    // placed once (backend shield_points.py), carried in the public-lands
    // archive with the zoom it shows from: placed by MapLibre along the
    // basemap's road lines, they slid along the road at every zoom. The
    // network picks the shield (an Interstate, a US route, a state route,
    // anything else on a plain plate) and the number's length its width. The
    // more important route wins a crowded spot: Interstates, then US routes,
    // then the rest. The filter keeps a shield out until the zoom before its
    // own, where it fades in, so one not yet due takes no one's room.
    {
      id: "road_shields",
      source: "publiclands",
      "source-layer": "shields",
      type: "symbol",
      filter: [">=", ["zoom"], ["-", ["get", "min_zoom"], 1]],
      layout: {
        "symbol-sort-key": ["match", SHIELD_KIND, "interstate", 0, "us", 1, "state", 2, 3],
        "icon-image": ["concat", "shield-", SHIELD_KIND, "-",
          ["case", ["<=", SHIELD_LEN, 2], "2", ["==", SHIELD_LEN, 3], "3", "4"]],
        "icon-rotation-alignment": "viewport",
        "text-rotation-alignment": "viewport",
        "text-field": ["to-string", ["get", "shield_text"]],
        "text-font": ["Noto Sans Regular"],
        "text-size": 9.5,
        // An Interstate's number sits in the blue, under the red band.
        "text-offset": ["match", SHIELD_KIND, "interstate", ["literal", [0, 0.2]], ["literal", [0, 0]]],
        "text-padding": 4,
      },
      paint: {
        "text-color": ["match", SHIELD_KIND, "interstate", "#ffffff", "#191919"],
        "icon-opacity": 1,
        "text-opacity": 1,
      },
    },
  ];
}

/**
 * The labels that win: water sources, trailheads, then town names on top, so
 * nothing else is placed before them. Stacked over the public-land names.
 */
export function buildLeadingLabels() {
  return [
    // ── Water sources (spring / well / drinking water) ────────────────────────
    // Near the top of the stack + with icon-allow-overlap so the things hikers
    // care about most never get culled in dense terrain. Slightly larger, blue
    // label ink.
    //
    // Springs show from z10, ahead of every other icon: in the backcountry
    // they are the water, and they are sparse. Wells and drinking water come
    // in at their ranked zoom like the icons around them (WATER_RANK): a town
    // is dotted with fountains and stock wells, and from z10 they speckled
    // whole valleys before anything else had appeared.
    {
      id: "poi_water_icons",
      source: "pois",
      "source-layer": "pois",
      type: "symbol",
      metadata: { [APPEARS]: { gate: ["case", IS_SPRING, 0, ["ceil", WATER_RANK]] } },
      minzoom: 10,
      filter: ["in", ["get", "kind"], ["literal", ["spring", "well", "drinking_water"]]],
      layout: {
        "icon-image": springOrRanked(() => ["match", ["get", "kind"],
          "spring", "spring",
          "well", "well",
          "drinking_water", "drinking_water",
          "spring",
        ]),
        "icon-size": ["interpolate", ["linear"], ["zoom"], 10, 0.95, 13, 1.3, 16, 1.6],
        "icon-allow-overlap": true,
        "icon-optional": false,
        "text-field": springOrRanked((z) => (z < 12 ? "" : NAME_OR_KIND)),
        "text-font": ["Noto Sans Italic"],
        "text-size": ["interpolate", ["linear"], ["zoom"], 11, 11.5, 16, 14.5],
        "text-anchor": "top",
        "text-offset": [0, 1.0],
        "text-max-width": 8,
        "text-optional": true,
      },
      paint: {
        "icon-opacity": ["interpolate", ["linear"], ["zoom"], 10, 0, 11, 1],
        "text-color": COLORS.labels.water,
        "text-halo-color": COLORS.background,
        "text-halo-width": 1.5,
        "text-opacity": ["interpolate", ["linear"], ["zoom"], 12, 0, 12.5, 1],
      },
    },
    // ── Trailheads ────────────────────────────────────────────────────────────
    // The single most important navigation POI for a hiker — give it the same
    // treatment as water sources: the icon is never dropped to collision in
    // dense areas, while its name gives way rather than stacking.
    {
      id: "poi_trailhead_icons",
      source: "pois",
      "source-layer": "pois",
      type: "symbol",
      // Icons always, names where there is room: as poi_water_icons, below.
      minzoom: 10,
      filter: ["==", ["get", "kind"], "trailhead"],
      layout: {
        "icon-image": "trailhead",
        "icon-size": ["interpolate", ["linear"], ["zoom"], 10, 0.85, 13, 1.15, 16, 1.4],
        "icon-allow-overlap": true,
        "icon-optional": false,
        "text-field": ["step", ["zoom"], "", 12, NAME_OR_KIND],
        "text-font": ["Noto Sans Italic"],
        "text-size": ["interpolate", ["linear"], ["zoom"], 11, 11.5, 16, 14.5],
        "text-anchor": "top",
        "text-offset": [0, 1.0],
        "text-max-width": 8,
        "text-optional": true,
      },
      paint: {
        "icon-opacity": ["interpolate", ["linear"], ["zoom"], 10, 0, 11, 1],
        "text-color": COLORS.labels.poi,
        "text-halo-color": COLORS.background,
        "text-halo-width": 1.5,
        "text-opacity": ["interpolate", ["linear"], ["zoom"], 12, 0, 12.5, 1],
      },
    },
    {
      id: "labels_place_county",
      source: "basemap",
      "source-layer": "places",
      type: "symbol",
      minzoom: 7,
      filter: ["==", ["get", "kind"], "county"],
      layout: {
        "text-field": ["get", "name"],
        "text-font": ["Noto Sans Regular"],
        "text-size": ["interpolate", ["linear"], ["zoom"], 7, 8, 10, 11],
        "text-transform": "uppercase",
        "text-letter-spacing": 0.1,
        "text-max-width": 8,
      },
      paint: {
        "text-color": COLORS.labels.place,
        "text-halo-color": COLORS.background,
        "text-halo-width": 1.5,
        "text-opacity": ["interpolate", ["linear"], ["zoom"], 7, 0, 7.5, 1],
      },
    },
    {
      id: "labels_place_locality",
      source: "basemap",
      "source-layer": "places",
      type: "symbol",
      minzoom: 5,
      filter: ["==", ["get", "kind"], "locality"],
      layout: {
        // Deterministic density: a town's name renders only once the camera
        // passes its baked min_zoom grade (metros first, hamlets last) —
        // collision is disabled style-wide (withStablePlacement), so this gate
        // replaces the culling without the pan reshuffle. Admitted a zoom
        // early, where the basemap's tiles already hold it, to fade in whole
        // by its grade (zoomGate.js).
        "text-field": gateByMinZoom("min_zoom", 0, ["get", "name"], { from: 5, early: 1 }),
        "text-font": ["Noto Sans Regular"],
        // Scaled by population_rank so a metropolis (rank ~14) reads clearly
        // larger than a small town (rank ~6) at the same zoom — the old flat
        // 8→13 ramp made every city the same tiny size.
        "text-size": sizeByZoomAnd("population_rank", 6,
          [[5, 11], [8, 13], [12, 15], [16, 16.5]], [[4, 0.8], [9, 1.0], [14, 1.4]]),
        "text-max-width": 8,
        // Lower min_zoom (more important place) wins collisions.
        "symbol-sort-key": ["get", "min_zoom"],
      },
      paint: {
        "text-color": COLORS.labels.place,
        "text-halo-color": COLORS.background,
        "text-halo-width": 1.5,
        "text-opacity": ["interpolate", ["linear"], ["zoom"], 5, 0, 5.5, 1],
      },
    },
    // ── States / provinces (kind=region) ─────────────────────────────────────
    // Broken out of the locality layer (where they shared the small city ramp and
    // read tiny). A big, airy, muted atlas-style state name that carries the
    // overview from z4 and hands off to city/POI names by z9.
    {
      id: "labels_place_region",
      source: "basemap",
      "source-layer": "places",
      type: "symbol",
      minzoom: 4,
      maxzoom: 9,
      filter: ["==", ["get", "kind"], "region"],
      layout: {
        "text-field": ["get", "name"],
        "text-font": ["Noto Sans Regular"],
        // Much larger base (13→20) than the old shared 8→13 ramp, nudged by state
        // population so Texas/California sit a touch above Wyoming.
        "text-size": sizeByZoomAnd("population_rank", 13,
          [[4, 13], [6, 16], [9, 20]], [[11, 0.92], [15, 1.12]]),
        "text-transform": "uppercase",
        "text-letter-spacing": 0.14,
        "text-max-width": 7,
        "symbol-sort-key": ["get", "min_zoom"],
      },
      paint: {
        "text-color": COLORS.labels.region,
        "text-halo-color": COLORS.background,
        "text-halo-width": 2.0,
        "text-opacity": ["interpolate", ["linear"], ["zoom"], 4, 0, 4.6, 1],
      },
    },
    {
      id: "labels_place_country",
      source: "basemap",
      "source-layer": "places",
      type: "symbol",
      minzoom: 2,
      maxzoom: 8,
      filter: ["==", ["get", "kind"], "country"],
      layout: {
        "text-field": ["get", "name"],
        "text-font": ["Noto Sans Regular"],
        // Zoom-driven base scaled by how populous the country is, so the US/China
        // read larger than a microstate at the same zoom (see importance system).
        "text-size": sizeByZoomAnd("population_rank", 14,
          [[2, 11], [6, 17]], [[10, 0.85], [18, 1.15]]),
        "text-transform": "uppercase",
        "text-letter-spacing": 0.2,
        "text-max-width": 8,
      },
      paint: {
        "text-color": COLORS.labels.country,
        "text-halo-color": COLORS.background,
        "text-halo-width": 1.5,
        "text-opacity": ["interpolate", ["linear"], ["zoom"], 2, 0, 2.5, 1],
      },
    },
  ];
}
