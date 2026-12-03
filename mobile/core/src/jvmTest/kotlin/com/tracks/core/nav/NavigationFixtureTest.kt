// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.core.nav

import com.tracks.core.parse.PyMath
import com.tracks.core.spec.SpecFixtures
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.decodeFromJsonElement
import kotlinx.serialization.json.double
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/**
 * Replays spec/fixtures/navigation.json, which the server's navigation
 * modules wrote: the phone's offline directions must be the document the
 * server would have sent for the same BRouter answer.
 */
class NavigationFixtureTest {

    private val fx = SpecFixtures.load("navigation")
    private val json = Json { ignoreUnknownKeys = true }

    private val cases = fx["cases"]!!.jsonArray.map { it.jsonObject }
    private fun case(name: String) = cases.first { it["name"]!!.jsonPrimitive.content == name }
    private fun expectedDoc(c: JsonObject): DirectionsDoc = json.decodeFromJsonElement(c["expected"]!!)

    @Test
    fun every_recorded_answer_builds_the_servers_document() {
        assertTrue(cases.size >= 6, "cases")
        for (c in cases) {
            val name = c["name"]!!.jsonPrimitive.content
            val built = DirectionSteps.build(c["brouter"]!!.jsonObject, c["mode"]!!.jsonPrimitive.content)
            val expected = expectedDoc(c)
            assertEquals(expected.summary, built.summary, name)
            assertEquals(expected.steps.size, built.steps.size, "$name: step count")
            expected.steps.zip(built.steps).forEachIndexed { k, (e, b) -> assertEquals(e, b, "$name: step $k") }
            assertEquals(expected.geometry, built.geometry, name)
        }
    }

    @Test
    fun steps_are_named_from_the_lines_beside_them() {
        val named = fx["names"]!!.jsonArray.map { it.jsonObject }
        assertTrue(named.isNotEmpty())
        for (n in named) {
            val name = n["case"]!!.jsonPrimitive.content
            val doc = expectedDoc(case(name))
            val lines = n["lines"]!!.jsonArray.map { l ->
                val o = l.jsonObject
                StepNames.Line(
                    name = o["name"]?.takeIf { it !is JsonNull }?.jsonPrimitive?.content,
                    ref = o["ref"]?.takeIf { it !is JsonNull }?.jsonPrimitive?.content,
                    coords = o["coords"]!!.jsonArray.map { p -> p.jsonArray.map { it.jsonPrimitive.double } },
                )
            }
            val picks = StepNames.samples(doc)
            val want = n["samples"]!!.jsonArray.map { it.jsonArray }
            assertEquals(want.size, picks.size, "$name: samples")
            picks.zip(want).forEach { (p, w) ->
                assertEquals(w[0].jsonPrimitive.int, p.step, name)
                assertEquals(w[1].jsonPrimitive.double, PyMath.round(p.lng, 7), "$name: lng")
                assertEquals(w[2].jsonPrimitive.double, PyMath.round(p.lat, 7), "$name: lat")
                assertEquals(w[3].jsonPrimitive.double, PyMath.round(p.bearing, 3), "$name: bearing")
            }
            val out = StepNames.assign(doc, picks) { _, _ -> lines }
            n["expected"]!!.jsonArray.forEachIndexed { k, e ->
                val road = out.steps[k].road
                if (e is JsonNull) {
                    assertEquals(null, road, "$name: step $k")
                } else {
                    val o = e.jsonObject
                    assertEquals(o["name"]?.takeIf { it !is JsonNull }?.jsonPrimitive?.content, road?.name, "$name: step $k name")
                    assertEquals(o["ref"]?.takeIf { it !is JsonNull }?.jsonPrimitive?.content, road?.ref, "$name: step $k ref")
                }
            }
        }
    }

    @Test
    fun a_straight_step_along_the_same_road_folds_into_the_one_before() {
        val c = fx["continuations"]!!.jsonObject
        val base = expectedDoc(case(c["case"]!!.jsonPrimitive.content))
        val steps: List<RouteStep> = json.decodeFromJsonElement(c["steps"]!!)
        val want: List<RouteStep> = json.decodeFromJsonElement(c["expected"]!!)
        assertTrue(want.size < steps.size, "the fixture folds something")
        assertEquals(want, StepNames.dropContinuations(base.copy(steps = steps)).steps)
    }

    @Test
    fun the_generic_pace_curves_match() {
        for (row in fx["curves"]!!.jsonArray.map { it.jsonArray }) {
            val mode = row[0].jsonPrimitive.content
            val g = row[1].jsonPrimitive.double
            assertEquals(row[2].jsonPrimitive.double, PyMath.round(RoutePace.genericPace(mode, g), 9), "$mode $g")
            assertEquals(row[3].jsonPrimitive.int, RoutePace.gradeBin(mode, g), "$mode $g bin")
        }
    }

    @Test
    fun routes_are_priced_from_a_pace_model_as_the_server_prices_them() {
        val paced = fx["pace"]!!.jsonArray.map { it.jsonObject }
        assertTrue(paced.size >= 4)
        for (p in paced) {
            val name = p["case"]!!.jsonPrimitive.content
            val c = case(name)
            val model: PaceModel = json.decodeFromJsonElement(p["model"]!!)
            val out = RoutePace.apply(expectedDoc(c), c["brouter"]!!.jsonObject, model)
            val e = p["expected"]!!.jsonObject
            assertEquals(e["duration_s"]!!.jsonPrimitive.double, out.summary.durationS, "$name ${model.source}")
            assertEquals(e["duration_source"]!!.jsonPrimitive.content, out.summary.durationSource, name)
            assertEquals(e["steps"]!!.jsonArray.map { it.jsonPrimitive.double }, out.steps.map { it.durationS }, "$name ${model.source}")
        }
    }

