// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
import { buildSources, buildDemSources } from "./sources";
import { buildBackground } from "./layers/background";
// Included only under `includeDem` — in the browser the DEM sources are added
// at runtime once master_dem.pmtiles is confirmed present. See buildStyle.
import { buildHillshade } from "./layers/hillshade";
import { buildLandcover } from "./layers/landcover";
import { buildLanduse, buildParks, buildReserves } from "./layers/landuse";
import { buildPublicLands, buildPublicLandLabels, buildPublicLandBoundaryLabels } from "./layers/publiclands";
import { buildVegetation } from "./layers/vegetation";
import { buildWater } from "./layers/water";
import { buildRoads } from "./layers/roads";
import { buildInfrastructure } from "./layers/infrastructure";
import { buildOsmTracks } from "./layers/tracks";
import { buildTrails } from "./layers/trails";
import { buildOsmTrails } from "./layers/osmTrails";
import { buildLongTrailsBase, buildLongTrailsTop } from "./layers/longTrails";
import { buildBuildings } from "./layers/buildings";
import { buildBoundaries } from "./layers/boundaries";
import { buildLabels, buildLeadingLabels } from "./layers/labels";
import { buildContours } from "./layers/contours";
import { buildActivityTracks } from "./layers/activityTracks";
import { buildCustomTracks } from "./layers/customTracks";
import { buildSavedPlaces } from "./layers/savedPlaces";
import { buildSmoke, buildWildfires } from "./layers/wildfires";
import { withFades } from "./fade";

// ── Symbol placement ─────────────────────────────────────────────────────────
// Every label and icon takes part in MapLibre's collision, and the stack order
// is the priority: MapLibre places the TOP layer first, and whatever is placed
// later goes round it or is culled. So the labels below are stacked lowest
// priority first (street names, water, POIs, parks, shields, public-land names,
// water sources, trailheads, then town names on top), and no two labels ever
// print over each other.
//
// Density is still decided on the server, by zoom: each kind of label carries
// a baked grade (backend app.services.poi_tiles for places,
// app.services.landuse_labels for public-land names, shield_points for route
// shields, the basemap's own min_zoom for towns), so the same names show at a
// given zoom wherever you pan, and each fades in by zoom (./fade.js).
// Collision only settles where two of those rankings meet — a shield on a town
// name, a park's own shelter on the park's name — which none of them can see.
// What it culls fades in and out over the Map's fadeDuration (useMapInit), as
// MapLibre Native does on the phone, rather than popping in once there is room.
//
// This replaced "stable" placement, where most point labels were drawn with
// allow-overlap and only a few layers collided. Two stable labels never gave
// way to each other (a shield printed on a town), and since placement runs top
// down, the stable labels stacked under a collided one printed over it too.
// The few icons that must always show (trailheads, water sources, saved
// places) still set icon-allow-overlap themselves, and still reserve their
// room.

/**
 * @param version   tile cache-busting string (an archive mtime).
 * @param includeDem  carry the elevation sources and their hillshade layers in
 *   the document rather than leaving them to be added at runtime. The browser
 *   leaves it off — it cannot know whether a DEM exists until the version
 *   endpoint answers, and naming an absent archive costs a session of 404s. The
 *   served style turns it on, because the backend drops sources with no archive
 *   on disk along with their layers, which is the same decision made earlier and
 *   with better information. A native client cannot patch its own style after
 *   load, so for the phone this is the only way relief arrives at all.
 * @param merged  the web map's style: every vector archive in one source
 *   (mergeSources). The served style leaves it off.
 */
