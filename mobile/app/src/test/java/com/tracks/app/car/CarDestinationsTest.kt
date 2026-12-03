// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.car

import com.tracks.app.map.PhoneDirections
import com.tracks.core.api.PoiHit
import com.tracks.core.api.PoiSearch
import com.tracks.core.nav.DirectionsDoc
import com.tracks.core.nav.LineGeometry
import com.tracks.core.nav.Maneuver
import com.tracks.core.nav.Navigation
import com.tracks.core.nav.PhoneRouteStop
import com.tracks.core.nav.RouteStep
import com.tracks.core.nav.RouteSummary
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * A destination asked for from the car, from the spoken request to the
 * trip started: what is routed from where, when the driver is asked to
 * choose, and what the car says when it cannot.
 */
@OptIn(ExperimentalCoroutinesApi::class)
class CarDestinationsTest {

    private val here = PhoneRouteStop(11.0, 46.0, null)
    private val doc = DirectionsDoc(
        "car", LineGeometry(coordinates = listOf(listOf(11.0, 46.0), listOf(11.0, 46.01))),
        RouteSummary(1100.0, 90.0, "brouter", 0, 0),
        listOf(RouteStep(Maneuver("depart"), 0, 1100.0), RouteStep(Maneuver("arrive"), 1, 0.0)),
    )

    private var fix: PhoneRouteStop? = here
    private var trip: Pair<String, List<PhoneRouteStop>>? = null
    private var found = PoiSearch(null, emptyList())
    private var refuse: Exception? = null
    private var startWorks = true
    private val routed = mutableListOf<Pair<List<PhoneRouteStop>, String>>()
    private val started = mutableListOf<Pair<List<PhoneRouteStop>, String>>()
    private val said = mutableListOf<String?>()
    private var offered: Pair<String, List<PoiHit>>? = null
    private var pick: ((PoiHit) -> Unit)? = null

    private val destinations = CarDestinations(
        scope = TestScope(UnconfinedTestDispatcher()),
        here = { fix },
        trip = { trip },
        search = { _, _, _ -> found },
        route = { stops, mode ->
            refuse?.let { throw it }
            routed += stops to mode
            PhoneDirections.Answer(doc, onPhone = true)
        },
        start = { _, stops, mode -> started += stops to mode; startWorks },
        say = { said += it },
        choose = { title, places, p -> offered = title to places; pick = p },
    )

    private fun ask(link: String) = destinations.handle(GeoRequest.parse(link)!!)

    @Test
    fun a_point_is_routed_to_from_where_the_car_is() {
        ask("geo:46.2,11.3?q=Trailhead&mode=b")
        assertEquals(listOf(here, PhoneRouteStop(11.3, 46.2, "Trailhead")) to "cycling", started.single())
        assertNull(said.last(), "the 'finding a route' line is cleared once the trip starts")
    }

    @Test
    fun a_name_is_searched_and_its_best_match_routed_to() {
        found = PoiSearch(null, listOf(PoiHit("Old Mill", "", 46.1, 11.1), PoiHit("Old Mill Rd", "", 46.3, 11.3)))
        ask("geo:0,0?q=old+mill")
        assertEquals(PhoneRouteStop(11.1, 46.1, "Old Mill"), started.single().first.last())
    }

    @Test
    fun a_category_with_several_places_is_offered_as_a_choice_and_the_pick_is_routed_to() {
        found = PoiSearch("fuel", (1..9).map { PoiHit("Station $it", "", 46.0 + it / 100.0, 11.0) })
        ask("geo:0,0?q=gas+stations")
        assertTrue(started.isEmpty(), "nothing is started before the driver picks")
        assertEquals("fuel", offered!!.first)
        assertEquals(CarDestinations.MAX_CHOICES, offered!!.second.size)
        pick!!(offered!!.second[2])
        assertEquals("Station 3", started.single().first.last().name)
    }

    @Test
    fun a_stop_goes_before_the_stops_ahead_and_keeps_the_trips_mode() {
        val home = PhoneRouteStop(12.0, 47.0, "Home")
        trip = "overland" to listOf(home)
        ask("geo:46.5,11.5?q=Fuel&mode=d&intent=add_a_stop")
        val (stops, mode) = started.single()
        assertEquals(listOf("Fuel", "Home"), stops.drop(1).map { it.name })
        assertEquals("overland", mode)
    }

    @Test
    fun with_no_trip_under_way_add_a_stop_starts_one() {
        ask("geo:46.5,11.5?q=Fuel&intent=add_a_stop")
        assertEquals(2, started.single().first.size)
    }

    @Test
    fun without_a_fix_nothing_is_routed_and_the_car_says_why() {
        fix = null
        ask("geo:46.5,11.5")
        assertTrue(routed.isEmpty())
        assertEquals(CarDestinations.NO_FIX, said.last())
    }

    @Test
    fun nothing_found_is_said_as_such() {
        ask("geo:0,0?q=unobtainium")
        assertEquals("No places found for unobtainium", said.last())
    }

    @Test
    fun a_route_the_router_refuses_is_said_in_its_own_words() {
        refuse = Navigation.Refused("no_route", "no route")
        ask("geo:46.5,11.5")
        assertTrue(said.last()!!.startsWith("No route."), said.last())
        refuse = IllegalStateException("network")
        ask("geo:46.5,11.5")
        assertEquals(CarDestinations.NO_ROUTE, said.last())
    }

    @Test
    fun guidance_that_cannot_be_started_sends_the_driver_to_the_phone() {
        startWorks = false
        ask("geo:46.5,11.5")
        assertEquals(CarDestinations.NO_GUIDANCE, said.last())
    }
}
