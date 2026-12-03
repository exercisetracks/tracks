// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.car

import com.tracks.core.nav.DirectionsDoc
import com.tracks.core.nav.LineGeometry
import com.tracks.core.nav.Maneuver
import com.tracks.core.nav.RouteStep
import com.tracks.core.nav.RouteSummary
import kotlin.math.abs
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/**
 * The host's test drive: where along the route the invented car is, and
 * how fast it goes. A drive that jumped, ran off the line or crawled would
 * make the guidance look wrong when it is the test that is.
 */
class CarAutoDriveTest {

    private val dLat = 1.0 / 111_194.9
    private fun north(m: Double) = 46.0 + m * dLat

    private val doc = DirectionsDoc(
        "car",
        LineGeometry(coordinates = (0..10).map { listOf(11.0, north(it * 100.0)) }),
        RouteSummary(1000.0, 100.0, "brouter", 0, 0),
        listOf(
            // A town stretch at 10 m/s, then one priced at no time at all.
            RouteStep(Maneuver("depart"), 0, 500.0, null, 50.0),
            RouteStep(Maneuver("turn_left"), 5, 500.0, null, 0.0),
            RouteStep(Maneuver("arrive"), 10, 0.0),
        ),
    )
    private val route = CarAutoDrive.Route(doc)

    @Test
    fun the_car_moves_along_the_line_between_its_points() {
        val p = route.pointAt(250.0)
        assertEquals(11.0, p[0], 1e-9)
        assertTrue(abs(p[1] - north(250.0)) < 1e-6, "${p[1]} vs ${north(250.0)}")
    }

    @Test
    fun it_starts_at_the_beginning_and_stops_at_the_end() {
        assertEquals(listOf(11.0, north(0.0)), route.pointAt(-5.0))
        assertEquals(listOf(11.0, north(1000.0)), route.pointAt(5000.0))
        assertEquals(1000.0, route.length, 1.0)
    }

    @Test
    fun each_stretch_is_driven_at_the_speed_it_was_priced_at() {
        assertEquals(10.0, route.speedAt(100.0), 1e-9)
    }

    @Test
    fun a_stretch_with_no_time_takes_the_routes_average() {
        assertEquals(10.0, route.speedAt(700.0), 1e-9)
    }

    @Test
    fun the_speed_is_held_to_what_a_car_might_do() {
        val silly = doc.copy(
            summary = doc.summary.copy(durationS = null),
            steps = listOf(RouteStep(Maneuver("depart"), 0, 1000.0, null, 1.0), RouteStep(Maneuver("arrive"), 10, 0.0)),
        )
        assertEquals(CarAutoDrive.MAX_MPS, CarAutoDrive.Route(silly).speedAt(10.0))
        val none = silly.copy(steps = listOf(RouteStep(Maneuver("depart"), 0, 1000.0), RouteStep(Maneuver("arrive"), 10, 0.0)))
        assertEquals(CarAutoDrive.DEFAULT_MPS, CarAutoDrive.Route(none).speedAt(10.0))
    }
}
