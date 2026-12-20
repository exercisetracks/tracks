// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// useLayerToggles — manages which map layer groups are visible. LAYER_GROUPS
// below declares each group (hillshade, trails, icons, …) and the concrete
// MapLibre layer ids it owns; the hook tracks the on/off state and applies
// it via setLayoutProperty (wrapped in try/catch so toggling a not-yet-added
// layer, e.g. hillshade before DEM download, is a safe no-op).
//
// Only a group with a `section` is offered as a switch, under "Map elements"
// (`map`) or "Your data" (`data`). The rest are what the map is (water,
// roads, trails, terrain, contours, public lands…): always drawn, and a
// choice saved for one before it lost its switch is ignored, so no map is
// left with its water or contours off and no way to turn them back on. They
// stay groups so the layer lists say what each part of the map is made of.
// The phone offers the same switches (LayerGroups.kt).
import { useState, useCallback, useRef } from "react";

export const LAYER_GROUPS = [
  {
    id: "hillshade",
    label: "Hillshade",
    layers: ["hillshade", "hillshade_overview"],
    default: true,
    // Layer is added dynamically once DEM tiles are downloaded; setLayoutProperty
    // inside setVisibility wraps in try/catch, so this is safely a no-op until then.
  },
  {
    id: "water",
    label: "Water",
    layers: [
      "water_polygons", "water_rivers",
      "water_osm_rivers", "water_osm_canals", "water_osm_streams",
      "water_osm_ditches", "water_osm_intermittent", "water_osm_labels",
    ],
    default: true,
  },
  {
    id: "roads",
    label: "Roads",
    layers: [
      "roads_tunnels_casing", "roads_tunnels_fill",
      "roads_light_casing", "roads_light_fill",
      // OSM overlay paved light-duty roads (early-fading, downloaded regions).
      "roads_osm_light_casing", "roads_osm_light_fill",
      "roads_secondary_casing", "roads_secondary_fill",
      "roads_primary_casing", "roads_primary_fill", "roads_primary_median",
      "roads_rail",
      "roads_bridges_casing", "roads_bridges_fill",
      // Unpaved drivable roads (decoupled from trails) — graded service + 4×4 track,
      // from the OSM overlay only. Grouped with Roads to match the legend.
      "osm_tracks_track_casing", "osm_tracks_track",
      "osm_tracks_service_casing", "osm_tracks_service",
      // Road names go with the roads, as trail names go with Trails: under
      // Place Labels they hid with the town names and floated over a map
      // with its roads switched off.
      "labels_roads_major", "labels_roads_minor", "road_shields",
    ],
    default: true,
  },
  {
    id: "trails",
    label: "Trails",
    layers: [
      "trails_casing", "trails_path", "trails_footway",
      "trails_bridleway", "trails_cycleway", "trails_steps", "trails_other",
      "trails_labels",
      "osm_trails_casing", "osm_trails_bridge",
      "osm_trails_unpaved", "osm_trails_paved",
      "osm_trails_faint", "osm_trails_difficult", "osm_trails_steps",
      "osm_trails_oneway", "osm_trails_labels",
      "osm_pistes_downhill", "osm_pistes_nordic",
    ],
    default: true,
  },
  {
    id: "long_trails",
    label: "Long Trails",
    // Off by default. Enables the long-distance-route EMPHASIS (CDT/PCT/AT/CT…):
    // the per-trail coloured line + highlight corridor, the route names, and the
    // section markers. The emblem BADGES are not here but under Icons — they
    // stay visible with this off, marking where the long trails run without
    // the coloured-line treatment.
    layers: ["osm_trails_route_highlight", "osm_trails_route_line",
             "osm_trails_route_labels",
             "osm_trails_section_markers", "osm_trails_route_hover",
             "osm_trails_route_hit"],
    default: false,
    section: "map",
  },
  {
    id: "custom_tracks",
    label: "Tracks",
    // The user's saved tracks. On by default so a freshly-saved one appears
    // immediately; data is fed by useMapItems. The id is the one the group
    // had while it held the places too, so a saved choice carries over.
    layers: ["custom_tracks_hit", "custom_tracks_hover", "custom_tracks_casing",
             "custom_tracks_line", "custom_tracks_line_external", "custom_tracks_arrows"],
    default: true,
    section: "data",
  },
  {
    id: "saved_places",
    label: "Waypoints",
    // The user's saved places, a switch of their own since tracks and places
    // were one. Someone who had hidden both keeps them hidden (`carriesFrom`).
    layers: ["saved_places_selected", "saved_places_selected_pin", "saved_places_icon", "saved_places_label"],
    default: true,
    section: "data",
    carriesFrom: "custom_tracks",
  },
  {
    id: "activity_tracks",
    label: "Activity Tracks",
    // Past activities as theme-coloured lines (data fed by useActivityTracks).
    // The routes are the heatmap glow, which useActivityTracks shows and hides
    // with this group; these are its hit line and highlight.
    layers: ["activity_tracks_hit", "activity_tracks_hover"],
    default: true,
    section: "data",
  },
  {
    id: "landcover",
    label: "Landcover",
    layers: ["landcover"],
    default: true,
  },
  // "Parks & Landuse" toggle removed: the basemap landuse wash it controlled was
  // deleted (it dimmed water + hillshade — see layers/landuse.js). The remaining
  // `landuse` layer is invisible (query-only) and needs no toggle.
  {
    id: "publiclands",
    label: "Public Lands",
    // Everything public lands draw: the wash, the boundary band, the center
    // name, AND the along-line boundary-label layer — so toggling this off
    // removes ALL of it (the boundary tags used to linger). All four read the
    // public-land pack (style/layers/publiclands.js).
    layers: ["publiclands_pack_fill", "publiclands_pack_outline",
             "publiclands_pack_labels", "publiclands_pack_boundary_labels"],
    // On by default: the public-land area names (NF/Wilderness/BLM/…) are now shown
    // ONLY here (removed from the always-on POI layer), so this is the single,
    // readable source for them.
    default: true,
  },
  {
    id: "buildings",
    label: "Buildings",
    layers: ["buildings"],
    default: true,
  },
  {
    id: "boundaries",
    label: "Boundaries",
    layers: ["boundaries_national", "boundaries_state", "boundaries_county", "boundaries_city"],
    default: true,
  },
  {
    // One switch for every place name: countries to towns, water bodies,
    // parks and public lands. The park and water-body names (labels_parks,
    // labels_water_gnis) were once under no switch at all, so they stayed
    // when everything else was turned off. The id is still "labels", so a
    // saved choice carries over.
    id: "labels",
    label: "Place Labels",
    layers: ["labels_water_ocean", "labels_water_lakes", "labels_water_seas", "labels_water_gnis",
             "labels_place_country", "labels_place_region", "labels_place_locality", "labels_place_county",
             "labels_parks",
             // Also under Public Lands: these show only while both are on
             // (layerVisibility).
             "publiclands_pack_labels", "publiclands_pack_boundary_labels"],
    default: true,
    section: "map",
  },
  {
    // Every icon on the map, with its name: places, water sources and
    // trailheads, road shields and long-trail logos. The id is the one the
    // switch had while it held the places alone, so a saved choice carries
    // over. Trailheads have a layer of their own only so collision never
    // culls them (labels.js). The road shields are also under Roads, which is
    // always drawn, so this switch alone decides them (layerVisibility).
    // A park's icon is here and its name under Place Labels: the icon once
    // drew with the name, and stayed with every other icon switched off.
    id: "poi_db_icons",
    label: "Icons",
    layers: ["poi_db_icons", "poi_water_icons", "poi_trailhead_icons", "park_icons",
             "road_shields", "osm_trails_route_icons"],
    default: true,
    section: "map",
  },
  {
    id: "contours",
    label: "Contours",
    layers: ["contours_index", "contours_intermediate", "contours_labels"],
    default: true,
  },
  {
    id: "vegetation",
    label: "Vegetation",
    layers: [
      "veg_fill", "veg_wetland_tint", "veg_tidal_tint",
      "veg_feather_veg", "veg_feather_wet",
      "veg_marsh", "veg_swamp", "veg_mangrove", "veg_orchard",
      "veg_vineyard", "veg_sand", "veg_gravel", "veg_scrub",
      "veg_tidalflat", "veg_reef",
    ],
    default: true,
  },
  {
    id: "infrastructure",
    label: "Infrastructure",
    layers: [
      "infra_power_minor", "infra_power_line", "infra_power_pylons",
      "infra_pipeline", "infra_pipeline_label", "infra_pipeline_beads",
      "infra_dam", "infra_levee", "infra_levee_ticks",
      "infra_rail_minor", "infra_rail_casing", "infra_rail_line", "infra_rail_ties",
    ],
    default: true,
    section: "map",
  },
  {
    id: "wildfires",
    label: "Wildfires & Smoke",
    // One toggle for the whole live-fire picture: NIFC/CWFIS incident points +
    // perimeters AND the NOAA smoke plumes (useWildfires). Off by default and
    // fetches only when BOTH this toggle and the account-level wildfire opt-in
    // are on — the LayerPanel disables the toggle until the setting is enabled.
    layers: ["wildfire_perimeter_fill", "wildfire_perimeter_line",
             "wildfire_points_glow", "wildfire_points_core", "wildfire_labels",
             "smoke_fill", "smoke_outline"],
    default: false,
    section: "map",
  },
  {
    id: "grid",
    label: "Grid & Graticule",
    // No MapLibre layers: the grid is a canvas HUD (useGridOverlay) that reads
    // this toggle's state directly. Empty `layers` keeps the setVisibility loop a
    // no-op while the panel still shows the toggle.
    layers: [],
    default: false,
    section: "map",
  },
];

