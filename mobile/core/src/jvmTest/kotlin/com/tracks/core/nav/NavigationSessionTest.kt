// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.core.nav

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * Guidance on an invented route: 1 km north, a right turn onto "East Road",
 * 500 m east, arrive. Points every 50 m, so matching is exercised between
 * vertices as well as on them.
 */
class NavigationSessionTest {

    private val lat0 = 46.0
    private val lng0 = 11.0
    private val dLat = 50.0 / 111_194.9  // 50 m of latitude at the server's radius
    private val dLng = dLat / kotlin.math.cos(Math.toRadians(lat0 + 20 * dLat))

    private fun north(m: Double) = lat0 + m / 50.0 * dLat
    private fun east(m: Double) = lng0 + m / 50.0 * dLng

    private val coords: List<List<Double>> =
        (0..20).map { listOf(lng0, north(it * 50.0)) } + (1..10).map { listOf(east(it * 50.0), north(1000.0)) }

    private fun doc(times: Boolean = true, mode: String = "car") = DirectionsDoc(
        mode = mode,
        geometry = LineGeometry(coordinates = coords),
        summary = RouteSummary(1500.0, if (times) 150.0 else null, "brouter", 0, 0),
        steps = listOf(
            RouteStep(Maneuver("depart"), 0, 1000.0, Road(name = "North Road"), if (times) 100.0 else null),
            RouteStep(Maneuver("turn_right"), 20, 500.0, Road(name = "East Road", ref = "SP12"), if (times) 50.0 else null),
            RouteStep(Maneuver("arrive"), 30, 0.0),
        ),
    )

    private val stops = listOf(coords.first(), coords[25], coords.last())

    private fun fix(lng: Double, lat: Double, acc: Double = 5.0, speed: Double = 10.0) =
        NavigationSession.Fix(lng, lat, acc, speed)

    @Test
    fun a_fix_on_the_line_counts_down_to_the_next_turn() {
        val s = NavigationSession(doc(), stops)
        val g = s.update(fix(lng0, north(300.0)))!!
        assertEquals(1, g.step)
        assertEquals(700.0, g.toStepM, 2.0)
        assertEquals(1200.0, g.remainingM, 2.0)
        // 700 of the first step's 1000 m left, then all of the second.
        assertEquals(70.0 + 50.0, g.remainingS!!, 1.0)
        assertFalse(g.offRoute)
        val after = s.update(fix(east(200.0), north(1000.0)))!!
        assertEquals(2, after.step)
        assertEquals(300.0, after.toStepM, 2.0)
    }

    @Test
    fun the_time_left_is_the_route_share_when_steps_have_none() {
        val s = NavigationSession(doc(times = false), stops)
        assertNull(s.update(fix(lng0, north(300.0)))!!.remainingS)
    }

    @Test
    fun one_stray_fix_is_not_leaving_the_route_but_three_are() {
        val s = NavigationSession(doc(), stops)
        s.update(fix(lng0, north(100.0)))
        val wide = east(150.0)
        assertFalse(s.update(fix(wide, north(150.0)))!!.offRoute)
        assertFalse(s.update(fix(lng0, north(200.0)))!!.offRoute, "back on: the count starts again")
        s.update(fix(wide, north(250.0)))
        s.update(fix(wide, north(260.0)))
        val g = s.update(fix(wide, north(270.0)))!!
        assertTrue(g.offRoute)
        val back = assertNotNull(g.wayBack)
        assertEquals(270.0, back.bearingDeg, 2.0, "the line is due west")
        assertEquals(150.0, back.metres, 3.0)
    }

    @Test
    fun a_vague_fix_beside_the_road_is_not_off_it() {
        val s = NavigationSession(doc(), stops)
        s.update(fix(lng0, north(100.0)))
        repeat(5) { s.update(fix(east(70.0), north(150.0), acc = 40.0, speed = 0.0)) }
        assertFalse(s.guidance!!.offRoute, "70 m off with 40 m accuracy is inside 40 + 40")
        repeat(5) { s.update(fix(east(70.0), north(150.0), acc = 5.0, speed = 0.0)) }
        assertTrue(s.guidance!!.offRoute)
    }

