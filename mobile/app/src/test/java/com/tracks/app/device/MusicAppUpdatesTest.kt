// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.device

import androidx.test.core.app.ApplicationProvider
import com.tracks.app.device.MusicAppUpdates.Known
import com.tracks.app.device.MusicAppUpdates.Plan
import com.tracks.app.device.MusicAppUpdates.Report
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/**
 * When the phone sends the watch a new Tracks Music, and when it says the
 * watch would not take one. A wrong Send costs minutes of Bluetooth every
 * sync; a wrong Refused asks someone to delete their songs.
 */
@RunWith(RobolectricTestRunner::class)
@Config(application = android.app.Application::class)
class MusicAppUpdatesTest {

    private val new = "aaaa1111"
    private val old = "bbbb2222"

    private fun plan(report: Report? = null, sent: String? = null, installedSize: Long? = null, bundled: String? = new) =
        MusicAppUpdates.plan(bundled, bundledSize = 1000, known = Known(report, sent), installedSize = installedSize)

    /** The app said it runs the phone's build: nothing to do, whatever its size. */
    @Test
    fun `an app reporting the phone's build is current`() {
        assertEquals(Plan.Current, plan(Report(new), installedSize = 5))
    }

    /** An old copy is sent the new build. */
    @Test
    fun `an app reporting another build is sent the new one`() {
        assertEquals(Plan.Send, plan(Report(old)))
    }

    /** Today's copies say nothing about their build; they are older than ids. */
    @Test
    fun `an app that names no build is sent the new one`() {
        assertEquals(Plan.Send, plan(Report(null)))
    }

    /** Sent, and the app has not opened since: sending again would only repeat it. */
    @Test
    fun `a build already sent is waited for, not sent again`() {
        assertEquals(Plan.Waiting, plan(sent = new, installedSize = 1))
    }

    /** The first word from the app after the send settles it. */
    @Test
    fun `an app still reporting its old build after the send was refused`() {
        assertEquals(Plan.Refused, plan(Report(old), sent = new))
        assertEquals(Plan.Refused, plan(Report(null), sent = new))
    }

    /** A copy sent an earlier build is due this one, not counted as refusing it. */
    @Test
    fun `an app refusing an earlier build is sent the new one`() {
        assertEquals(Plan.Send, plan(Report(old), sent = "cccc3333"))
    }

    /** Before the app has said anything, the listed size stands in. */
    @Test
    fun `with no word from the app its size decides`() {
        assertEquals(Plan.Current, plan(installedSize = 1000))
        assertEquals(Plan.Send, plan(installedSize = 999))
        assertEquals(Plan.Send, plan())
    }

    /** A bundle from before ids has nothing to compare, so it never sends. */
    @Test
    fun `a bundle without an id sends nothing`() {
        assertEquals(Plan.Current, plan(Report(old), bundled = null))
    }

    private fun store() = MusicAppUpdates.Store(ApplicationProvider.getApplicationContext())

    /** What the old copy said must not be read as the new one's answer. */
    @Test
    fun `sending forgets what the old copy said`() {
        val store = store()
        store.reported("watch-1", old)
        store.sent("watch-1", new)
        assertEquals(Known(report = null, sent = new), store.known("watch-1"))
        store.reported("watch-1", new)
        assertEquals(Plan.Current, MusicAppUpdates.plan(new, 1000, store.known("watch-1"), null))
    }

    /** "Named no build" and "has not said" are different answers. */
    @Test
    fun `an app naming no build is kept apart from one not heard from`() {
        val store = store()
        assertEquals(null, store.known("watch-2").report)
        store.reported("watch-2", null)
        assertEquals(Report(null), store.known("watch-2").report)
    }

    /** One watch's record says nothing about another's. */
    @Test
    fun `each watch is kept apart`() {
        val store = store()
        store.sent("watch-3", new)
        assertEquals(null, store.known("watch-4").sent)
    }

    /** The pill says it once per build; the Music screen keeps the offer. */
    @Test
    fun `a refusal is told once per build`() {
        val store = store()
        assertFalse(store.wasToldRefused("watch-5", new))
        store.toldRefused("watch-5", new)
        assertTrue(store.wasToldRefused("watch-5", new))
        assertFalse(store.wasToldRefused("watch-5", "dddd4444"))
    }
}
