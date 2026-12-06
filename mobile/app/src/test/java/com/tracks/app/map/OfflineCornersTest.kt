// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.map

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Corner search with no signal. The cases mirror the server's
 * (test_poi_query_shapes.py, test_poi_smart_search.py): a corner found online
 * and not offline, from the same words, would read as the phone being broken.
 */
class OfflineCornersTest {

    private fun corner(id: Long, lat: Double, lng: Double, vararg names: String) =
        OfflineCorner(id, lat, lng, names.toList())

    @Test
    fun `a corner is split on its joining word`() {
        assertEquals("Maple" to "Broadway", OfflineCorners.splitIntersection("Maple and Broadway"))
        assertEquals("5th" to "Main", OfflineCorners.splitIntersection("5th & Main"))
        assertEquals("Maple" to "Broadway", OfflineCorners.splitIntersection("where Maple meets Broadway"))
    }

    @Test
    fun `a lead-in before a corner is not part of the first street`() {
        assertEquals(
            "high st" to "monroe ave",
            OfflineCorners.splitIntersection("Intersection of high st and monroe ave")?.let { (a, b) -> a.lowercase() to b },
        )
        assertEquals("Maple" to "Broadway", OfflineCorners.splitIntersection("the corner of Maple and Broadway"))
    }

    @Test
    fun `a query with no joining word is not a corner`() {
        assertNull(OfflineCorners.splitIntersection("crescent lake"))
    }

    @Test
    fun `street words are the server's`() {
        assertEquals(listOf("north", "maple"), OfflineCorners.streetTokens("North Maple St."))
        assertEquals(listOf("5"), OfflineCorners.streetTokens("5th Street"))
        assertEquals(listOf("5"), OfflineCorners.streetTokens("05"))
        assertEquals(emptyList<String>(), OfflineCorners.streetTokens("Street"))
    }

    @Test
    fun `the corner asked for as an intersection is found and the nearest comes first`() {
        val corners = listOf(
            corner(1, 38.0, -149.0, "High Street", "Monroe Avenue"),
            corner(2, 40.02, -150.27, "High Street", "Monroe Avenue"),
            corner(3, 40.02, -150.27, "High Street", "Elm Street"),
        )
        val (a, b) = OfflineCorners.splitIntersection("Intersection of high st and monroe ave")!!
        val found = OfflineCorners.find(ListGround(corners = corners), a, b, 40.0, -150.3, 10)
        assertEquals(listOf(2L, 1L), found.map { it.id })
        assertEquals("High Street & Monroe Avenue", OfflineCorners.label(found.first()))
    }

    @Test
    fun `a corner is found with its directionals abbreviated`() {
        // As the server: the map spells out "North", people type "N".
        val corners = listOf(corner(7, 40.02, -150.27, "North Juniper Street", "West Alder Avenue"))
        val (a, b) = OfflineCorners.splitIntersection("N Juniper St & W Alder Ave")!!
        assertEquals(listOf(7L), OfflineCorners.find(ListGround(corners = corners), a, b, null, null, 10).map { it.id })
        val south = listOf(corner(8, 40.02, -150.27, "South Juniper Street", "West Alder Avenue"))
        assertTrue(OfflineCorners.find(ListGround(corners = south), a, b, null, null, 10).isEmpty())
    }

    @Test
    fun `a street that meets itself is not a corner`() {
        val corners = listOf(corner(1, 40.0, -150.0, "Main Street", "North Main Street"))
        assertTrue(OfflineCorners.find(ListGround(corners = corners), "Main", "Main St", null, null, 10).isEmpty())
    }

    @Test
    fun `words that are only street types find nothing`() {
        val corners = listOf(corner(1, 40.0, -150.0, "Maple Street", "Broadway"))
        assertTrue(OfflineCorners.find(ListGround(corners = corners), "street", "Broadway", null, null, 10).isEmpty())
    }
}