    @Test
    fun a_fix_too_vague_to_place_changes_nothing() {
        val s = NavigationSession(doc(), stops)
        val g = s.update(fix(lng0, north(300.0)))
        assertEquals(g, s.update(fix(east(400.0), north(800.0), acc = 500.0)))
    }

    @Test
    fun the_way_out_is_matched_not_the_way_back_beside_it() {
        // Out and back along a road, the way back drawn 3 m east of the way
        // out: a fix 2 m east, on the way out, is nearer the way back.
        val metre = dLng / 50.0
        val out = (0..2).map { listOf(lng0, north(it * 50.0)) }
        val line = out + out.reversed().drop(1).map { listOf(it[0] + 3 * metre, it[1]) }
        val d = DirectionsDoc("hiking", LineGeometry(coordinates = line), RouteSummary(200.0, 200.0, "tobler", 0, 0),
            listOf(
                RouteStep(Maneuver("depart"), 0, 100.0, null, 100.0),
                RouteStep(Maneuver("u_turn_left"), 2, 100.0, null, 100.0),
                RouteStep(Maneuver("arrive"), 4, 0.0),
            ))
        val s = NavigationSession(d, listOf(line.first(), line.last()))
        s.update(fix(lng0 + 2 * metre, north(30.0), speed = 1.3))
        val g = s.update(fix(lng0 + 2 * metre, north(40.0), speed = 1.3))!!
        assertEquals(40.0, g.alongM, 2.0)
        assertEquals(1, g.step)
    }

    @Test
    fun arriving_is_said_once_and_stays() {
        val s = NavigationSession(doc(), stops)
        s.update(fix(east(480.0), north(1000.0)))
        val g = s.update(fix(east(490.0), north(1000.0)))!!
        assertTrue(g.arrived)
        assertEquals(0.0, g.remainingM)
        assertTrue(s.update(fix(lng0, north(0.0)))!!.arrived)
    }

    /** Into a car park 100 m before the route's end, 70 m back from the road. */
    private fun NavigationSession.turnIntoTheCarPark(): NavigationSession.Guidance {
        update(fix(east(380.0), north(1000.0)))
        update(fix(east(400.0), north(1000.0), speed = 2.0))
        repeat(NavigationSession.OFF_ROUTE_FIXES) { update(fix(east(400.0), north(1070.0), speed = 2.0)) }
        return guidance!!
    }

    /**
     * The drive that never ended: a destination's car park is entered short
     * of where the route meets the road, and the car was "off the route"
     * there, asking for a new one, until someone ended the trip by hand.
     */
    @Test
    fun a_car_turning_off_beside_the_end_has_arrived() {
        val g = NavigationSession(doc(), stops).turnIntoTheCarPark()
        assertTrue(g.arrived)
        assertFalse(g.offRoute, "no new route out of the car park")
    }

    @Test
    fun on_foot_the_same_turn_off_is_leaving_the_route() {
        // A walker that far from a trail's end may be across a river from it.
        val g = NavigationSession(doc(mode = "hiking"), stops).turnIntoTheCarPark()
        assertFalse(g.arrived)
        assertTrue(g.offRoute)
    }

    @Test
    fun a_car_leaving_the_line_further_from_the_end_is_off_the_route() {
        val s = NavigationSession(doc(), stops)
        s.update(fix(east(200.0), north(1000.0)))
        repeat(NavigationSession.OFF_ROUTE_FIXES) { s.update(fix(east(200.0), north(1070.0), speed = 2.0)) }
        assertFalse(s.guidance!!.arrived, "300 m from the end is a wrong turn, not the car park")
        assertTrue(s.guidance!!.offRoute)
    }