// The long-trail emblem badges are under Icons, not Long Trails, but their
// minimum zoom follows the Long Trails toggle: with the coloured
// route line ON badges may fade in from z5 (they sit on a visible line); with
// it OFF they wait until z13, where the trail itself is drawn plainly enough
// to carry a badge: from z9 they still marked whole ranges with emblems for
// someone who had turned the long trails off. The phone does the same
// (badgeMinZoom in LayerGroups.kt).
const BADGE_LAYER = "osm_trails_route_icons";
const badgeZoom = (longTrailsOn) => ({ minzoom: longTrailsOn ? 5 : 13, maxzoom: 24 });
function setBadgeZoom(m, longTrailsOn) {
  const { minzoom, maxzoom } = badgeZoom(longTrailsOn);
  try {
    m.setLayerZoomRange(BADGE_LAYER, minzoom, maxzoom);
  } catch { /* layer not added yet */ }
}

// The layer choices, kept per browser so the map opens the way it was left.
// Only what differs from a group's default is read back, and only for groups
// that still exist, so a renamed or retired group cannot leave a stale switch.
// Browser storage can be missing or throw (private windows, blocked site data);
// the map then simply opens on the defaults.
const STORAGE_KEY = "tracks.map.layers";

function savedChoices() {
  try {
    const raw = JSON.parse(localStorage.getItem(STORAGE_KEY) || "{}");
    return raw && typeof raw === "object" ? raw : {};
  } catch {
    return {};
  }
}

