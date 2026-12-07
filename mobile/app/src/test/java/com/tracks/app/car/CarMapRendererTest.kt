// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.car

import android.graphics.Rect
import android.location.Location
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * The follow camera: its zoom by speed, where it puts the car when the host
 * covers part of the screen, and which way the arrow points.
 */
@RunWith(RobolectricTestRunner::class)
@Config(application = android.app.Application::class)
class CarMapRendererTest {

    @Test
    fun at_town_speeds_and_below_the_map_is_zoomed_in_close() {
        assertEquals(17.5, CarMapRenderer.zoomForSpeed(0.0))
        assertEquals(17.5, CarMapRenderer.zoomForSpeed(8.3))
    }

    @Test
    fun at_highway_speeds_the_map_opens_out_and_no_further() {
        assertEquals(15.0, CarMapRenderer.zoomForSpeed(30.5))
        assertEquals(15.0, CarMapRenderer.zoomForSpeed(45.0))
    }

    @Test
    fun between_the_two_the_zoom_falls_steadily_with_speed() {
        val z = (8..30 step 2).map { CarMapRenderer.zoomForSpeed(it.toDouble()) }
        assertTrue(z.zipWithNext().all { (a, b) -> b <= a }, z.toString())
    }

    /** Where the car is drawn: the middle of the padded box. */
    private fun puck(p: DoubleArray, w: Int, h: Int) = ((p[0] + (w - p[2])) / 2) to ((p[1] + (h - p[3])) / 2)

    @Test
    fun a_media_card_beside_the_map_moves_the_car_into_the_part_still_showing() {
        // The case a host asks for in a split screen: the left third is the
        // music player, so the car belongs in the middle of the right two.
        val (x, _) = puck(CarMapRenderer.padding(Rect(400, 0, 1200, 600), 1200, 600, CarMapRenderer.View.NorthUp), 1200, 600)
        assertEquals(800.0, x)
    }

    @Test
    fun north_up_the_car_is_in_the_middle_of_what_nothing_covers() {
        val (x, y) = puck(CarMapRenderer.padding(Rect(0, 100, 1200, 500), 1200, 600, CarMapRenderer.View.NorthUp), 1200, 600)
        assertEquals(600.0, x)
        assertEquals(300.0, y)
    }

    @Test
    fun heading_up_the_car_sits_low_so_the_road_ahead_has_the_room() {
        val (_, y) = puck(CarMapRenderer.padding(Rect(0, 0, 1200, 600), 1200, 600, CarMapRenderer.View.HeadingUp), 1200, 600)
        assertTrue(y > 400.0 && y < 500.0, "about three quarters down: $y")
    }

    @Test
    fun with_no_area_from_the_host_the_whole_screen_is_used() {
        assertTrue(CarMapRenderer.padding(null, 800, 480, CarMapRenderer.View.NorthUp).all { it == 0.0 })
    }

    @Test
    fun an_area_the_host_reports_past_the_screens_edge_is_held_to_the_screen() {
        val p = CarMapRenderer.padding(Rect(-50, -50, 2000, 2000), 800, 480, CarMapRenderer.View.NorthUp)
        assertTrue(p.all { it >= 0.0 }, p.toList().toString())
    }

    /**
     * The turn card covers the left third, and the car was drawn in the
     * middle of the screen, under it, when the host left the card in the
     * stable area.
     */
    @Test
    fun a_trips_turn_card_keeps_the_car_out_from_under_it() {
        val (x, _) = puck(CarMapRenderer.padding(Rect(0, 0, 1200, 600), 1200, 600, CarMapRenderer.View.NorthUp, card = true), 1200, 600)
        val room = 1200 * CarMapRenderer.CARD_SHARE
        assertEquals(room + (1200 - room) / 2, x, 0.001)
    }

    @Test
    fun a_host_that_made_room_for_the_card_is_not_given_more() {
        val (x, _) = puck(CarMapRenderer.padding(Rect(400, 0, 1200, 600), 1200, 600, CarMapRenderer.View.NorthUp, card = true), 1200, 600)
        assertEquals(800.0, x)
    }

