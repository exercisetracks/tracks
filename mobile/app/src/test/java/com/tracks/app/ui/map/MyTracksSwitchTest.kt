// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.map

import org.junit.Assert.assertEquals
import org.junit.Test
import org.maplibre.android.style.layers.Property

/**
 * The My Tracks switch hides what it names: the saved tracks and places this
 * screen draws itself (drawLibrary in MapScreen), not only the style's own
 * library layers, which the phone never feeds.
 */
class MyTracksSwitchTest {

    /**
     * The switch named only `custom_tracks_*` and `saved_places_*`, so turning
     * it off left every saved track and place on the map.
     */
    @Test
    fun `turning My Tracks off hides every layer the library is drawn with`() {
        val off = layerVisibility(setOf("custom_tracks"))
        LIBRARY_LAYERS.forEach { assertEquals(it, false, off[it]) }
        val on = layerVisibility(emptySet())
        LIBRARY_LAYERS.forEach { assertEquals(it, true, on[it]) }
    }

    /**
     * The library's layers are added whenever its data first lands, which
     * can be after the pass that applied the switches has run; a layer
     * created visible then stays drawn with My Tracks off.
     */
    @Test
    fun `a library layer added after the switches were applied is created hidden while My Tracks is off`() {
        LIBRARY_LAYERS.forEach {
            assertEquals(it, Property.NONE, visibilityOf(it, setOf("custom_tracks")))
            assertEquals(it, Property.VISIBLE, visibilityOf(it, setOf("hillshade")))
        }
    }
}
