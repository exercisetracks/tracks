// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.map

/**
 * What the user can turn on and off, and which style layers each switch owns.
 *
 * A port of the browser's `LAYER_GROUPS` (`hooks/useLayerToggles.js`), layer id
 * for layer id. Copied rather than derived, and rather than grouped by a naming
 * convention: the ids do cluster by prefix, but not along the lines a person
 * thinks in. "Roads" owns `osm_tracks_*` because a 4x4 track is something you
 * drive, while `osm_trails_*` is not; "Trails" spans both the basemap's
 * `trails_*` and the region overlay's `osm_trails_*` because the user does not
 * know or care which archive a path came from. A prefix rule would get both
 * wrong, and would drift silently as layers are added.
 *
 * Not shared through the served style either, though it could be. The style is
 * cartography — how a layer is *drawn* — and this is a product decision about
 * what is worth offering as a switch; the web app keeps them apart for the same
 * reason. The cost is that a new layer needs adding in two places, which is what
 * [com.tracks.app.ui.map.LayerGroup] existing as a list rather than a rule makes
 * cheap to audit.
 *
 * Layers named here that the style does not carry are ignored rather than an
 * error, and that is load-bearing: the served style is trimmed to the tile
 * archives that exist (`services/tile_coverage.py`), so before a region is
 * downloaded the contour and overlay layers genuinely are not there.
 */
data class LayerGroup(
    val id: String,
    val label: String,
    val onByDefault: Boolean,
    val layers: List<String>,
    /**
     * Where the sheet offers this as a switch, or null for no switch.
     *
     * Most groups get none, and the sheet used to offer all eighteen. Nobody
     * opens a map to turn the water off — roads, rivers, contours, public
     * lands and landcover are what a map *is*, and a switch for each buried
     * the handful that people genuinely flip under a wall of ones they never
     * would. The base layers are still groups, still named here, and still
     * drawn; they simply do not get asked about, and a choice saved for one
     * before it lost its switch is ignored ([LayerChoices]).
     *
     * What survives as a switch is an overlay answering a question the map
     * does not always need to answer (is there a fire near me, what is the
     * long trail here), or something of the person's own. The web offers the
     * same switches under the same two headings (`useLayerToggles.js`).
     */
    val section: LayerSection? = null,
    /**
     * The group whose saved choice this one starts from, if it was split out
     * of it: Waypoints from the switch that held tracks and places together.
     */
    val carriesFrom: String? = null,
) {
    val toggleable: Boolean get() = section != null
}

/** The sheet's two lists of switches. */
enum class LayerSection(val title: String) {
    MAP("Map elements"),
    DATA("Your data"),
}

/** The ones the sheet offers, in the order it offers them. */
val TOGGLEABLE_GROUPS: List<LayerGroup> get() = LAYER_GROUPS.filter { it.toggleable }

// The layers drawLibrary (MapScreen) adds for the saved library. Here rather
// than beside it so the Tracks and Waypoints groups can name them, and declared before
// LAYER_GROUPS, which reads them as it is built.
internal const val LIBRARY_TRACKS_LAYER = "tracks_saved_tracks_line"
internal const val LIBRARY_TRACKS_CASING = "tracks_saved_tracks_casing"
internal const val LIBRARY_PLACES_LAYER = "tracks_saved_places_dot"
internal const val LIBRARY_PLACES_LABEL = "tracks_saved_places_label"
internal const val LIBRARY_PLACES_PIN = "tracks_saved_places_pin"
internal val LIBRARY_TRACK_LAYERS = listOf(LIBRARY_TRACKS_CASING, LIBRARY_TRACKS_LAYER)
internal val LIBRARY_PLACE_LAYERS = listOf(LIBRARY_PLACES_LAYER, LIBRARY_PLACES_PIN, LIBRARY_PLACES_LABEL)
internal val LIBRARY_LAYERS = LIBRARY_TRACK_LAYERS + LIBRARY_PLACE_LAYERS

