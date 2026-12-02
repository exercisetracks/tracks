// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.map

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The scale bar is only worth having if the distance it names is the length
 * it draws, and the distance is one a person can read at a glance.
 */
class MapScaleTest {

    @Test
    fun `the bar is the round distance under its widest, drawn to length`() {
        // 2 m a pixel, 300 px at most: 600 m fits, and 500 m is the round one.
        val scale = MapScale.pick(metresPerPx = 2.0, maxWidthPx = 300.0, imperial = false)
        assertEquals("500 m", scale.label)
        assertEquals(250, scale.widthPx)
    }

    @Test
    fun `metres turn to kilometres and feet to miles once the bar passes one`() {
        assertEquals("3 km", MapScale.pick(12.0, 300.0, imperial = false).label)
        assertEquals("2000 ft", MapScale.pick(2.5, 300.0, imperial = true).label)
        val miles = MapScale.pick(40.0, 300.0, imperial = true)
        assertEquals("5 mi", miles.label)
        assertEquals((5 * 1609.344 / 40.0).toInt(), miles.widthPx)
    }

    @Test
    fun `every zoom gets a round number that fits`() {
        var mpp = 0.05
        while (mpp < 50_000) {
            for (imperial in listOf(false, true)) {
                val scale = MapScale.pick(mpp, 300.0, imperial)
                assertTrue("$mpp ${scale.label}", scale.widthPx in 1..300)
                val number = scale.label.substringBefore(' ').toDouble()
                val lead = number / Math.pow(10.0, Math.floor(Math.log10(number)))
                assertTrue("$mpp ${scale.label}", lead in listOf(1.0, 2.0, 3.0, 5.0))
            }
            mpp *= 1.37
        }
    }
}