    @Test
    fun saved_tracks_are_priced_from_their_profiles_as_the_server_prices_them() {
        val goldens = fx["profiles"]!!.jsonArray.map { it.jsonObject }
        assertTrue(goldens.size >= 6)
        for (g in goldens) {
            val mode = g["mode"]!!.jsonPrimitive.content
            val model: PaceModel? = (g["model"] as? kotlinx.serialization.json.JsonObject)?.let { json.decodeFromJsonElement(it) }
            // Metres as the server makes them: d_km * 1000, the same product.
            val points = g["points"]!!.jsonArray.map { p ->
                val o = p.jsonObject
                (o["d_km"]!!.jsonPrimitive.double * 1000) to (o["ele_m"] as? kotlinx.serialization.json.JsonPrimitive)?.doubleOrNull
            }
            assertEquals(g["expected"]!!.jsonPrimitive.double, RoutePace.profileSeconds(points, mode, model), "$mode ${model?.source}")
        }
    }

    @Test
    fun the_phone_assembles_a_brouter_answer_as_the_server_does() {
        val p = fx["pace"]!!.jsonArray.first().jsonObject
        val c = case(p["case"]!!.jsonPrimitive.content)
        val model: PaceModel = json.decodeFromJsonElement(p["model"]!!)
        val text = c["brouter"]!!.toString()
        val doc = OfflineDirections.assemble(text, c["mode"]!!.jsonPrimitive.content, model, { _, _ -> emptyList() })
        assertEquals(RoutePace.apply(expectedDoc(c), c["brouter"]!!.jsonObject, model), doc)
        // The kept models read back as they were sent.
        val kept = mapOf("hiking" to model, "cycling" to null)
        assertEquals(kept, OfflineDirections.decodePace(OfflineDirections.encodePace(kept)))
    }

    @Test
    fun car_routes_keep_brouters_times() {
        val c = case("car over a pass, through a roundabout")
        val doc = expectedDoc(c)
        assertEquals(doc, RoutePace.apply(doc, c["brouter"]!!.jsonObject, RoutePace.TOBLER))
    }
}

/** The `tiles` section: the phone's MVT reader against the server's decoder. */
class VectorTileFixtureTest {

    private val t = SpecFixtures.load("navigation")["tiles"]!!.jsonObject
    private val bytes = java.util.Base64.getDecoder().decode(t["tile"]!!.jsonPrimitive.content)
    private val z = t["z"]!!.jsonPrimitive.int
    private val x = t["x"]!!.jsonPrimitive.int
    private val y = t["y"]!!.jsonPrimitive.int

    @Test
    fun a_tiles_road_lines_read_as_the_server_reads_them() {
        val got = VectorTile.lines(bytes, "roads", z, x, y)
        val want = t["lines"]!!.jsonArray.map { it.jsonObject }
        assertEquals(want.size, got.size, "lines (the railway and the point are not lines)")
        got.zip(want).forEach { (g, w) ->
            val (line, box) = g
            assertEquals(w["name"]?.takeIf { it !is JsonNull }?.jsonPrimitive?.content, line.name)
            assertEquals(w["ref"]?.takeIf { it !is JsonNull }?.jsonPrimitive?.content, line.ref)
            val coords = w["coords"]!!.jsonArray.map { p -> p.jsonArray.map { it.jsonPrimitive.double } }
            assertEquals(coords.size, line.coords.size)
            coords.zip(line.coords).forEach { (a, b) ->
                // Mercator's atan(sinh) may differ from Python's libm in the last bit.
                assertTrue(kotlin.math.abs(a[0] - b[0]) < 1e-12 && kotlin.math.abs(a[1] - b[1]) < 1e-12, "$a vs $b")
            }
            val wantBox = w["bbox"]!!.jsonArray.map { it.jsonPrimitive.double }
            wantBox.zip(box.toList()).forEach { (a, b) -> assertTrue(kotlin.math.abs(a - b) < 1e-12) }
        }
    }

    @Test
    fun a_polygon_keeps_its_rings_and_every_kind_of_value() {
        val layer = VectorTile.layer(bytes, "landuse")!!
        assertEquals(t["extent"]!!.jsonPrimitive.int, layer.extent)
        val want = t["polygons"]!!.jsonArray.map { it.jsonObject }
        assertEquals(want.size, layer.features.size)
        layer.features.zip(want).forEach { (f, w) ->
            assertEquals(VectorTile.POLYGON, f.type)
            val rings = w["rings"]!!.jsonArray.map { r -> r.jsonArray.map { p -> p.jsonArray.map { it.jsonPrimitive.int } } }
            assertEquals(rings, f.parts.map { r -> r.map { it.toList() } })
            val p = w["properties"]!!.jsonObject
            assertEquals(p["cat"]!!.jsonPrimitive.content, f.properties["cat"])
            assertEquals(p["name"]!!.jsonPrimitive.content, f.properties["name"])
            assertEquals(p["min_zoom"]!!.jsonPrimitive.int.toLong(), f.properties["min_zoom"])
            assertEquals(p["share"]!!.jsonPrimitive.double, f.properties["share"])
            assertEquals(p["big"]!!.jsonPrimitive.content.toLong(), f.properties["big"])
            assertEquals(false, f.properties["open"])
        }
    }

    @Test
    fun a_layer_the_tile_lacks_is_none() {
        assertEquals(null, VectorTile.layer(bytes, "trails"))
    }
}
