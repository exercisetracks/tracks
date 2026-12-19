// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.map

import com.tracks.core.nav.DirectionsDoc
import com.tracks.core.nav.LineGeometry
import com.tracks.core.nav.RouteSummary
import java.time.ZoneOffset
import java.time.ZonedDateTime
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class DirectionsSheetTest {

    private val doc = DirectionsDoc(
        mode = "hiking",
        geometry = LineGeometry(coordinates = listOf(listOf(11.0, 46.0, 1000.0), listOf(11.0, 46.01, 1100.0), listOf(11.01, 46.01, 1050.0))),
        summary = RouteSummary(distanceM = 0.0, durationS = 0.0, durationSource = "tobler", ascentM = 100, descentM = 50),
        steps = emptyList(),
    )

    @Test
    fun a_trip_ending_tomorrow_names_the_day() {
        // A fixed clock, not today's: the answer must not depend on when the suite runs.
        val now = ZonedDateTime.of(2030, 1, 7, 21, 0, 0, 0, ZoneOffset.UTC)
        assertTrue(arrivalText(30 * 60.0, now).startsWith("Arrive "))
        assertTrue(!arrivalText(30 * 60.0, now).contains("Tue"))
        assertTrue(arrivalText(5 * 3600.0, now).contains("Tue"), arrivalText(5 * 3600.0, now))
    }

    @Test
    fun the_height_profile_runs_the_length_of_the_line() {
        val p = profileOf(doc)
        assertEquals(3, p.size)
        assertEquals(0.0, p[0].metres)
        assertEquals(1100.0, p[1].elevationMetres)
        assertTrue(p[2].metres > p[1].metres)
    }

    @Test
    fun a_point_along_the_line_lies_between_its_vertices() {
        val p = profileOf(doc)
        val mid = pointAlong(doc, p[1].metres / 2)
        assertEquals(11.0, mid[0], 1e-9)
        assertEquals(46.005, mid[1], 1e-6)
        assertEquals(listOf(11.0, 46.0), pointAlong(doc, -5.0))
    }

    @Test
    fun the_way_back_is_said_as_a_compass_word() {
        assertEquals("north", compassWord(359.0))
        assertEquals("northeast", compassWord(50.0))
        assertEquals("west", compassWord(270.0))
        assertEquals("northwest", compassWord(-45.0))
    }

    private val home = DirectionsViewModel.Stop(0.0, 0.0, "Home")
    private val park = DirectionsViewModel.Stop(1.0, 1.0, "Park")

    @Test
    fun a_map_tap_fills_the_first_empty_stop() {
        assertEquals(1, tapSlot(DirectionsViewModel.State(open = true, stops = listOf(home, null))))
        assertEquals(-1, tapSlot(DirectionsViewModel.State(open = true, stops = listOf(home, park))))
    }

    @Test
    fun a_map_tap_with_a_stop_field_open_moves_that_stop() {
        // "Choose on map" and a tap while retyping a filled stop both mean
        // that stop, not whichever happens to be empty.
        val st = DirectionsViewModel.State(open = true, stops = listOf(home, park, null), editing = DirectionsViewModel.Editing(0))
        assertEquals(0, tapSlot(st))
    }

    @Test
    fun a_picked_suggestion_is_a_stop_at_its_point_with_its_name() {
        val hit = com.tracks.core.api.PoiHit("≈ 110 Maple Street", "Address (estimated)", 40.001, -150.27)
        assertEquals(DirectionsViewModel.Stop(-150.27, 40.001, "≈ 110 Maple Street"), stopOf(hit))
    }

    // Three 40 px rows, 44 px apart.
    private val tops = mapOf(0 to 0f, 1 to 44f, 2 to 88f)
    private val heights = mapOf(0 to 40, 1 to 40, 2 to 40)

    @Test
    fun a_stop_held_past_its_neighbours_middle_takes_its_place() {
        assertEquals(listOf(0, 1, 2), stepped(listOf(0, 1, 2), 0, 20f, tops, heights), "not yet past")
        assertEquals(listOf(1, 0, 2), stepped(listOf(0, 1, 2), 0, 50f, tops, heights))
        assertEquals(listOf(0, 2, 1), stepped(listOf(0, 1, 2), 2, 40f, tops, heights))
    }

    @Test
    fun a_drag_crosses_one_neighbour_a_step() {
        // Flung from the top to the bottom in one move, it still goes one
        // place at a time, so every row between glides past in turn.
        assertEquals(listOf(1, 0, 2), stepped(listOf(0, 1, 2), 0, 200f, tops, heights))
    }

    @Test
    fun an_open_field_follows_its_stop_when_another_is_moved() {
        // A moved to after C: B and C each move up one, A is now last.
        assertEquals(2, movedPlace(0, from = 0, to = 2))
        assertEquals(0, movedPlace(1, from = 0, to = 2))
        assertEquals(1, movedPlace(2, from = 0, to = 2))
        // C moved to the front: A and B each move down one.
        assertEquals(1, movedPlace(0, from = 2, to = 0))
        assertEquals(0, movedPlace(2, from = 2, to = 0))
        assertEquals(3, movedPlace(3, from = 2, to = 0), "a stop beyond both is left be")
    }
}
