// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.core.api

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import kotlin.test.Test
import kotlin.test.assertEquals

/** The line a search hit shows under its name, and where a search looks. */
class PoiHitTest {

    @Test
    fun `the line under a hit does not repeat its name`() {
        assertEquals("Cafe · Fairview, ZZ", hitDetail("Hollowbrook Coffee", "Hollowbrook Coffee, Cafe · Fairview, ZZ"))
    }

    @Test
    fun `a name holding a comma loses only itself`() {
        assertEquals("Shop", hitDetail("Smith, Jones & Co", "Smith, Jones & Co, Shop"))
    }

    @Test
    fun `a place_name that is only the name is left as it is`() {
        assertEquals("Granite Peak", hitDetail("Granite Peak", "Granite Peak"))
    }

    @Test
    fun `a search is biased by the view on screen when there is one`() {
        // The phone sent a box a degree wide around the map's centre, so a
        // map zoomed out to a state still ranked as if looking at a valley.
        val view = BoundingBox(-151.0, 39.0, -149.0, 41.5)
        assertEquals("-151.0,39.0,-149.0,41.5", searchBias(40.0, -150.0, view))
    }

    @Test
    fun `without a view a box around the point stands in`() {
        assertEquals("-150.5,39.5,-149.5,40.5", searchBias(40.0, -150.0, null))
    }

    @Test
    fun `with neither the search is unbiased`() {
        assertEquals(null, searchBias(null, null, null))
    }

    @Test
    fun `a search kept to a place names it`() {
        // So "No cafes in Fairview, GU" can be said, not "in or near the view"
        // of a map looking somewhere else.
        val body = Json.parseToJsonElement(
            """{"features": [], "category": "cafes", "place": {"name": "Fairview, GU", "center": [-150.3, 40.0]}}""",
        ).jsonObject
        assertEquals("Fairview, GU", placeOf(body))
        assertEquals(null, placeOf(Json.parseToJsonElement("""{"features": []}""").jsonObject))
    }
}
