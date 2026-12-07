// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.nav

import com.tracks.app.map.PhoneDirections
import com.tracks.app.ui.status.StatusBoard
import com.tracks.app.ui.status.StatusSource
import com.tracks.core.nav.DirectionsDoc
import com.tracks.core.nav.LineGeometry
import com.tracks.core.nav.Maneuver
import com.tracks.core.nav.Navigation
import com.tracks.core.nav.NavigationSession
import com.tracks.core.nav.PhoneRouteStop
import com.tracks.core.nav.RouteStep
import com.tracks.core.nav.RouteSummary
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * Re-routing: when a new route is asked for, where from and to, how often,
 * and what the user is told when none can be found. On an invented 2 km
 * line due north.
 */
@OptIn(ExperimentalCoroutinesApi::class)
class NavigatorTest {

    private val dLat = 1.0 / 111_194.9
    private fun north(m: Double) = 46.0 + m * dLat
    private val line = (0..20).map { listOf(11.0, north(it * 100.0)) }

    private fun doc(coords: List<List<Double>> = line) = DirectionsDoc(
        "hiking", LineGeometry(coordinates = coords), RouteSummary(2000.0, 2000.0, "tobler", 0, 0),
        listOf(
            RouteStep(Maneuver("depart"), 0, 2000.0, null, 2000.0),
            RouteStep(Maneuver("arrive"), coords.lastIndex, 0.0),
        ),
    )

    private val stops = listOf(PhoneRouteStop(11.0, north(0.0), null), PhoneRouteStop(11.0, north(2000.0), "the hut"))

    private var clock = 0L
    private val asked = mutableListOf<List<List<Double>>>()
    private var answer: () -> PhoneDirections.Answer = { PhoneDirections.Answer(doc(), onPhone = true) }
    private val status = StatusBoard()
    private val said = mutableListOf<String>()
    private val scope = TestScope(UnconfinedTestDispatcher())

    private fun navigator(): Navigator = Navigator(
        route = { s, _, _ -> asked += s; answer() },
        status = status,
        scope = scope,
        now = { clock },
    ).also {
        it.voice = object : Navigator.Voice {
            override fun say(text: String, buzz: Boolean) { said += text }
            override fun hush() {}
        }
    }

    private fun Navigator.at(lng: Double, lat: Double, speed: Double? = 1.3) {
        clock += 1000
        onFix(NavigationSession.Fix(lng, lat, accuracyM = 5.0, speedMps = speed))
    }

    private val east = 200.0 / 111_194.9 / kotlin.math.cos(Math.toRadians(46.0))

    @Test
    fun the_trip_opens_with_where_it_goes() {
        val n = navigator()
        n.start(PhoneDirections.Answer(doc(), true), stops, "hiking", false)
        assertTrue(said.first().startsWith("Directions to the hut"), said.toString())
    }

    @Test
    fun leaving_the_route_asks_once_from_here_to_the_stops_ahead() {
        val n = navigator()
        n.start(PhoneDirections.Answer(doc(), true), stops, "hiking", false)
        n.at(11.0, north(300.0))
        val newLine = listOf(listOf(11.0 + east, north(400.0)), listOf(11.0, north(2000.0)))
        answer = { PhoneDirections.Answer(doc(newLine), onPhone = false) }
        repeat(3) { n.at(11.0 + east, north(400.0)) }
        assertEquals(1, asked.size)
        assertEquals(listOf(11.0 + east, north(400.0)), asked[0][0])
        assertEquals(listOf(11.0, north(2000.0)), asked[0][1])
        val st = n.state.value!!
        assertEquals(newLine, st.doc.geometry.coordinates)
        assertEquals("the hut", st.destination)
        assertEquals(false, st.rerouting)
    }

    @Test
    fun a_new_route_is_asked_for_at_most_every_ten_seconds() {
        val n = navigator()
        n.start(PhoneDirections.Answer(doc(), true), stops, "hiking", false)
        answer = { throw Navigation.Refused("outside_areas", "Offline, directions are only available inside areas downloaded to this phone") }
        repeat(9) { n.at(11.0 + east, north(400.0)) }
        assertEquals(1, asked.size, "fixes 3 to 9 are within the gap")
        repeat(4) { n.at(11.0 + east, north(400.0)) }
        assertEquals(2, asked.size)
    }

    @Test
    fun no_new_route_is_said_once_and_unsaid_back_on_the_line() {
        val n = navigator()
        n.start(PhoneDirections.Answer(doc(), true), stops, "hiking", false)
        answer = { throw Navigation.Refused("outside_areas", "Offline, directions are only available inside areas downloaded to this phone") }
        repeat(25) { n.at(11.0 + east, north(400.0)) }
        val failures = status.notes.value.filter { it.source == StatusSource.Directions && it.failed }
        assertEquals(1, failures.size, failures.toString())
        assertTrue(failures[0].text.startsWith("Could not find a new route."))
        assertTrue(n.state.value!!.guidance!!.wayBack != null)
        n.at(11.0, north(450.0))
        assertTrue(status.notes.value.none { it.source == StatusSource.Directions })
    }

