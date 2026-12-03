// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.car

import androidx.car.app.model.Distance
import androidx.car.app.navigation.model.Maneuver as CarManeuver
import androidx.car.app.navigation.model.MessageInfo
import androidx.car.app.navigation.model.RoutingInfo
import com.tracks.app.nav.Navigator
import com.tracks.core.nav.DirectionsDoc
import com.tracks.core.nav.LineGeometry
import com.tracks.core.nav.Maneuver
import com.tracks.core.nav.NavigationSession
import com.tracks.core.nav.PhoneRouteStop
import com.tracks.core.nav.Road
import com.tracks.core.nav.RouteStep
import com.tracks.core.nav.RouteSummary
import java.time.ZonedDateTime
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertNotEquals
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/**
 * What the car's turn card and the host's trip say for each state of a
 * guided trip, and how distances are rounded for a driver. On an invented
 * 2 km drive: 150 m to a right turn, then 1850 m to the end.
 */
@RunWith(RobolectricTestRunner::class)
@Config(application = android.app.Application::class)
class CarGuidanceTest {

    private val guidance = CarGuidance { false }
    private val now = ZonedDateTime.now()

    private val doc = DirectionsDoc(
        "car",
        LineGeometry(coordinates = (0..20).map { listOf(11.0, 46.0 + it * 0.0009) }),
        RouteSummary(2000.0, 180.0, "brouter", 0, 0),
        listOf(
            RouteStep(Maneuver("depart"), 0, 150.0, Road(name = "Mill Lane"), 15.0),
            RouteStep(Maneuver("turn_right"), 2, 1850.0, Road(name = "Long Road"), 165.0),
            RouteStep(Maneuver("arrive"), 20, 0.0),
        ),
    )

    private val stops = listOf(PhoneRouteStop(11.0, 46.0, null), PhoneRouteStop(11.0, 46.018, "the depot"))

    private fun guided(
        step: Int = 1,
        toStepM: Double = 120.0,
        remainingM: Double = 1970.0,
        remainingS: Double? = 177.0,
        offRoute: Boolean = false,
        wayBack: NavigationSession.WayBack? = null,
        arrived: Boolean = false,
    ) = NavigationSession.Guidance(step, toStepM, remainingM, remainingS, 30.0, listOf(11.0, 46.0003), offRoute, wayBack, arrived)

    private fun state(g: NavigationSession.Guidance? = guided(), rerouting: Boolean = false, d: DirectionsDoc = doc) =
        Navigator.State(d, stops, "car", g, rerouting, onPhone = true)

    // ── Distances ────────────────────────────────────────────────────────────

    @Test
    fun a_distance_is_rounded_to_what_a_driver_can_read_at_a_glance() {
        assertEquals(CarGuidance.Shown(40.0, Distance.UNIT_METERS), CarGuidance.shown(42.0, false))
        assertEquals(CarGuidance.Shown(300.0, Distance.UNIT_METERS), CarGuidance.shown(287.0, false))
        assertEquals(CarGuidance.Shown(800.0, Distance.UNIT_METERS), CarGuidance.shown(820.0, false))
        assertEquals(CarGuidance.Shown(4.3, Distance.UNIT_KILOMETERS_P1), CarGuidance.shown(4260.0, false))
        assertEquals(CarGuidance.Shown(12.0, Distance.UNIT_KILOMETERS), CarGuidance.shown(12_400.0, false))
    }

    @Test
    fun a_distance_that_rounds_up_to_a_kilometre_is_shown_in_kilometres() {
        // 960 m rounds to 1000 m, which reads better as "1.0 km".
        assertEquals(CarGuidance.Shown(1.0, Distance.UNIT_KILOMETERS_P1), CarGuidance.shown(960.0, false))
    }

    @Test
    fun imperial_distances_are_feet_close_in_and_miles_further_out() {
        assertEquals(CarGuidance.Shown(70.0, Distance.UNIT_FEET), CarGuidance.shown(20.0, true))
        assertEquals(CarGuidance.Shown(350.0, Distance.UNIT_FEET), CarGuidance.shown(100.0, true))
        assertEquals(CarGuidance.Shown(0.6, Distance.UNIT_MILES_P1), CarGuidance.shown(1000.0, true))
        assertEquals(CarGuidance.Shown(25.0, Distance.UNIT_MILES), CarGuidance.shown(40_000.0, true))
    }

