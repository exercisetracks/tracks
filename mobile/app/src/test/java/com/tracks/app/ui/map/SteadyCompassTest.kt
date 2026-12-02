// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.map

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.maplibre.android.location.CompassEngine
import org.maplibre.android.location.CompassListener

/**
 * Every compass reading MapLibre is handed starts half a second of
 * redrawing, so noise from a phone lying still kept the map drawing at
 * ~40 frames a second. Only a real turn may get through.
 */
class SteadyCompassTest {

    private class FakeEngine : CompassEngine {
        val listeners = mutableListOf<CompassListener>()
        override fun addCompassListener(compassListener: CompassListener) { listeners += compassListener }
        override fun removeCompassListener(compassListener: CompassListener) { listeners -= compassListener }
        override fun getLastHeading() = 0f
        override fun getLastAccuracySensorStatus() = 3
        fun read(heading: Float) = listeners.toList().forEach { it.onCompassChanged(heading) }
    }

    private class Heard : CompassListener {
        val headings = mutableListOf<Float>()
        override fun onCompassChanged(userHeading: Float) { headings += userHeading }
        override fun onCompassAccuracyChange(compassStatus: Int) {}
    }

    @Test
    fun `a phone lying still sends one heading and then nothing`() {
        val engine = FakeEngine()
        val heard = Heard()
        SteadyCompass(engine).addCompassListener(heard)
        listOf(90f, 91.2f, 89.1f, 90.8f, 88.4f, 91.9f).forEach(engine::read)
        assertEquals(listOf(90f), heard.headings)
    }

    @Test
    fun `a real turn gets through, across north too`() {
        val engine = FakeEngine()
        val heard = Heard()
        SteadyCompass(engine).addCompassListener(heard)
        listOf(358f, 2.5f, 3f, 10f).forEach(engine::read)
        // 358 → 2.5 is a 4.5° turn through north; 2.5 → 3 is noise.
        assertEquals(listOf(358f, 2.5f, 10f), heard.headings)
        assertTrue(SteadyCompass.turn(350f, 10f) == 20f)
    }

    @Test
    fun `the sensors are listened to only while someone is listening`() {
        val engine = FakeEngine()
        val compass = SteadyCompass(engine)
        val a = Heard()
        val b = Heard()
        compass.addCompassListener(a)
        compass.addCompassListener(b)
        assertEquals(1, engine.listeners.size)
        compass.removeCompassListener(a)
        assertEquals(1, engine.listeners.size)
        compass.removeCompassListener(b)
        assertEquals(0, engine.listeners.size)
    }
}