export function buildStyle(version = "", { includeDem = false, merged = false } = {}) {
  const built = {
    ...buildSources(version),
    ...(includeDem ? buildDemSources(version) : {}),
  };
  const layers = [
    ...buildBackground(),
    // Nature reserves under the water, so a reserve's lakes stay blue (landuse.js).
    ...buildReserves(),
    // The regional land cover under the water too. Above z7 it is the z7
    // tiles overzoomed (landcover.js), whose edges are a kilometre or so off
    // the shore, and over the water it tinted whole bays and sounds green.
    // The water polygons are opaque and drawn from the full-zoom tiles, so
    // under them the cover stops at the real shoreline.
    ...buildLandcover(),
    ...buildWater(),
    ...buildLanduse(),
    // OSM vegetation/wetland cover (USGS pattern fills) above the basemap
    // landcover/landuse, below roads.
    ...buildVegetation(),
    // City parks, gardens and fields: green over the land washes, which dim
    // them otherwise (landuse.js). Under the relief: they are opaque, and
    // their meadows lie on mountainsides as often as in towns.
    ...buildParks(),
    // Relief goes ON TOP of the ground fills and under all the line work, which
    // is where landcover.js always said it was ("a soft tint under the
    // hillshade"). Under the fills it is invisible at the zooms that matter:
    // landcover_overview alone is a 55% wash from z8.5 to z13, and the
    // vegetation adds more on top of that. Absent unless includeDem; see
    // ensureDemSource for the browser's path to the same place.
    ...(includeDem ? buildHillshade() : []),
    // Public-land / ownership wash (National Forest, BLM, NP, wilderness, state,
    // military, tribal) and its edges, over the relief. Under it, the
    // hillshade's white highlight bleached the wash off every sunlit face, so
    // the peaks seemed to rise out of the land they belong to. Over it, the
    // translucent wash tints the shaded terrain and the shadows read through.
    // It must also sit over the vegetation: the alpine bare-rock/scree/glacier
    // fills ramp to ~90% opacity by z11 and erased the wash on the high peaks
    // in the same way.
    ...buildPublicLands(),
    ...buildRoads(),
    // Infrastructure lines (railroads, power, pipelines, dams, levees) above
    // roads so USGS crossties/pylons read over the road network.
    ...buildInfrastructure(),
    ...buildContours(),
    // Unpaved drivable roads (graded service double-dash + 4×4 track), decoupled
    // from the foot/bike/horse trails — from the OSM overlay only (downloaded regions).
    ...buildOsmTracks(),
    // Trails render above tracks/contours so the singletrack hero line stays on top.
    // Basemap path layers are the global fallback; OSM rich trails (downloaded
    // regions) render on top with surface/visibility-aware styling.
    ...buildTrails(),
    // Long-trail highlight corridor sits UNDER the trail ways so the translucent
    // route-coloured band lifts the line without washing over it.
    ...buildLongTrailsBase(),
    ...buildOsmTrails(),
    // Long-trail line, hover glow, names, anchored badges + section markers on top.
    ...buildLongTrailsTop(),
    ...buildBuildings(),
    ...buildBoundaries(),
    // Smoke plumes (live opt-in overlay) under the labels so place/road names
    // stay readable through the wash.
    ...buildSmoke(),
    // Small along-the-line tags naming each area right at its own boundary.
    // BELOW every other label: MapLibre places symbols top layer first, and
    // these repeat round a whole edge, so they come last — after the names they
    // have to stay clear of have claimed their space.
    ...buildPublicLandBoundaryLabels(),
    // The point labels, lowest priority first (see Symbol placement above).
    ...buildLabels(),
    ...buildPublicLandLabels(),
    ...buildLeadingLabels(),
    // Past-activity tracks (heatmap) under the user's custom tracks.
    ...buildActivityTracks(),
    // User custom tracks (courses) above labels so the coloured line + selection
    // glow always read on top (starts hidden; Tracks switch).
    ...buildCustomTracks(),
    // Saved places over the tracks, so a place on a route stays tappable.
    ...buildSavedPlaces(),
    // Live wildfires on the very top — an active fire outranks everything.
    ...buildWildfires(),
    // The graticule + UTM grid is NOT a style layer — it's painted as a canvas
    // HUD over the map by useGridOverlay (Grid toggle), so it isn't listed here.
  ];

  // Faded with the sources the layers name before mergeSources, which is
  // where each archive's own minzoom is.
  const placed = withFades(underLabels(layers, ACTIVITY_TRACK_LAYERS), built);
  const style = {
    version: 8,
    glyphs: "/api/fonts/{fontstack}/{range}.pbf",
    sprite: "/api/sprite/usgs",
    transition: { duration: 300, delay: 0 },
    sources: built,
    layers: placed,
  };
  return merged ? mergeSources(style) : style;
}