function saveChoice(groupId, visible) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify({ ...savedChoices(), [groupId]: visible }));
  } catch { /* not kept; the map still works */ }
}

/**
 * Each group's starting state: for a switch, the saved choice if there is
 * one (or the one it was split from), else its default; for a group with no
 * switch, its default, whatever was saved before it lost its switch.
 */
export function initialToggles() {
  const saved = savedChoices();
  const state = {};
  LAYER_GROUPS.forEach((g) => {
    const choice = g.section ? saved[g.id] ?? saved[g.carriesFrom] : undefined;
    state[g.id] = typeof choice === "boolean" ? choice : g.default;
  });
  return state;
}

/**
 * Each toggled layer's visibility ("visible" or "none") under `toggles`.
 * A layer in more than one group shows only while every group it is in is
 * on: the public-land names are under Public Lands and Place Labels, and
 * turning off either one hides them.
 */
export function layerVisibility(toggles) {
  const visibility = new Map();
  for (const g of LAYER_GROUPS) {
    for (const id of g.layers) {
      const on = toggles[g.id] && visibility.get(id) !== "none";
      visibility.set(id, on ? "visible" : "none");
    }
  }
  return visibility;
}

/**
 * A style with the layer choices already in it: every toggled layer's
 * visibility written out (both ways, so a later "visible" matches it), and
 * the long-trail badges' zoom range as setBadgeZoom would set it.
 *
 * For the map's first style (useMapInit). Applied after load instead, as
 * applyInitial alone once did, each choice was a setLayoutProperty or
 * setLayerZoomRange, and MapLibre 6 answers either by reloading the layer's
 * source. Nearly every toggled layer reads the merged `tiles` source, so the
 * first screen was parsed twice, on every page load, even with no choice
 * changed from the defaults: a style layer with no `visibility` is not equal
 * to "visible" in MapLibre's check, nor a missing maxzoom to 24
 * (docs/map-performance-audit.md, F2).
 */
