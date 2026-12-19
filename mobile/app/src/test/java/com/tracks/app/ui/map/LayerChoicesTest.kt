// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.map

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** The map used to open on the defaults every time, losing every switch. */
class LayerChoicesTest {

    @Test
    fun `nothing saved opens on the defaults`() {
        assertEquals(LAYER_GROUPS.filterNot { it.onByDefault }.map { it.id }.toSet(), LayerChoices.hidden(emptySet()))
    }

    @Test
    fun `a switch flipped either way is kept`() {
        val off = TOGGLEABLE_GROUPS.first { it.onByDefault }
        val on = TOGGLEABLE_GROUPS.first { !it.onByDefault }
        var saved = LayerChoices.with(emptySet(), off.id, false)
        saved = LayerChoices.with(saved, on.id, true)
        val hidden = LayerChoices.hidden(saved)
        assertTrue(off.id in hidden)
        assertFalse(on.id in hidden)
        // Flipped back: one entry per group, the latest.
        saved = LayerChoices.with(saved, off.id, true)
        assertFalse(off.id in LayerChoices.hidden(saved))
        assertEquals(2, saved.size)
    }

    /**
     * Contours, public lands and the rest of the map lost their switches. A
     * choice saved before that would keep one hidden for good, with nothing
     * left in the sheet to bring it back.
     */
    @Test
    fun `a group with no switch is drawn whatever was saved for it`() {
        val saved = setOf("contours=0", "publiclands=0", "hillshade=0")
        assertEquals(LayerChoices.hidden(emptySet()), LayerChoices.hidden(saved))
    }

    /**
     * Waypoints was split out of the switch that held tracks and places
     * together; someone who had turned that off would find their places
     * back on the map after an update.
     */
    @Test
    fun `Waypoints starts from the choice saved for the old My Tracks switch`() {
        val hidden = LayerChoices.hidden(setOf("custom_tracks=0"))
        assertTrue("custom_tracks" in hidden)
        assertTrue("saved_places" in hidden)
        // Its own choice wins once there is one.
        assertFalse("saved_places" in LayerChoices.hidden(setOf("custom_tracks=0", "saved_places=1")))
    }

    /** What the sheet offers, and under which heading, the same as the web's menu. */
    @Test
    fun `the sheet offers the same switches as the web under its two headings`() {
        assertEquals(
            listOf("long_trails", "labels", "poi_db_icons", "wildfires"),
            TOGGLEABLE_GROUPS.filter { it.section == LayerSection.MAP }.map { it.id },
        )
        assertEquals(
            listOf("custom_tracks", "saved_places", "activity_tracks"),
            TOGGLEABLE_GROUPS.filter { it.section == LayerSection.DATA }.map { it.id },
        )
    }

    @Test
    fun `a retired group or a garbled entry changes nothing`() {
        assertEquals(LayerChoices.hidden(emptySet()), LayerChoices.hidden(setOf("retired=1", "garbled")))
    }
}
