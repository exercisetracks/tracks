// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.core.nav

import com.tracks.core.spec.SpecFixtures
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.decodeFromJsonElement
import kotlinx.serialization.json.jsonArray
import kotlin.test.Test
import kotlin.test.assertEquals

/** The web's wording tests (frontend/src/test/Directions.test.js), case for case. */
class DirectionsWordsTest {

    private fun step(type: String, road: Road? = null, exit: Int? = null) =
        RouteStep(Maneuver(type, exit = exit), at = 0, distanceM = 0.0, road = road)

    private fun road(name: String? = null, ref: String? = null, cls: String? = null) = Road(cls, null, name, ref)

    @Test
    fun a_road_is_named_with_its_number_and_an_unnamed_one_by_its_kind() {
        assertEquals("High Street (B1234)", DirectionsWords.roadLabel(road("High Street", "B1234")))
        assertEquals("A1 Great North Road", DirectionsWords.roadLabel(road("A1 Great North Road", "A1")))
        assertEquals("I 90", DirectionsWords.roadLabel(road(ref = "I 90", cls = "motorway")))
        assertEquals("the track", DirectionsWords.roadLabel(road(cls = "track")))
        assertEquals("", DirectionsWords.roadLabel(road(cls = "residential")))
    }

    @Test
    fun steps_read_as_the_web_reads_them() {
        assertEquals("Turn left onto Monroe Avenue", DirectionsWords.stepText(step("turn_left", road("Monroe Avenue"))))
        assertEquals("Bear right onto the trail", DirectionsWords.stepText(step("turn_slight_right", road(cls = "path"))))
        assertEquals("Turn sharp left", DirectionsWords.stepText(step("turn_sharp_left", road(cls = "residential"))))
        assertEquals("At the roundabout, take the 3rd exit onto Via Roma",
            DirectionsWords.stepText(step("roundabout", road("Via Roma"), exit = 3)))
        assertEquals("1st", DirectionsWords.ordinal(1))
        assertEquals("12th", DirectionsWords.ordinal(12))
        assertEquals("22nd", DirectionsWords.ordinal(22))
        assertEquals("Start on Main Street", DirectionsWords.stepText(step("depart", road("Main Street"))))
        assertEquals("Arrive at Trailhead", DirectionsWords.stepText(step("arrive"), arriveAt = "Trailhead"))
    }

    /**
     * The car's card wraps a sentence to three lines on a narrow card and
     * shrinks its text to fit; the arrow beside it already says which way.
     */
    @Test
    fun the_car_card_names_the_road_and_leaves_the_turn_to_the_arrow() {
        assertEquals("Monroe Avenue", DirectionsWords.cardText(step("turn_left", road("Monroe Avenue"))))
        assertEquals("High Street", DirectionsWords.cardText(step("keep_right", road("High Street", "B1234"))))
        assertEquals("I 90", DirectionsWords.cardText(step("turn_slight_right", road(ref = "I 90", cls = "motorway"))))
        assertEquals("Main Street", DirectionsWords.cardText(step("depart", road("Main Street"))))
        assertEquals("Trailhead", DirectionsWords.cardText(step("arrive"), arriveAt = "Trailhead"))
        assertEquals("Arrive", DirectionsWords.cardText(step("arrive")))
    }

    @Test
    fun the_car_card_keeps_the_words_no_arrow_can_show() {
        assertEquals("3rd exit onto Via Roma", DirectionsWords.cardText(step("roundabout", road("Via Roma"), exit = 3)))
        assertEquals("Take the 2nd exit", DirectionsWords.cardText(step("roundabout", exit = 2)))
        assertEquals("Exit onto Via Roma", DirectionsWords.cardText(step("roundabout", road("Via Roma"))))
        assertEquals("Turn left onto the track", DirectionsWords.cardText(step("turn_left", road(cls = "track"))))
        assertEquals("Turn sharp left", DirectionsWords.cardText(step("turn_sharp_left", road(cls = "residential"))))
        assertEquals("Take the exit on the right",
            DirectionsWords.cardText(step("off_ramp_right", road(cls = "motorway_link"))))
        assertEquals("Start", DirectionsWords.cardText(step("depart")))
    }

    @Test
    fun every_maneuver_the_goldens_hold_has_its_own_words() {
        val json = Json { ignoreUnknownKeys = true }
        val unworded = SpecFixtures.load("navigation")["cases"]!!.jsonArray
            .flatMap { json.decodeFromJsonElement<DirectionsDoc>(it.jsonObjectOf("expected")).steps }
            .filter { DirectionsWords.stepText(it).startsWith("Continue") && it.maneuver.type != "straight" }
        assertEquals(emptyList(), unworded)
    }

    private fun kotlinx.serialization.json.JsonElement.jsonObjectOf(key: String) =
        (this as kotlinx.serialization.json.JsonObject)[key]!!

    @Test
    fun times_and_lengths_are_rounded_as_the_web_rounds_them() {
        assertEquals("< 1 min", DirectionsWords.travel(20.0))
        assertEquals("12 min", DirectionsWords.travel(12 * 60 + 10.0))
        assertEquals("1 h 25 min", DirectionsWords.travel(85 * 60.0))
        assertEquals("2 h", DirectionsWords.travel(2 * 3600.0))
        assertEquals("1 d 2 h", DirectionsWords.travel(26 * 3600.0))
        assertEquals("3h 11m", DirectionsWords.travelShort(191 * 60.0))
        assertEquals("47m", DirectionsWords.travelShort(47 * 60.0))
        assertEquals("2h", DirectionsWords.travelShort(2 * 3600.0))
        assertEquals("<1m", DirectionsWords.travelShort(10.0))
        assertEquals("230 m", DirectionsWords.leg(234.0, false))
        assertEquals("10 m", DirectionsWords.leg(4.0, false))
        assertEquals("2.3 km", DirectionsWords.leg(2345.0, false))
        assertEquals("23 km", DirectionsWords.leg(23456.0, false))
        assertEquals("330 ft", DirectionsWords.leg(100.0, true))
        assertEquals("2.0 mi", DirectionsWords.leg(3218.7, true))
    }
}