export function withLayerToggles(style, toggles = initialToggles()) {
  const visibility = layerVisibility(toggles);
  const layers = style.layers.map((l) => {
    let out = l;
    if (visibility.has(l.id)) out = { ...out, layout: { ...out.layout, visibility: visibility.get(l.id) } };
    if (l.id === BADGE_LAYER) out = { ...out, ...badgeZoom(toggles.long_trails) };
    return out;
  });
  return { ...style, layers };
}

export function useLayerToggles(map) {
  const [toggles, setToggles] = useState(initialToggles);
  // The current choices, read synchronously: a layer shared by two groups
  // needs the other group's state at the moment this one changes.
  const current = useRef(toggles);

  const setVisibility = useCallback(
    (groupId, visible) => {
      if (!map) return;
      const group = LAYER_GROUPS.find((g) => g.id === groupId);
      if (!group) return;
      const next = { ...current.current, [groupId]: visible };
      current.current = next;
      const visibility = layerVisibility(next);
      group.layers.forEach((layerId) => {
        try {
          map.setLayoutProperty(layerId, "visibility", visibility.get(layerId));
        } catch {}
      });
      if (groupId === "long_trails") setBadgeZoom(map, visible);
      saveChoice(groupId, visible);
      setToggles(next);
    },
    [map]
  );

  // The choices on a map that has just loaded. The first style already
  // carries them (withLayerToggles), so on a normal start this writes nothing:
  // it only corrects a layer that differs, such as one added after the style
  // was built, and every write it skips is a source reload saved. A layer the
  // map does not have is skipped too; it has nothing to show or hide yet.
  const applyInitial = useCallback(
    (m) => {
      if (!m) return;
      const start = initialToggles();
      const visibility = layerVisibility(start);
      LAYER_GROUPS.forEach((g) => {
        g.layers.forEach((layerId) => {
          const value = visibility.get(layerId);
          try {
            if (!m.getLayer(layerId)) return;
            // No `visibility` at all draws the layer, so it already matches "visible".
            if ((m.getLayoutProperty(layerId, "visibility") ?? "visible") === value) return;
            m.setLayoutProperty(layerId, "visibility", value);
          } catch {}
        });
        if (g.id === "long_trails") {
          const want = badgeZoom(start[g.id]);
          const badge = m.getLayer(BADGE_LAYER);
          if (badge && (badge.minzoom !== want.minzoom || badge.maxzoom !== want.maxzoom)) setBadgeZoom(m, start[g.id]);
        }
      });
    },
    []
  );

  return { groups: LAYER_GROUPS, toggles, setVisibility, applyInitial };
}