    @Test
    fun a_new_route_goes_on_to_the_stops_not_yet_reached() {
        val s = NavigationSession(doc(), stops)
        s.update(fix(lng0, north(500.0)))
        assertEquals(listOf(1, 2), s.stopsAhead())
        s.update(fix(east(400.0), north(1000.0)))
        assertEquals(listOf(2), s.stopsAhead())
    }

    // ── Cues ────────────────────────────────────────────────────────────────

    private fun cuesAlong(mode: String, speed: Double, from: Double, to: Double): List<TurnCues.Cue> {
        val d = doc()
        val s = NavigationSession(d, stops)
        val cues = TurnCues(mode, arriveAt = "the lake", imperial = { false })
        val out = mutableListOf<TurnCues.Cue>()
        var m = from
        while (m <= to) {
            val p = if (m <= 1000) listOf(lng0, north(m)) else listOf(east(m - 1000), north(1000.0))
            s.update(fix(p[0], p[1], speed = speed))?.let { g -> cues.next(d, g, speed)?.let(out::add) }
            m += 5.0
        }
        return out
    }

    @Test
    fun a_car_hears_a_turn_early_near_and_at_it() {
        val said = cuesAlong("car", speed = 13.0, from = 0.0, to = 1500.0)
        assertEquals(
            listOf(TurnCues.Kind.Early, TurnCues.Kind.Near, TurnCues.Kind.At, TurnCues.Kind.Early, TurnCues.Kind.Near, TurnCues.Kind.Arrived),
            said.map { it.kind },
        )
        assertEquals("In 950 metres, turn right onto East Road", said[0].text)
        assertTrue(said[1].text.startsWith("In 200 metres, turn right onto East Road"), said[1].text)
        assertEquals("Turn right onto East Road", said[2].text)
        assertEquals("In 500 metres, arrive at the lake", said[3].text)
        assertEquals("You have arrived at the lake", said.last().text)
        assertFalse(said[0].buzz)
        assertTrue(said[2].buzz)
    }

    @Test
    fun a_walker_is_not_told_of_a_turn_a_kilometre_off() {
        val said = cuesAlong("hiking", speed = 1.3, from = 0.0, to = 1000.0)
        assertTrue(said.none { it.text.contains("kilometre") }, said.toString())
        assertEquals(TurnCues.Kind.Early, said.first().kind)
        assertTrue(said.first().text.startsWith("In 200 metres"), said.first().text)
    }

    @Test
    fun a_turn_first_seen_close_up_skips_the_early_cue() {
        val said = cuesAlong("car", speed = 13.0, from = 900.0, to = 995.0)
        assertEquals(listOf(TurnCues.Kind.Near, TurnCues.Kind.At), said.map { it.kind })
    }

    @Test
    fun distances_are_said_round() {
        assertEquals("300 metres", TurnCues.spokenDistance(287.0, false))
        assertEquals("40 metres", TurnCues.spokenDistance(42.0, false))
        assertEquals("1 kilometre", TurnCues.spokenDistance(990.0, false))
        assertEquals("1.5 kilometres", TurnCues.spokenDistance(1520.0, false))
        assertEquals("12 kilometres", TurnCues.spokenDistance(12_300.0, false))
        assertEquals("500 feet", TurnCues.spokenDistance(150.0, true))
        assertEquals("half a mile", TurnCues.spokenDistance(800.0, true))
        assertEquals("2.5 miles", TurnCues.spokenDistance(4000.0, true))
    }

    @Test
    fun the_opening_names_the_destination_and_the_first_turn_once() {
        val cues = TurnCues("car", arriveAt = "the lake", imperial = { false })
        val d = doc()
        assertEquals(
            "Directions to the lake. Start on North Road, then in 1 kilometre, turn right onto East Road",
            cues.opening(d),
        )
        val s = NavigationSession(d, stops)
        assertNull(cues.next(d, s.update(fix(lng0, north(25.0), speed = 13.0))!!, 13.0), "the early cue was the opening")
    }
}
