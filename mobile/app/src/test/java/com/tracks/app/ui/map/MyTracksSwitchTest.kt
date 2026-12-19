// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.map

import org.junit.Assert.assertEquals
import org.junit.Test
import org.maplibre.android.style.layers.Property

/**
 * The Tracks and Waypoints switches hide what they name: the saved tracks
 * and places this screen draws itself (drawLibrary in MapScreen), not only
 * the style's own library layers, which the phone never feeds.
 */
class MyTracksSwitchTest {

    /**
     * The switch named only `custom_tracks_*` and `saved_places_*`, so turning
     * it off left every saved track and place on the map.
     */
    @Test
    fun `turning Tracks and Waypoints off hides every layer the library is drawn with`() {
        val off = layerVisibility(setOf("custom_tracks", "saved_places"))
        LIBRARY_LAYERS.forEach { assertEquals(it, false, off[it]) }
        val on = layerVisibility(emptySet())
        LIBRARY_LAYERS.forEach { assertEquals(it, true, on[it]) }
    }

    /**
     * Tracks and places shared one switch, so the waypoints could not be
     * seen without every saved track drawn over them, or the other way round.
     */
    @Test
    fun `Tracks and Waypoints each hide only their own`() {
        val noTracks = layerVisibility(setOf("custom_tracks"))
        LIBRARY_TRACK_LAYERS.forEach { assertEquals(it, false, noTracks[it]) }
        LIBRARY_PLACE_LAYERS.forEach { assertEquals(it, true, noTracks[it]) }
        val noPlaces = layerVisibility(setOf("saved_places"))
        LIBRARY_TRACK_LAYERS.forEach { assertEquals(it, true, noPlaces[it]) }
        LIBRARY_PLACE_LAYERS.forEach { assertEquals(it, false, noPlaces[it]) }
    }

    /**
     * The library's layers are added whenever its data first lands, which
     * can be after the pass that applied the switches has run; a layer
     * created visible then stays drawn with its switch off.
     */
    @Test
    fun `a library layer added after the switches were applied is created hidden while its switch is off`() {
        LIBRARY_LAYERS.forEach {
            assertEquals(it, Property.NONE, visibilityOf(it, setOf("custom_tracks", "saved_places")))
            assertEquals(it, Property.VISIBLE, visibilityOf(it, setOf("hillshade")))
        }
    }
}
