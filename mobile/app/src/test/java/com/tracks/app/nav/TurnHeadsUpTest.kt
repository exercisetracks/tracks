// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.nav

import com.tracks.core.nav.DirectionsDoc
import com.tracks.core.nav.LineGeometry
import com.tracks.core.nav.Maneuver
import com.tracks.core.nav.NavigationSession
import com.tracks.core.nav.PhoneRouteStop
import com.tracks.core.nav.RouteStep
import com.tracks.core.nav.RouteSummary
import com.tracks.core.nav.TurnCues
import kotlin.test.Test
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/**
 * When the next turn pops up on the car's screen over another app: once per
 * turn, as it comes near. A pop-up every second would bury the music; none
 * would leave the driver with only the voice.
 */
class TurnHeadsUpTest {

    private fun doc() = DirectionsDoc(
        "car", LineGeometry(coordinates = listOf(listOf(0.0, 0.0), listOf(0.0, 0.1))),
        RouteSummary(10_000.0, 600.0, "brouter", 0, 0),
        listOf(RouteStep(Maneuver("depart"), 0, 5000.0), RouteStep(Maneuver("turn_left"), 1, 5000.0), RouteStep(Maneuver("arrive"), 1, 0.0)),
    )

    private fun state(doc: DirectionsDoc, step: Int, toStepM: Double, offRoute: Boolean = false, rerouting: Boolean = false) =
        Navigator.State(
            doc, listOf(PhoneRouteStop(0.0, 0.0), PhoneRouteStop(0.0, 0.1, "x")), "car",
            NavigationSession.Guidance(step, toStepM, 1000.0, 60.0, 0.0, listOf(0.0, 0.0), offRoute, null, false),
            rerouting = rerouting, onPhone = true,
        )

    private val near = TurnCues.thenWithinM("car") - 10

    @Test
    fun a_far_turn_does_not_pop_up() {
        assertFalse(TurnHeadsUp().due(state(doc(), 1, 2000.0)))
    }

    @Test
    fun a_turn_pops_up_once_as_it_comes_near() {
        val h = TurnHeadsUp()
        val d = doc()
        assertTrue(h.due(state(d, 1, near)))
        assertFalse(h.due(state(d, 1, near - 50)))
        assertTrue(h.due(state(d, 2, near)), "the next turn pops up in its turn")
    }

    @Test
    fun a_new_route_starts_the_count_again() {
        val h = TurnHeadsUp()
        assertTrue(h.due(state(doc(), 1, near)))
        assertTrue(h.due(state(doc(), 1, near)))
    }

    @Test
    fun off_the_route_or_rerouting_nothing_pops_up() {
        assertFalse(TurnHeadsUp().due(state(doc(), 1, near, offRoute = true)))
        assertFalse(TurnHeadsUp().due(state(doc(), 1, near, rerouting = true)))
    }
}
