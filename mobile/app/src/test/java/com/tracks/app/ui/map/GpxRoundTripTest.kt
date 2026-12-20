// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.map

import com.tracks.core.gpx.GpxImport
import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * What Tracks exports, it imports as the same thing: a track or place shared
 * from one phone and opened on another keeps its notes, sport, colour and
 * symbol rather than arriving as a bare line or pin.
 */
class GpxRoundTripTest {
    private fun import(gpx: String, name: String) = GpxImport.plan(GpxImport.read(gpx.encodeToByteArray()), name)

    @Test
    fun `an exported track comes back with its notes, sport and colour`() {
        val line = listOf(listOf<Double?>(-150.0, 10.0, 2.5), listOf<Double?>(-150.01, 10.01, null))
        val back = import(Gpx.track("Reef & back", line, "Low tide only", "running", "#2563EB"), "x.gpx").tracks.single()
        assertEquals("Reef & back", back.name)
        assertEquals("Low tide only", back.notes)
        assertEquals("running", back.sport)
        assertEquals("#2563eb", back.color)
        assertEquals(line, back.coords)
    }

    @Test
    fun `an exported place comes back with its notes, symbol and colour`() {
        val back = import(Gpx.place("Tank", 10.1, -150.1, 4.0, "Full in spring", "drinking_water", "#0f172a"), "x.gpx")
            .places.single()
        assertEquals(GpxImport.Place("Tank", "Full in spring", "#0f172a", "drinking_water", 10.1, -150.1, 4.0), back)
    }

    @Test
    fun `a plain place goes out with no symbol and comes back plain`() {
        val back = import(Gpx.place("Here", 10.0, -150.0, null, icon = "marker"), "x.gpx").places.single()
        assertEquals("marker", back.icon)
    }
}
