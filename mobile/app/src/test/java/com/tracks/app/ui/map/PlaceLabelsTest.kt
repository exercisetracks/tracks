// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.map

import java.io.File
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * One switch, Place Labels, for every place name on the map, park and
 * public-land names included, as on the web (`useLayerToggles.js`). Checked
 * against the built style, backend/app/static/map_style.json, the document
 * the phone is sent.
 */
class PlaceLabelsTest {

    private val layers = run {
        var dir: File? = File("").absoluteFile
        while (dir != null && !File(dir, STYLE).exists()) dir = dir.parentFile
        Json.parseToJsonElement(File(dir!!, STYLE).readText()).jsonObject
            .getValue("layers").jsonArray.map { it.jsonObject }
    }

    // The style's public-land names, whichever archives it draws them from:
    // a list kept here went stale when the style dropped one.
    private val publicLandNames = layers
        .filter { it.getValue("type").jsonPrimitive.content == "symbol" }
        .map { it.getValue("id").jsonPrimitive.content }
        .filter { it.startsWith("publiclands_") }

    /**
     * The park and public-land names were under no switch, so they stayed on
     * the map with every label turned off. Any label or icon layer a switch
     * does not name stays drawn whatever the switches say.
     */
    @Test
    fun `every label and icon layer in the style answers to some switch`() {
        val switched = LAYER_GROUPS.flatMap { it.layers }.toSet()
        val loose = layers
            .filter { it.getValue("type").jsonPrimitive.content == "symbol" }
            .map { it.getValue("id").jsonPrimitive.content }
            .filterNot { it in switched }
        assertEquals(emptyList<String>(), loose)
    }

    /**
     * Public Lands has no switch now, so its names answer to Place Labels
     * alone: turning the names off leaves the wash and its edges, as on the
     * web. A name that ignored the switch would float over everything.
     */
    @Test
    fun `a public-land name follows Place Labels and the wash stays`() {
        assertTrue(publicLandNames.isNotEmpty())
        val off = layerVisibility(LayerChoices.hidden(setOf("labels=0", "publiclands=0")))
        val on = layerVisibility(LayerChoices.hidden(setOf("publiclands=0")))
        publicLandNames.forEach { id ->
            assertFalse(id, off.getValue(id))
            assertTrue(id, on.getValue(id))
        }
        assertTrue(off.getValue("publiclands_pack_fill"))
    }

    /**
     * The icons were three layers of places; road shields and long-trail
     * logos stayed on with them switched off, as on the web before it.
     */
    @Test
    fun `Icons hides every icon, road shields and long-trail logos included`() {
        val off = layerVisibility(setOf("poi_db_icons"))
        listOf("poi_db_icons", "poi_water_icons", "poi_trailhead_icons", "park_icons",
            "road_shields", "osm_trails_route_icons")
            .forEach { assertFalse(it, off.getValue(it)) }
        // A park's name is a place label, and stays.
        assertTrue(off.getValue("labels_parks"))
        assertTrue(layerVisibility(emptySet()).getValue("osm_trails_route_icons"))
    }

    /**
     * With Long Trails off the badges still marked whole ranges with emblems,
     * from the style's own floor; as on the web, they now wait for z13.
     */
    @Test
    fun `the long-trail badges wait for z13 with Long Trails off`() {
        assertEquals(13f, badgeMinZoom(LayerChoices.hidden(emptySet())), 0f)
        assertEquals(5f, badgeMinZoom(LayerChoices.hidden(setOf("long_trails=1"))), 0f)
    }

    /**
     * The phone had the group but no switch for it, so the names could not
     * be turned off to see the land under them, as they can on the web.
     */
    @Test
    fun `the layer sheet offers Place Labels as a switch`() {
        assertTrue(TOGGLEABLE_GROUPS.any { it.id == "labels" && it.label == "Place Labels" })
    }

    /**
     * Under Place Labels, road names hid with the town names and stayed on
     * a map whose roads were switched off.
     */
    @Test
    fun `road names follow Roads`() {
        assertFalse(layerVisibility(setOf("roads")).getValue("labels_roads_major"))
        assertTrue(layerVisibility(setOf("labels")).getValue("labels_roads_major"))
        assertFalse(layerVisibility(setOf("roads")).getValue("labels_roads_minor"))
        assertTrue(layerVisibility(setOf("labels")).getValue("labels_roads_minor"))
    }

    /** A route number left floating on a map with its roads switched off. */
    @Test
    fun `highway shields follow Roads`() {
        assertFalse(layerVisibility(setOf("roads")).getValue("road_shields"))
        assertTrue(layerVisibility(setOf("labels")).getValue("road_shields"))
    }

    private companion object {
        const val STYLE = "backend/app/static/map_style.json"

    }
}
