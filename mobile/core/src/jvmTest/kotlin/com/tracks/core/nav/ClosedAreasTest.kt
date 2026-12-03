// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.core.nav

import com.tracks.core.nav.ClosedAreas.holds
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class ClosedAreasTest {

    private val z = 12
    private val x = 2000
    private val y = 1500

    /** A square ring in tile units, outer (clockwise on screen) or inner. */
    private fun square(x0: Int, y0: Int, x1: Int, y1: Int, outer: Boolean = true): List<IntArray> {
        val pts = listOf(intArrayOf(x0, y0), intArrayOf(x1, y0), intArrayOf(x1, y1), intArrayOf(x0, y1))
        val ring = if (outer) pts else pts.reversed()
        return ring + listOf(ring[0].copyOf())
    }

    private fun feature(props: Map<String, Any?>, vararg rings: List<IntArray>) =
        VectorTile.Feature(VectorTile.POLYGON, props, rings.toList())

    private fun tile(tx: Int, vararg features: VectorTile.Feature) =
        ClosedAreas.TileLayer(z, tx, y, VectorTile.Layer("landuse", 4096, features.toList()))

    private fun ll(px: Int, py: Int, tx: Int = x) = VectorTile.lngLat(px.toDouble(), py.toDouble(), 4096, z, tx, y)

    private val wild = mapOf("cat" to "wilderness", "land_type" to "Wilderness", "name" to "Invented Wilderness")
    private val park = mapOf("cat" to "park", "land_type" to "National Park", "name" to "Invented National Park")

    @Test
    fun wilderness_and_national_parks_are_closed_and_nothing_else_is() {
        assertEquals("wilderness", ClosedAreas.kindOf(wild))
        assertEquals("national_park", ClosedAreas.kindOf(park))
        // A national monument is drawn as a park too, but is not closed whole.
        assertNull(ClosedAreas.kindOf(mapOf("cat" to "park", "land_type" to "National Monument")))
        assertNull(ClosedAreas.kindOf(mapOf("cat" to "forest", "land_type" to "National Forest")))
    }

    @Test
    fun only_outer_rings_are_kept_and_an_areas_pieces_are_gathered() {
        val areas = ClosedAreas.fromLayers(listOf(
            // The hole is an inholding: private land, not a no-go of its own.
            tile(x, feature(wild, square(100, 100, 3000, 3000), square(1000, 1000, 2000, 2000, outer = false))),
            tile(x + 1, feature(wild, square(0, 100, 500, 3000))),
            tile(x, feature(mapOf("cat" to "forest"), square(3100, 3100, 3500, 3500))),
        ))
        assertEquals(1, areas.size)
        assertEquals(2, areas[0].rings.size, "one ring from each tile, the hole left out")
        // Unclosed, as BRouter wants them, and in degrees.
        assertEquals(4, areas[0].rings[0].size)
        assertTrue(areas[0].rings[0][0].contentEquals(ll(100, 100).toDoubleArray()))
        val inHole = ll(1500, 1500)
        assertTrue(areas[0].holds(inHole[0], inHole[1]), "outer rings only: the hole reads as inside")
    }

    @Test
    fun a_stop_in_wilderness_is_named_and_a_park_holding_a_stop_is_dropped_whole() {
        val areas = ClosedAreas.fromLayers(listOf(
            tile(x, feature(wild, square(100, 100, 1000, 1000)), feature(park, square(2000, 2000, 4100, 4000))),
            // The same park in the next tile: BRouter would drop only the
            // piece holding the stop, and the way out would cross this one.
            tile(x + 1, feature(park, square(-50, 2000, 3000, 4000))),
        ))
        val inWild = ll(500, 500)
        val inPark = ll(3000, 3000)
        val outside = ll(1500, 1500)
        assertEquals("Invented Wilderness", ClosedAreas.wildernessHolding(listOf(outside, inWild), areas)?.name)
        assertNull(ClosedAreas.wildernessHolding(listOf(outside, inPark), areas))

        assertEquals(3, ClosedAreas.noGoRings(listOf(outside, ll(100, 3000, x + 2)), areas).size)
        assertEquals(1, ClosedAreas.noGoRings(listOf(outside, inPark), areas).size, "the wilderness alone")
    }

    @Test
    fun the_tiles_read_cover_the_stops_and_a_corridor_round_them() {
        val tiles = ClosedAreas.tilesFor(-105.30, 39.90, -105.20, 40.00)
        val (cx, cy) = StepNames.tileOf(-105.25, 39.95, 12)
        assertTrue(cx to cy in tiles)
        // 0.1° of corridor is a little over one z12 tile each way here.
        val (wx, _) = StepNames.tileOf(-105.30 - 0.1, 39.95, 12)
        assertTrue(tiles.any { it.first == wx })
        assertTrue(tiles.size < 60, "${tiles.size} tiles")
    }

    @Test
    fun the_servers_refusals_come_first_and_in_its_words() {
        val inside = { _: Double, _: Double -> true }
        val far = assertFailsWith<Navigation.Refused> {
            Navigation.check(listOf(listOf(0.0, 0.0), listOf(0.0, 5.0)), "car", inside)
        }
        assertEquals("too_far", far.code)
        assertEquals("Routes are limited to 500 km for now", far.message)
        val out = assertFailsWith<Navigation.Refused> {
            Navigation.check(listOf(listOf(0.0, 0.0), listOf(0.0, 0.1)), "hiking") { _, lat -> lat < 0.05 }
        }
        assertEquals("outside_areas", out.code)
        assertEquals("unknown_mode", assertFailsWith<Navigation.Refused> {
            Navigation.check(listOf(listOf(0.0, 0.0), listOf(0.0, 0.1)), "boat", inside)
        }.code)
        Navigation.check(listOf(listOf(0.0, 0.0), listOf(0.0, 0.1)), "mtb", inside)
        assertNotNull(Navigation.PROFILES["overland"])
    }
}