    @Test
    fun a_negative_distance_is_shown_as_zero_not_as_a_minus() {
        assertEquals(CarGuidance.Shown(0.0, Distance.UNIT_METERS), CarGuidance.shown(-3.0, false))
    }

    // ── Maneuvers ────────────────────────────────────────────────────────────

    @Test
    fun a_roundabout_with_its_exit_counted_is_enter_and_exit_in_its_direction() {
        assertEquals(CarManeuver.TYPE_ROUNDABOUT_ENTER_AND_EXIT_CCW, CarGuidance.maneuverType("roundabout", 2, false))
        assertEquals(CarManeuver.TYPE_ROUNDABOUT_ENTER_AND_EXIT_CW, CarGuidance.maneuverType("roundabout", 2, true))
    }

    @Test
    fun a_roundabout_without_an_exit_is_only_entered_since_that_type_needs_no_number() {
        assertEquals(CarManeuver.TYPE_ROUNDABOUT_ENTER_CCW, CarGuidance.maneuverType("roundabout", null, null))
        assertEquals(CarManeuver.TYPE_ROUNDABOUT_ENTER_CW, CarGuidance.maneuverType("roundabout", null, true))
    }

    @Test
    fun every_maneuver_word_has_a_car_type_and_an_unknown_word_does_not_crash() {
        val words = listOf(
            "depart", "arrive", "straight", "turn_left", "turn_right", "turn_slight_left", "turn_slight_right",
            "turn_sharp_left", "turn_sharp_right", "keep_left", "keep_right", "u_turn_left", "u_turn_right",
            "off_ramp_left", "off_ramp_right", "roundabout",
        )
        for (w in words) assertNotEquals(CarManeuver.TYPE_UNKNOWN, CarGuidance.maneuverType(w, null, null), w)
        assertEquals(CarManeuver.TYPE_UNKNOWN, CarGuidance.maneuverType("fork_left", null, null))
    }

    @Test
    fun a_roundabout_step_reaches_the_car_with_its_exit_number() {
        val d = doc.copy(
            steps = listOf(
                RouteStep(Maneuver("roundabout", exit = 3), 2, 1850.0, Road(name = "Long Road"), 165.0),
                RouteStep(Maneuver("arrive"), 20, 0.0),
            ),
        )
        val info = assertIs<RoutingInfo>(guidance.navigationInfo(state(guided(step = 0, toStepM = 600.0), d = d)))
        val m = assertNotNull(info.currentStep?.maneuver)
        assertEquals(CarManeuver.TYPE_ROUNDABOUT_ENTER_AND_EXIT_CCW, m.type)
        assertEquals(3, m.roundaboutExitNumber)
    }

    // ── The turn card ────────────────────────────────────────────────────────

    @Test
    fun while_guiding_the_card_shows_the_next_turn_and_its_rounded_distance() {
        val info = assertIs<RoutingInfo>(guidance.navigationInfo(state(guided(step = 1, toStepM = 287.0))))
        assertEquals("Turn right onto Long Road", info.currentStep?.cue.toString())
        assertEquals(300.0, info.currentDistance?.displayDistance)
        assertEquals(Distance.UNIT_METERS, info.currentDistance?.displayUnit)
        assertNotNull(info.currentStep?.maneuver?.icon, "the arrow is drawn, as on the phone")
    }

    @Test
    fun a_turn_that_follows_closely_is_shown_with_the_one_before_it() {
        // The depart step is 150 m long: within a car's 300 m, so the right
        // turn after it is the card's "then".
        val info = assertIs<RoutingInfo>(guidance.navigationInfo(state(guided(step = 0, toStepM = 0.0))))
        assertEquals("Turn right onto Long Road", info.nextStep?.cue.toString())
    }

