// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.car

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** The follow camera's zoom by speed: close in town, further out on a highway. */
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
}