    @Test
    fun a_card_the_host_puts_on_the_right_is_left_where_it_is() {
        // A right-hand-drive layout: room kept on the right is the card's.
        val (x, _) = puck(CarMapRenderer.padding(Rect(0, 0, 800, 600), 1200, 600, CarMapRenderer.View.NorthUp, card = true), 1200, 600)
        assertEquals(400.0, x)
    }

    @Test
    fun on_a_portrait_screen_the_card_takes_no_room_beside_the_map() {
        val (x, _) = puck(CarMapRenderer.padding(Rect(0, 0, 600, 1000), 600, 1000, CarMapRenderer.View.NorthUp, card = true), 600, 1000)
        assertEquals(300.0, x)
    }

    private fun fix(bearing: Float?, speed: Float?) = Location("test").apply {
        bearing?.let { this.bearing = it }
        speed?.let { this.speed = it }
    }

    /** At a standstill a fix has no bearing, and the arrow swung to north at every red light. */
    @Test
    fun standing_still_the_arrow_keeps_the_way_the_car_last_went() {
        assertEquals(90f, CarMapRenderer.headingOf(fix(bearing = null, speed = 0f), last = 90f))
        assertEquals(90f, CarMapRenderer.headingOf(fix(bearing = 300f, speed = 0.2f), last = 90f), "a crawl's bearing is noise")
        assertEquals(120f, CarMapRenderer.headingOf(fix(bearing = 120f, speed = 12f), last = 90f))
        assertNull(CarMapRenderer.headingOf(fix(bearing = null, speed = 0f), last = null))
    }

    @Test
    fun the_arrow_points_from_the_vertex_behind_to_one_a_little_ahead() {
        val along = doubleArrayOf(0.0, 10.0, 12.0, 40.0, 100.0)
        assertEquals(1 to 3, CarMapRenderer.bearingSpan(along, 11.0, 15.0))
        // At the very end, the last segment.
        assertEquals(3 to 4, CarMapRenderer.bearingSpan(along, 100.0, 15.0))
        assertEquals(0 to 1, CarMapRenderer.bearingSpan(along, -3.0, 0.0))
    }

    /**
     * The maintainer did not like the derived night map and turned it off,
     * at the cost of Google's dark-map guideline; a car at night must still
     * get the day map rather than the night one.
     */
    @Test
    fun the_car_shows_the_day_map_even_when_the_host_is_dark() {
        assertEquals(false, CarMapRenderer.nightMap(hostDark = true))
        assertEquals(false, CarMapRenderer.nightMap(hostDark = false))
    }

    // ── The overview ─────────────────────────────────────────────────────────

    /** A route 10 km due east along the equator, a vertex each kilometre: invented, at sea. */
    private val east = (0..10).map { listOf(it * 0.009, 0.0) }
    private val alongEast = DoubleArray(11) { it * 1000.0 }

    @Test
    fun the_overview_frames_the_route_still_ahead_and_the_car() {
        val b = CarMapRenderer.aheadBounds(east, alongEast, 4500.0, listOf(0.0405, 0.0003))!!
        // From the vertex behind the car (4 km) to the end, and the car itself.
        assertEquals(listOf(0.036, 0.0, 0.09, 0.0003), b.toList().map { Math.round(it * 1e6) / 1e6 })
    }

    @Test
    fun before_the_first_fix_the_overview_frames_the_whole_route() {
        val b = CarMapRenderer.aheadBounds(east, alongEast, 0.0, null)!!
        assertEquals(0.0, b[0])
        assertEquals(0.09, b[2], 1e-9)
    }

    /** Off the route the car may be outside the line's box, and must stay in the frame. */
    @Test
    fun a_car_off_the_route_widens_the_frame_to_keep_it_in() {
        val b = CarMapRenderer.aheadBounds(east, alongEast, 2000.0, listOf(0.02, -0.01))!!
        assertEquals(-0.01, b[1])
    }

    @Test
    fun a_route_with_no_points_has_nothing_to_frame() {
        assertNull(CarMapRenderer.aheadBounds(emptyList(), DoubleArray(0), 0.0, null))
    }
}
