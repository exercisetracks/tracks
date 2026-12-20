// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.core.gpx

import com.tracks.core.spec.GPX_ICONS
import com.tracks.core.spec.GPX_SYMBOLS
import com.tracks.core.spec.GpxLimits
import com.tracks.core.spec.SpecFixtures
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlin.io.encoding.Base64
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertTrue

/**
 * A GPX file imported on the phone, offline, becomes what the server makes of
 * it when the web imports it: the same tracks, places, names, notes, colours,
 * icons and collection. The cases and the server's answers are
 * spec/fixtures/gpx_import.json (spec/make_gpx_import_fixtures.py).
 */
class GpxImportFixtureTest {
    private val cases = SpecFixtures.load("gpx_import")["cases"]!!.jsonArray.map { it.jsonObject }

    private fun bytes(c: JsonObject): ByteArray =
        c["gpx_b64"]?.let { Base64.decode(it.jsonPrimitive.content) } ?: c["gpx"]!!.jsonPrimitive.content.encodeToByteArray()

    private fun str(e: JsonElement?) = if (e == null || e is JsonNull) null else e.jsonPrimitive.contentOrNull
    private fun num(e: JsonElement?) = if (e == null || e is JsonNull) null else e.jsonPrimitive.doubleOrNull

    private fun expected(p: JsonObject) = GpxImport.Plan(
        collection = str(p["collection"]),
        tracks = p["tracks"]!!.jsonArray.map { it.jsonObject }.map { t ->
            GpxImport.Track(
                str(t["name"])!!, str(t["notes"]), str(t["color"]), str(t["sport"])!!,
                t["coords"]!!.jsonArray.map { c -> c.jsonArray.map(::num) },
            )
        },
        places = p["places"]!!.jsonArray.map { it.jsonObject }.map { w ->
            GpxImport.Place(
                str(w["name"])!!, str(w["notes"]), str(w["color"]), str(w["icon"])!!,
                num(w["lat"])!!, num(w["lng"])!!, num(w["ele"]),
            )
        },
        dropped = p["dropped"]!!.jsonPrimitive.intOrNull!!,
    )

    @Test
    fun each_fixture_file_becomes_what_the_server_made_of_it() {
        for (c in cases) {
            val name = c["name"]!!.jsonPrimitive.content
            val filename = c["filename"]!!.jsonPrimitive.content
            if (c["error"] != null) {
                assertFailsWith<GpxImport.GpxException>(name) { GpxImport.plan(GpxImport.read(bytes(c)), filename) }
            } else {
                assertEquals(expected(c["plan"]!!.jsonObject), GpxImport.plan(GpxImport.read(bytes(c)), filename), name)
            }
        }
    }

    @Test
    fun a_file_past_the_limits_is_cut_down_and_says_how_much() {
        // Every phone keeps every place; the rest is reported, not synced.
        val wpts = (0 until GpxLimits.PLACES + 3).joinToString("") { """<wpt lat="10" lon="${-150 + it * 1e-5}"/>""" }
        val plan = GpxImport.plan(GpxImport.read("<gpx>$wpts</gpx>".encodeToByteArray()), "many.gpx")
        assertEquals(GpxLimits.PLACES, plan.places.size)
        assertEquals(3, plan.dropped)
    }

    @Test
    fun every_symbol_names_an_icon_a_place_can_have() {
        assertTrue(GPX_ICONS.containsAll(GPX_SYMBOLS.values))
    }

    @Test
    fun an_entity_the_file_never_declared_is_refused_not_guessed() {
        // As ElementTree refuses it; a reader that kept "&nbsp;" literally
        // would import a file the web cannot.
        assertFailsWith<GpxImport.GpxException> {
            GpxImport.read("""<gpx><wpt lat="1" lon="1"><name>a&nbsp;b</name></wpt></gpx>""".encodeToByteArray())
        }
    }
}