    @Test
    fun a_turn_a_long_way_after_the_next_one_is_not_shown_yet() {
        // 1850 m from the right turn to the end: nothing to show with it.
        val info = assertIs<RoutingInfo>(guidance.navigationInfo(state(guided(step = 1))))
        assertNull(info.nextStep)
    }

    @Test
    fun with_no_fix_yet_the_card_is_the_hosts_loading_card_not_a_made_up_distance() {
        val info = assertIs<RoutingInfo>(guidance.navigationInfo(state(g = null)))
        assertTrue(info.isLoading)
    }

    @Test
    fun while_a_new_route_is_asked_for_the_card_is_loading() {
        val info = assertIs<RoutingInfo>(guidance.navigationInfo(state(rerouting = true)))
        assertTrue(info.isLoading)
    }

    @Test
    fun off_the_route_the_card_says_which_way_back_in_the_phones_words() {
        val g = guided(offRoute = true, wayBack = NavigationSession.WayBack(bearingDeg = 315.0, metres = 120.0))
        val info = assertIs<MessageInfo>(guidance.navigationInfo(state(g)))
        assertEquals("Off the route", info.title.toString())
        assertTrue(info.text.toString().startsWith("The route is") && info.text.toString().endsWith("northwest"), info.text.toString())
    }

    @Test
    fun at_the_end_the_card_says_arrived_and_where() {
        val info = assertIs<MessageInfo>(guidance.navigationInfo(state(guided(step = 2, toStepM = 0.0, arrived = true))))
        assertEquals("You have arrived", info.title.toString())
        assertEquals("the depot", info.text.toString())
    }

    // ── Estimates and the trip ───────────────────────────────────────────────

    @Test
    fun the_arrival_estimate_is_the_time_left_from_now() {
        val e = assertNotNull(guidance.destinationEstimate(state(guided(remainingS = 600.0)), now))
        assertEquals(600L, e.remainingTimeSeconds)
        // The library keeps arrival times to the second.
        assertEquals(now.plusSeconds(600).toEpochSecond(), e.arrivalTimeAtDestination?.timeSinceEpochMillis?.div(1000))
    }

    @Test
    fun a_route_without_times_has_no_arrival_estimate_rather_than_a_wrong_one() {
        val untimed = doc.copy(summary = doc.summary.copy(durationS = null))
        assertNull(guidance.destinationEstimate(state(guided(remainingS = null), d = untimed), now))
    }

    @Test
    fun the_hosts_trip_carries_the_next_turn_the_road_and_the_destination() {
        val trip = guidance.trip(state(guided(step = 1)), now)
        assertEquals(1, trip.steps.size)
        assertEquals("Turn right onto Long Road", trip.steps.single().cue.toString())
        assertEquals("Mill Lane", trip.currentRoad.toString())
        assertEquals("the depot", trip.destinations.single().name.toString())
        assertEquals(1, trip.destinationTravelEstimates.size)
    }

    @Test
    fun before_a_fix_the_hosts_trip_is_loading() {
        assertTrue(guidance.trip(state(g = null), now).isLoading)
    }

    // ── When to rebuild ──────────────────────────────────────────────────────

    @Test
    fun a_fix_that_moves_a_distance_within_its_rounding_rebuilds_nothing() {
        // 287 m and 280 m both show "300 m", and the minutes left agree.
        assertEquals(
            guidance.shownOf(state(guided(toStepM = 287.0, remainingM = 1987.0, remainingS = 170.0))),
            guidance.shownOf(state(guided(toStepM = 280.0, remainingM = 1980.0, remainingS = 165.0))),
        )
    }

    @Test
    fun a_distance_that_crosses_its_rounding_rebuilds_the_card() {
        assertNotEquals(
            guidance.shownOf(state(guided(toStepM = 287.0))),
            guidance.shownOf(state(guided(toStepM = 260.0))),
        )
    }

    @Test
    fun a_new_route_rebuilds_the_card_even_at_the_same_step_and_distance() {
        val again = doc.copy(summary = doc.summary.copy(distanceM = 1999.0))
        assertNotEquals(guidance.shownOf(state()), guidance.shownOf(state(d = again)))
    }

    @Test
    fun no_trip_shows_nothing() {
        assertNull(guidance.shownOf(null))
    }
}
