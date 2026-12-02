// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.map

import com.tracks.core.api.PoiHit
import org.junit.Assert.assertEquals
import org.junit.Test
import org.maplibre.android.geometry.LatLng

/**
 * A searched category is pinned in and around the view, and listed nearest
 * first. Pinned to the view's edge alone, a short pan showed a blank strip
 * until the map stopped; listed in the server's order, the nearest café
 * could be the last row.
 */
class SearchPinsTest {

    @Test
    fun `the pinned area is the view and a quarter of it on every side`() {
        assertEquals(listOf(-0.5, 9.5, 2.5, 12.5), searchArea(0.0, 10.0, 2.0, 12.0))
    }

    @Test
    fun `the margin stops at the world's edges`() {
        val (w, s, e, n) = searchArea(-179.0, 80.0, 179.0, 84.0)
        assertEquals(-180.0, w, 0.0)
        assertEquals(79.0, s, 0.0)
        assertEquals(180.0, e, 0.0)
        assertEquals(85.0, n, 0.0)
    }

    @Test
    fun `the list puts the place nearest the middle of the map first`() {
        fun hit(name: String, lat: Double, lng: Double) = PoiHit(name, "", lat, lng)
        val marked = MarkedSearch(
            "cafes", "cafes",
            listOf(hit("far", 1.0, 1.0), hit("near", 0.1, 0.0), hit("middling", 0.0, 0.5)),
        )
        assertEquals(listOf("near", "middling", "far"), marked.nearestTo(LatLng(0.0, 0.0)).map { it.name })
    }
}
