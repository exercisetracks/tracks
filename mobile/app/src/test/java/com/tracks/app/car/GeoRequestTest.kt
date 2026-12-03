// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.car

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * The `geo:` links a car's assistant hands over. Each form a host sends is
 * read, and anything outside the Earth, or not a place at all, is refused
 * rather than routed to: the link comes from outside the app.
 */
class GeoRequestTest {

    @Test
    fun a_point_is_read_as_the_destination() {
        val r = GeoRequest.parse("geo:46.5,11.25")!!
        assertEquals(46.5, r.lat)
        assertEquals(11.25, r.lng)
        assertNull(r.query)
        assertEquals("car", r.mode)
        assertFalse(r.addStop)
    }

    @Test
    fun a_point_with_a_name_keeps_the_name() {
        val r = GeoRequest.parse("geo:46.5,11.25?q=The%20depot")!!
        assertTrue(r.hasPoint)
        assertEquals("The depot", r.query)
    }

    @Test
    fun the_zero_point_means_no_point_and_the_query_is_searched() {
        val r = GeoRequest.parse("geo:0,0?q=coffee+near+me")!!
        assertFalse(r.hasPoint)
        assertEquals("coffee near me", r.query)
    }

    @Test
    fun a_point_written_in_the_query_with_a_label_is_a_point() {
        val r = GeoRequest.parse("geo:0,0?q=46.5,11.25(Trailhead)")!!
        assertEquals(46.5, r.lat)
        assertEquals(11.25, r.lng)
        assertEquals("Trailhead", r.query)
    }

    @Test
    fun the_hosts_travel_modes_become_tracks_routing_modes() {
        assertEquals("car", GeoRequest.parse("geo:1,1?mode=d")!!.mode)
        assertEquals("cycling", GeoRequest.parse("geo:1,1?mode=b")!!.mode)
        assertEquals("hiking", GeoRequest.parse("geo:1,1?mode=w")!!.mode)
        assertEquals("car", GeoRequest.parse("geo:1,1?mode=l")!!.mode)
        assertEquals("car", GeoRequest.parse("geo:1,1?mode=rocket")!!.mode)
    }

    @Test
    fun add_a_stop_is_told_apart_from_a_new_trip() {
        assertTrue(GeoRequest.parse("geo:0,0?q=fuel&intent=add_a_stop")!!.addStop)
        assertFalse(GeoRequest.parse("geo:0,0?q=fuel&intent=navigation")!!.addStop)
        assertFalse(GeoRequest.parse("geo:0,0?q=fuel&intent=directions")!!.addStop)
    }

    @Test
    fun points_off_the_earth_or_not_numbers_are_refused() {
        assertNull(GeoRequest.parse("geo:91,0"))
        assertNull(GeoRequest.parse("geo:0,181"))
        assertNull(GeoRequest.parse("geo:NaN,1"))
        assertNull(GeoRequest.parse("geo:Infinity,1"))
        // A bad point with a name left: the name is still searched.
        assertEquals("cafe", GeoRequest.parse("geo:99,99?q=cafe")!!.query)
    }

    @Test
    fun a_link_that_is_not_geo_or_names_nothing_is_ignored() {
        assertNull(GeoRequest.parse(null))
        assertNull(GeoRequest.parse("https://example.com/?q=x"))
        assertNull(GeoRequest.parse("geo:0,0"))
        assertNull(GeoRequest.parse("geo:0,0?q=%20%20"))
        assertNull(GeoRequest.parse("geo:" + "1".repeat(5000)))
    }

    @Test
    fun a_query_is_cut_to_a_place_names_length_and_loses_control_characters() {
        val r = GeoRequest.parse("geo:0,0?q=" + "a".repeat(500))!!
        assertEquals(200, r.query!!.length)
        assertEquals("ab", GeoRequest.parse("geo:0,0?q=a%0A%00b")!!.query)
    }
}
