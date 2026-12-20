// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.map

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Notes on a drawn track or saved place: what an edit writes, and the GPX that carries them. */
class ItemNotesTest {
    @Test
    fun `an edit is saved trimmed`() {
        // Whitespace the keyboard left is not part of the note.
        assertEquals("Dry by August.", notesToSave("Old", "  Dry by August.\n"))
    }

    @Test
    fun `opening the notes and leaving them alone writes nothing`() {
        // Null is "leave alone" to the update, so reading notes does not
        // become an edit that syncs to every other device.
        assertNull(notesToSave("Dry by August.", "Dry by August."))
        assertNull(notesToSave(null, "   "))
    }

    @Test
    fun `emptying the box clears the notes`() {
        // "" rather than null, which would leave the old notes in place.
        assertEquals("", notesToSave("Dry by August.", ""))
    }

    @Test
    fun `a place's notes go out as its GPX description, escaped`() {
        val gpx = Gpx.place("Spring", 10.0, -150.0, null, "Gate <locked> & chained")
        assertTrue(gpx.contains("<desc>Gate &lt;locked&gt; &amp; chained</desc>"))
        assertFalse(Gpx.place("Spring", 10.0, -150.0, null).contains("<desc>"))
    }

    @Test
    fun `a track's notes go out as its GPX description`() {
        val line = listOf(listOf<Double?>(-150.0, 10.0), listOf<Double?>(-150.01, 10.01))
        assertTrue(Gpx.track("Loop", line, "Ford is deep").contains("<desc>Ford is deep</desc>"))
        assertFalse(Gpx.track("Loop", line).contains("<desc>"))
    }
}
