// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.car

import android.graphics.Rect
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import kotlin.test.Test
import kotlin.test.assertEquals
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

    @Test
    fun the_arrow_points_from_the_vertex_behind_to_one_a_little_ahead() {
        val along = doubleArrayOf(0.0, 10.0, 12.0, 40.0, 100.0)
        assertEquals(1 to 3, CarMapRenderer.bearingSpan(along, 11.0, 15.0))
        // At the very end, the last segment.
        assertEquals(3 to 4, CarMapRenderer.bearingSpan(along, 100.0, 15.0))
        assertEquals(0 to 1, CarMapRenderer.bearingSpan(along, -3.0, 0.0))
    }
}