    /**
     * The trip used to stay at "You have arrived" until someone pressed Done
     * on the phone, which a driver had to take out of a pocket.
     */
    @Test
    fun arriving_ends_the_trip_by_itself_once_it_has_been_said() {
        val n = navigator()
        n.start(PhoneDirections.Answer(doc(), true), stops, "hiking", false)
        n.at(11.0, north(1990.0))
        assertTrue(n.state.value!!.arrived)
        scope.testScheduler.advanceTimeBy(Navigator.ARRIVED_END_MS - 1)
        assertNotNull(n.state.value, "\"You have arrived\" stays to be heard and read")
        scope.testScheduler.advanceTimeBy(2)
        assertNull(n.state.value)
    }

    @Test
    fun a_trip_started_meanwhile_is_not_ended_by_the_last_ones_arrival() {
        val n = navigator()
        n.start(PhoneDirections.Answer(doc(), true), stops, "hiking", false)
        n.at(11.0, north(1990.0))
        n.start(PhoneDirections.Answer(doc(), true), stops, "hiking", false)
        scope.testScheduler.advanceTimeBy(Navigator.ARRIVED_END_MS + 1)
        assertNotNull(n.state.value)
    }

    /**
     * The first drive's rule ended a trip whenever the car went away standing
     * still, so an engine turned off for fuel ended the drive, and the
     * destination had to be asked for again.
     */
    @Test
    fun the_car_going_away_mid_trip_keeps_the_trip_for_when_it_comes_back() {
        val n = navigator()
        n.start(PhoneDirections.Answer(doc(), true), stops, "car", false)
        n.at(11.0, north(1000.0), speed = 0.0)
        n.carLeft()
        assertNotNull(n.state.value, "the phone keeps guiding, and the car shows the trip again")
    }

    /**
     * A car park short of the destination may never count as arriving, and
     * the trip went on guiding a parked car until it was ended on the phone.
     */
    @Test
    fun the_car_going_away_near_the_destination_ends_the_drive() {
        val n = navigator()
        n.start(PhoneDirections.Answer(doc(), true), stops, "car", false)
        n.at(11.0, north(1750.0), speed = 0.0)
        assertTrue(!n.state.value!!.arrived)
        n.carLeft()
        assertNull(n.state.value)
    }

    @Test
    fun a_little_further_out_the_trip_goes_on() {
        val n = navigator()
        n.start(PhoneDirections.Answer(doc(), true), stops, "car", false)
        n.at(11.0, north(2000.0 - Navigator.CAR_LEFT_NEAR_M - 50.0), speed = 0.0)
        n.carLeft()
        assertNotNull(n.state.value)
    }

    /** Near is as the crow flies: a car park across a river can be a long way round. */
    @Test
    fun a_car_park_off_the_route_beside_the_destination_is_near() {
        val n = navigator()
        n.start(PhoneDirections.Answer(doc(), true), stops, "car", false)
        n.at(11.0 + east, north(2000.0), speed = 0.0)
        assertTrue(!n.state.value!!.arrived)
        n.carLeft()
        assertNull(n.state.value)
    }

    @Test
    fun parking_at_a_stop_on_the_way_keeps_the_trip() {
        val n = navigator()
        val via = listOf(stops[0], PhoneRouteStop(11.0, north(1000.0), "the bakery"), stops[1])
        n.start(PhoneDirections.Answer(doc(), true), via, "car", false)
        n.at(11.0, north(1000.0), speed = 0.0)
        n.carLeft()
        assertNotNull(n.state.value)
    }

    @Test
    fun with_no_fix_yet_nothing_says_the_car_is_near_and_the_trip_goes_on() {
        val n = navigator()
        n.start(PhoneDirections.Answer(doc(), true), stops, "car", false)
        n.carLeft()
        assertNotNull(n.state.value)
    }

    @Test
    fun the_car_going_away_after_arriving_ends_the_trip_at_once() {
        val n = navigator()
        n.start(PhoneDirections.Answer(doc(), true), stops, "car", false)
        n.at(11.0, north(1990.0), speed = 6.0)
        n.carLeft()
        assertNull(n.state.value)
    }

    @Test
    fun the_car_going_away_with_no_trip_changes_nothing() {
        val n = navigator()
        n.carLeft()
        assertNull(n.state.value)
    }

    @Test
    fun ending_forgets_the_trip() {
        val n = navigator()
        n.start(PhoneDirections.Answer(doc(), true), stops, "hiking", false)
        n.end()
        assertNull(n.state.value)
        n.at(11.0, north(100.0))
        assertNull(n.state.value)
    }
}
