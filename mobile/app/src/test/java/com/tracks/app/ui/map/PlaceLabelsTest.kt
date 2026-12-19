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
            // The long-trail badges are under no switch on purpose, on both
            // clients: they mark where the long trails run with the coloured
            // lines off, and collision keeps them sparse.
            .filterNot { it in switched || it == "osm_trails_route_icons" }
        assertEquals(emptyList<String>(), loose)
    }

    /**
     * The public-land names are under Public Lands and under Place Labels.
     * Applied group by group, the group listed last won, so with Place Labels
     * on the names of switched-off public land came back, floating over
     * ground with no wash under them.
     */
    @Test
    fun `a public-land name shows only while both Public Lands and Place Labels are on`() {
        for ((publicLands, labels, want) in listOf(
            Triple(true, true, true), Triple(false, true, false),
            Triple(true, false, false), Triple(false, false, false),
        )) {
            val shown = layerVisibility(switchedOff(publicLands = publicLands, labels = labels))
            assertTrue(publicLandNames.isNotEmpty())
            publicLandNames.forEach { id ->
                assertEquals("$id, Public Lands $publicLands, Place Labels $labels", want, shown.getValue(id))
            }
        }
        // The wash and the band follow Public Lands alone.
        assertTrue(layerVisibility(switchedOff(publicLands = true, labels = false)).getValue("publiclands_pack_fill"))
        assertFalse(layerVisibility(switchedOff(publicLands = false, labels = true)).getValue("publiclands_pack_fill"))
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

    private fun switchedOff(publicLands: Boolean, labels: Boolean): Set<String> = buildSet {
        if (!publicLands) add("publiclands")
        if (!labels) add("labels")
    }

    private companion object {
        const val STYLE = "backend/app/static/map_style.json"

    }
}