val LAYER_GROUPS: List<LayerGroup> = listOf(
    LayerGroup(
        id = "hillshade",
        label = "Hillshade",
        onByDefault = true,
        layers = listOf(
            "hillshade", "hillshade_overview",
        ),
    ),
    LayerGroup(
        id = "water",
        label = "Water",
        onByDefault = true,
        layers = listOf(
            "water_polygons", "water_rivers", "water_osm_rivers",
            "water_osm_canals", "water_osm_streams", "water_osm_ditches",
            "water_osm_intermittent", "water_osm_labels",
        ),
    ),
    LayerGroup(
        id = "roads",
        label = "Roads",
        onByDefault = true,
        layers = listOf(
            "roads_tunnels_casing", "roads_tunnels_fill", "roads_light_casing",
            "roads_light_fill", "roads_osm_light_casing", "roads_osm_light_fill",
            "roads_secondary_casing", "roads_secondary_fill", "roads_primary_casing",
            "roads_primary_fill", "roads_primary_median", "roads_rail",
            "roads_bridges_casing", "roads_bridges_fill", "osm_tracks_track_casing",
            "osm_tracks_track", "osm_tracks_service_casing", "osm_tracks_service",
            // Road names go with the roads, as trail names go with Trails:
            // under Place Labels they hid with the town names and floated
            // over a map with its roads switched off.
            "labels_roads_major", "labels_roads_minor", "road_shields",
        ),
    ),
    LayerGroup(
        id = "trails",
        label = "Trails",
        onByDefault = true,
        layers = listOf(
            "trails_casing", "trails_path", "trails_footway",
            "trails_bridleway", "trails_cycleway", "trails_steps",
            "trails_other", "trails_labels", "osm_trails_casing",
            "osm_trails_bridge", "osm_trails_unpaved", "osm_trails_paved",
            "osm_trails_faint", "osm_trails_difficult", "osm_trails_steps",
            "osm_trails_oneway", "osm_trails_labels",
            "osm_pistes_downhill", "osm_pistes_nordic",
        ),
    ),
    LayerGroup(
        id = "long_trails",
        label = "Long Trails",
        onByDefault = false,
        section = LayerSection.MAP,
        layers = listOf(
            "osm_trails_route_highlight", "osm_trails_route_line", "osm_trails_route_labels",
            "osm_trails_section_markers", "osm_trails_route_hover", "osm_trails_route_hit",
        ),
    ),
    LayerGroup(
        // The id is the one the switch had while it held the places too, so a
        // saved choice carries over.
        id = "custom_tracks",
        label = "Tracks",
        onByDefault = true,
        section = LayerSection.DATA,
        // What this screen draws the library with (drawLibrary in MapScreen):
        // the switch named only the style's layers below, which the phone
        // never feeds, so turning it off hid nothing.
        layers = LIBRARY_TRACK_LAYERS + listOf(
            "custom_tracks_hit", "custom_tracks_hover", "custom_tracks_casing",
            "custom_tracks_line", "custom_tracks_line_external", "custom_tracks_arrows",
        ),
    ),
    LayerGroup(
        id = "saved_places",
        label = "Waypoints",
        onByDefault = true,
        section = LayerSection.DATA,
        carriesFrom = "custom_tracks",
        layers = LIBRARY_PLACE_LAYERS + listOf(
            // The style's place layers, where the web puts them. This screen
            // feeds neither these nor the track layers of Tracks.
            "saved_places_selected", "saved_places_selected_pin", "saved_places_icon",
            "saved_places_label",
        ),
    ),
    LayerGroup(
        id = "activity_tracks",
        label = "Activity Tracks",
        onByDefault = true,
        section = LayerSection.DATA,
        layers = listOf(
            // The routes themselves are the heatmap glow, shown and hidden
            // with this group in MapScreen; these are its hit line and the
            // selected activity's highlight.
            "activity_tracks_hit", "activity_tracks_hover",
        ),
    ),
    LayerGroup(
        id = "landcover",
        label = "Landcover",
        onByDefault = true,
        layers = listOf(
            "landcover",
        ),
    ),
    LayerGroup(
        id = "publiclands",
        label = "Public Lands",
        onByDefault = true,
        layers = listOf(
            // Drawn always: the wash, edges and names read at every zoom now.
            // One archive draws public land (master_publiclands, built by
            // the area downloads); the overlay's own copy is gone.
            "publiclands_pack_fill", "publiclands_pack_outline",
            "publiclands_pack_labels", "publiclands_pack_boundary_labels",
        ),
    ),
    LayerGroup(
        id = "buildings",
        label = "Buildings",
        onByDefault = true,
        layers = listOf(
            "buildings",
        ),
    ),
    LayerGroup(
        id = "boundaries",
        label = "Boundaries",
        onByDefault = true,
        layers = listOf(
            "boundaries_national", "boundaries_state", "boundaries_county",
            "boundaries_city",
        ),
    ),
    LayerGroup(
        // One switch for every place name: countries to towns, water bodies,
        // parks and public lands, as on the web. The park and public-land
        // names were once under no switch at all, so they stayed when every
        // other name was turned off. The id is still "labels", so a saved
        // choice carries over. A switch, unlike the other base layers (see
        // [LayerGroup.toggleable]): names cover the ground, and with them off
        // the public-land shapes and the terrain under them read whole, which
        // the maintainer asked to be able to see, as on the web.
        id = "labels",
        label = "Place Labels",
        onByDefault = true,
        section = LayerSection.MAP,
        layers = listOf(
            "labels_water_ocean", "labels_water_lakes", "labels_water_seas",
            "labels_water_gnis", "labels_place_country", "labels_place_region",
            "labels_place_locality", "labels_place_county", "labels_parks",
            // Also under Public Lands: these show only while both are on
            // (layerVisibility).
            "publiclands_pack_labels", "publiclands_pack_boundary_labels",
        ),
    ),
    LayerGroup(
        // Every icon on the map, with its name: places, water sources and
        // trailheads, road shields and long-trail logos, as on the web. The
        // id is the one it had while it held the places alone. The road
        // shields are also under Roads, which is always drawn, so this
        // switch alone decides them. A park's icon is here and its name under
        // Place Labels, as on the web.
        id = "poi_db_icons",
        label = "Icons",
        onByDefault = true,
        section = LayerSection.MAP,
        layers = listOf(
            // Trailheads have a layer of their own only so collision never
            // culls them; they are icons like the water sources beside them.
            "poi_db_icons", "poi_water_icons", "poi_trailhead_icons", "park_icons",
            "road_shields", "osm_trails_route_icons",
        ),
    ),
    LayerGroup(
        id = "contours",
        label = "Contours",
        onByDefault = true,
        layers = listOf(
            "contours_index", "contours_intermediate", "contours_labels",
        ),
    ),
    LayerGroup(
        id = "vegetation",
        label = "Vegetation",
        onByDefault = true,
        layers = listOf(
            "veg_fill", "veg_wetland_tint", "veg_tidal_tint",
            "veg_feather_veg", "veg_feather_wet", "veg_marsh",
            "veg_swamp", "veg_mangrove", "veg_orchard",
            "veg_vineyard", "veg_sand", "veg_gravel",
            "veg_scrub", "veg_tidalflat", "veg_reef",
        ),
    ),
    LayerGroup(
        id = "infrastructure",
        label = "Infrastructure",
        onByDefault = true,
        layers = listOf(
            "infra_power_minor", "infra_power_line", "infra_power_pylons",
            "infra_pipeline", "infra_pipeline_label", "infra_pipeline_beads",
            "infra_dam", "infra_levee", "infra_levee_ticks",
            "infra_rail_minor", "infra_rail_casing", "infra_rail_line",
            "infra_rail_ties",
        ),
    ),
    LayerGroup(
        id = "wildfires",
        label = "Wildfires & Smoke",
        onByDefault = false,
        section = LayerSection.MAP,
        layers = listOf(
            "wildfire_perimeter_fill", "wildfire_perimeter_line", "wildfire_points_glow",
            "wildfire_points_core", "wildfire_labels", "smoke_fill",
            "smoke_outline",
        ),
    ),
)