/** The activity heatmap's style layers: its 3D lines, hit line and hover halo. The glow
 * itself is a custom layer the hook adds directly under the halo. */
const ACTIVITY_TRACK_LAYERS = new Set(["activity_tracks_draped", "activity_tracks_hit", "activity_tracks_hover"]);

/**
 * [layers] with the [moved] ones lifted out and put back directly under the
 * first label of the base map, so every name and icon of the map draws over
 * them.
 *
 * The activity heatmap runs along the very trails it would otherwise cover:
 * drawn above the labels, a well-used trail's name was unreadable under its
 * own tracks. Labels are spread through the stack (contour heights sit with
 * the contours, trail names with the trails), so "under the labels" alone
 * would still leave those beneath; instead every base-map label after that
 * point is gathered above the tracks, keeping its order among the labels,
 * which is what decides which label wins a collision. The lines between them
 * keep their order too.
 *
 * Only the base map: the user's own courses, saved places and live fires stay
 * above, as they always were.
 */
export function underLabels(layers, moved) {
  const lifted = layers.filter((l) => moved.has(l.id));
  if (!lifted.length) return layers;
  const rest = layers.filter((l) => !moved.has(l.id));
  // The base map is everything below the moved layers' old place.
  const baseEnd = layers.indexOf(lifted[0]);
  const base = rest.slice(0, baseEnd);
  const lines = base.filter((l) => l.type !== "symbol");
  const labels = base.filter((l) => l.type === "symbol");
  return [...lines, ...lifted, ...labels, ...rest.slice(baseEnd)];
}

/**
 * The vector archives joined into one source, `tiles`, served one tile per
 * z/x/y by the Go tile server (go-pmtiles/merged). The web map only: four
 * sources were four requests per tile on screen, and a reverse proxy with
 * request limits banned the person panning. The phone keeps the separate
 * sources, which its offline packs answer archive by archive.
 *
 * The tile server renames every layer but the basemap's with its archive's prefix
 * (archives share layer names: the basemap and the overlay both have `water`,
 * and the basemap and the public-land pack both have `landuse`), so
 * each layer here moves to the merged source under the prefixed name. The
 * basemap's z0-7 overview source reads the same URLs, which the browser has
 * already cached.
 */
export const MERGED_SOURCE = "tiles";
export const MERGED_PREFIX = {
  basemap: "", basemap_overview: "", overlay: "ov_", routes_osm: "rt_", contours: "ct_", pois: "po_",
  publiclands: "pl_",
};

/**
 * Where a source's layer lives on this map: under its own name, or inside the
 * merged source with its archive's prefix. Hooks that query features or set
 * feature-state call this rather than naming `overlay` or `routes_osm`, so they
 * work on the web map (merged) and on any map built without merging.
 */
export function vectorRef(map, source, sourceLayer) {
  if (map?.getSource?.(source) || !map?.getSource?.(MERGED_SOURCE)) return { source, sourceLayer };
  return { source: MERGED_SOURCE, sourceLayer: (MERGED_PREFIX[source] ?? "") + sourceLayer };
}

export function mergeSources(style, version = "") {
  const url = `/api/tiles/merged/{z}/{x}/{y}.mvt${version ? `?v=${version}` : ""}`;
  const sources = { ...style.sources };
  for (const id of ["basemap", "overlay", "routes_osm", "contours", "pois", "publiclands"]) delete sources[id];
  sources[MERGED_SOURCE] = {
    type: "vector",
    tiles: [url],
    minzoom: 0,
    maxzoom: 15,
    // A route's hover state is keyed on its feat_key, as on its own source.
    promoteId: { rt_routes: "feat_key" },
    attribution:
      '<a href="https://protomaps.com">Protomaps</a> © <a href="https://openstreetmap.org">OpenStreetMap</a> contributors',
  };
  if (sources.basemap_overview) sources.basemap_overview = { ...sources.basemap_overview, tiles: [url] };
  const layers = style.layers.map((layer) => {
    if (!(layer.source in MERGED_PREFIX) || layer.source === "basemap_overview") return layer;
    return {
      ...layer,
      source: MERGED_SOURCE,
      "source-layer": MERGED_PREFIX[layer.source] + layer["source-layer"],
    };
  });
  return { ...style, sources, layers };
}
