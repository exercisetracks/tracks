// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.map

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.toArgb
import java.io.File
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * The phone's copies of two things the served style decides: which layers
 * draw public land, and what colour each kind is painted. Both are copied by
 * hand (LayerGroups.kt says why), so they are checked here against the built
 * style itself, backend/app/static/map_style.json — the document the phone
 * is sent.
 */
class PublicLandsStyleTest {

    private val style: JsonObject = run {
        var dir: File? = File("").absoluteFile
        while (dir != null && !File(dir, STYLE).exists()) dir = dir.parentFile
        Json.parseToJsonElement(File(dir!!, STYLE).readText()).jsonObject
    }

    private val layers = style.getValue("layers").jsonArray.map { it.jsonObject }

    /**
     * The style has changed which layers draw public land more than once
     * (one set per archive, then one archive again). A switch still naming
     * the old ids turned nothing off, and the tap sheet, which asks those
     * same layers, found no land under a finger.
     */
    @Test
    fun `the public lands switch owns every public-land layer the style draws`() {
        val drawn = layers.map { it.getValue("id").jsonPrimitive.content }.filter { it.startsWith("publiclands_") }
        val switch = LAYER_GROUPS.single { it.id == "publiclands" }.layers
        assertEquals(drawn.sorted(), switch.sorted())
    }

    /**
     * A switch naming a layer the style no longer has turns nothing off, and
     * nothing fails: the public lands' area-overlay copies stayed in two
     * switches after the style dropped them. The library layers are the
     * exception, drawn by the phone itself (drawLibrary).
     */
    @Test
    fun `every layer a switch names is one the style or the phone draws`() {
        val drawn = layers.map { it.getValue("id").jsonPrimitive.content }.toSet() + LIBRARY_LAYERS
        val named = LAYER_GROUPS.flatMap { g -> g.layers.map { "${g.id}: $it" to it } }
        assertEquals(emptyList<String>(), named.filter { (_, id) -> id !in drawn }.map { it.first })
    }

    /** The legend kept the old washes after the map changed them, so no swatch matched what it explained. */
    @Test
    fun `the legend's public-land swatches are the colours the map paints`() {
        val fill = layers.single { it.getValue("id").jsonPrimitive.content == "publiclands_pack_fill" }
            .getValue("paint").jsonObject.getValue("fill-color").jsonArray
        // ["match", ["get", "cat"], cat, colour, cat, colour, …, fallback]
        val byCat = fill.drop(2).dropLast(1).chunked(2)
            .associate { (cat, colour) -> cat.jsonPrimitive.content to colour.jsonPrimitive.content.uppercase() }
        val painted = LEGEND_PUBLIC_LANDS.map { (label, _) -> label to byCat.getValue(CATEGORY.getValue(label)) }
        val shown = LEGEND_PUBLIC_LANDS.map { (label, colour) -> label to hex(colour) }
        assertEquals(painted, shown)
    }

    private fun hex(c: Color) = "#%06X".format(c.toArgb() and 0xFFFFFF)

    private companion object {
        const val STYLE = "backend/app/static/map_style.json"

        /** Each swatch's `cat`, as the web's legend pairs them (MapLegend.jsx). */
        val CATEGORY = mapOf(
            "National Park / Monument" to "park",
            "National Forest" to "forest",
            "Wilderness Area" to "wilderness",
            "BLM public land" to "blm",
            "State public land" to "state",
            "Nature reserve" to "reserve",
            "Military land" to "military",
            "Tribal / reservation" to "tribal",
        )
    }
}