/**
 * Whether each layer the groups name is shown, with the groups in [hidden]
 * switched off.
 *
 * A layer in more than one group shows only while every group it is in is
 * on: the public-land names are under Public Lands and under Place Labels,
 * and turning off either one hides them. Set group by group instead, as the
 * map once was, the group listed last decided, and Place Labels being on
 * brought back the names of public land that was switched off. The web
 * decides the same way (`layerVisibility` in useLayerToggles.js).
 */
internal fun layerVisibility(hidden: Set<String>, groups: List<LayerGroup> = LAYER_GROUPS): Map<String, Boolean> {
    val shown = LinkedHashMap<String, Boolean>()
    groups.forEach { group ->
        val on = group.id !in hidden
        group.layers.forEach { id -> shown[id] = on && shown[id] != false }
    }
    return shown
}

/**
 * Show or hide every layer the groups name, as [layerVisibility] decides.
 *
 * Every layer at once rather than one group's, because a layer in two groups
 * needs both switches to decide it, so one switch changing is applied this way
 * too. Each layer is set individually and failures are swallowed per layer,
 * because the group table is a superset of any one style: a group legitimately
 * names layers that only exist once a region has been downloaded, and one
 * missing id must not stop the rest from toggling.
 */
/**
 * The visibility a layer is created with: what [applyLayerVisibility] would
 * give it. For a layer added after the style loaded, which that pass, run
 * when the style or a switch changed, never saw.
 */
internal fun visibilityOf(id: String, hidden: Set<String>): String =
    if (layerVisibility(hidden)[id] == false) org.maplibre.android.style.layers.Property.NONE
    else org.maplibre.android.style.layers.Property.VISIBLE

/** The long-trail emblem badges: under Icons, but drawn from a zoom Long Trails sets. */
internal const val BADGE_LAYER = "osm_trails_route_icons"

/**
 * The zoom the long-trail badges start at: z5 over the coloured route line
 * with Long Trails on, z13 with it off, where the trail itself is drawn
 * plainly enough to carry one. Off, from the style's own floor, they marked
 * whole ranges with emblems for someone who had turned the long trails off.
 * The web does the same (`badgeZoom` in useLayerToggles.js).
 */
internal fun badgeMinZoom(hidden: Set<String>): Float = if ("long_trails" in hidden) 13f else 5f

internal fun applyLayerVisibility(style: org.maplibre.android.maps.Style, hidden: Set<String>) {
    runCatching { style.getLayer(BADGE_LAYER)?.minZoom = badgeMinZoom(hidden) }
        .onFailure { android.util.Log.w("TracksMapLayers", "could not set the badges' zoom", it) }
    layerVisibility(hidden).forEach { (id, shown) ->
        val value = if (shown) {
            org.maplibre.android.style.layers.Property.VISIBLE
        } else {
            org.maplibre.android.style.layers.Property.NONE
        }
        runCatching {
            style.getLayer(id)?.setProperties(
                org.maplibre.android.style.layers.PropertyFactory.visibility(value)
            )
        }.onFailure { android.util.Log.w("TracksMapLayers", "could not toggle $id", it) }
    }
}
