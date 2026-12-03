// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.core.nav

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * The car's night map, derived from the day style. Checked by what a driver
 * would see: dark ground, roads lighter than it, readable labels, and
 * nothing in the style broken on the way.
 */
class NightStyleTest {

    private val day = """
        {"version":8,"sources":{"basemap":{"type":"vector","attribution":"© OpenStreetMap"}},
         "layers":[
          {"id":"background","type":"background","paint":{"background-color":"#F8F6F0"}},
          {"id":"water","type":"fill","paint":{"fill-color":"#B5D6E0","fill-opacity":0.8}},
          {"id":"woods","type":"fill","paint":{"fill-color":["match",["get","kind"],"forest","#BDD6AC","grass","#E3EDD2","#BDD6AC"]}},
          {"id":"road_casing","type":"line","paint":{"line-color":"#C21807","line-width":4}},
          {"id":"road","type":"line","paint":{"line-color":"#FFFFFF"}},
          {"id":"labels","type":"symbol","layout":{"text-field":"{name}"},"paint":{"text-color":"#333333","text-halo-color":"rgba(255,255,255,0.8)"}},
          {"id":"hills","type":"hillshade","paint":{"hillshade-shadow-color":"#000000","hillshade-highlight-color":"#FFFFFF"}},
          {"id":"imagery","type":"raster"},
          {"id":"stops","type":"line","paint":{"line-color":{"stops":[[5,"#FFFFFF"],[10,"#E8B53C"]]}}}
         ]}
    """.trimIndent()

    private val night = Json.parseToJsonElement(NightStyle.from(day)).jsonObject
    private fun paint(id: String): JsonObject =
        night["layers"]!!.jsonArray.map { it.jsonObject }.single { it["id"]!!.jsonPrimitive.content == id }["paint"]!!.jsonObject
    private fun colour(id: String, key: String) = NightStyle.parse(paint(id)[key]!!.jsonPrimitive.content)!!
    private fun lightness(c: NightStyle.Rgba) = c.hsl().third

    @Test
    fun the_land_turns_near_black() {
        assertTrue(lightness(colour("background", "background-color")) < 0.12)
    }

    @Test
    fun a_white_road_stays_lighter_than_the_land_it_crosses() {
        // Inverting everything would make it darker: the mistake this avoids.
        assertTrue(lightness(colour("road", "line-color")) > lightness(colour("background", "background-color")) + 0.25)
    }

    @Test
    fun a_casing_keeps_its_place_against_its_road() {
        // By day the red casing is darker than the white road; so by night.
        assertTrue(lightness(colour("road_casing", "line-color")) < lightness(colour("road", "line-color")))
    }

    @Test
    fun dark_labels_become_light_and_their_halos_dark() {
        assertTrue(lightness(colour("labels", "text-color")) > 0.6)
        val halo = colour("labels", "text-halo-color")
        assertTrue(lightness(halo) < 0.12)
        assertEquals(0.8, halo.a, "a halo's transparency is kept")
    }

    @Test
    fun colours_inside_expressions_and_stops_are_recoloured_and_their_labels_are_not() {
        val match = paint("woods")["fill-color"]!!.jsonArray
        assertEquals("forest", match[2].jsonPrimitive.content)
        assertTrue(lightness(NightStyle.parse(match[3].jsonPrimitive.content)!!) < 0.3)
        val stops = paint("stops")["line-color"]!!.jsonObject["stops"]!!.jsonArray
        assertTrue(stops.all { lightness(NightStyle.parse(it.jsonArray[1].jsonPrimitive.content)!!) < 0.6 })
    }

    @Test
    fun hillshade_shadows_stay_and_the_highlight_sinks_into_the_ground() {
        assertEquals("#000000", paint("hills")["hillshade-shadow-color"]!!.jsonPrimitive.content)
        assertTrue(lightness(colour("hills", "hillshade-highlight-color")) < 0.12)
    }

    @Test
    fun imagery_is_dimmed_since_it_cannot_be_recoloured() {
        assertTrue(paint("imagery")["raster-brightness-max"]!!.jsonPrimitive.content.toDouble() < 1.0)
    }

    @Test
    fun everything_but_colours_is_left_as_it_was() {
        assertEquals("0.8", paint("water")["fill-opacity"]!!.jsonPrimitive.content)
        assertEquals("4", paint("road_casing")["line-width"]!!.jsonPrimitive.content)
        assertEquals("© OpenStreetMap", night["sources"]!!.jsonObject["basemap"]!!.jsonObject["attribution"]!!.jsonPrimitive.content)
        assertEquals(9, night["layers"]!!.jsonArray.size)
    }

    @Test
    fun something_that_is_not_a_style_comes_back_unchanged() {
        assertEquals("not json", NightStyle.from("not json"))
        assertEquals("""{"version":8}""", NightStyle.from("""{"version":8}"""))
    }

    @Test
    fun the_colour_forms_styles_write_are_all_read() {
        assertEquals(NightStyle.Rgba(255, 255, 255), NightStyle.parse("#fff"))
        assertEquals(NightStyle.Rgba(18, 52, 86), NightStyle.parse("#123456"))
        assertEquals(NightStyle.Rgba(10, 20, 30, 0.5), NightStyle.parse("rgba(10, 20, 30, 0.5)"))
        assertEquals(NightStyle.Rgba(255, 0, 0), NightStyle.parse("hsl(0, 100%, 50%)"))
        assertEquals(0.0, NightStyle.parse("transparent")!!.a)
        assertNull(NightStyle.parse("forest"))
        assertNull(NightStyle.parse("#12345"))
        assertNull(NightStyle.parse("rgb(1,2)"))
    }
}
