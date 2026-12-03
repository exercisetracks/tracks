// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app

import com.tracks.core.api.SyncHttpException
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.delay
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

@OptIn(ExperimentalCoroutinesApi::class)
class LiveSyncTest {

    private data class Wait(val since: Long, val entities: List<String>?, val hold: Int)

    /** A server: each wait takes `answer`'s say, holding for its full time on a no. */
    private class Server {
        var cursor = 0L
        val waits = mutableListOf<Wait>()
        var pulls = 0
        var answer: (Wait) -> Boolean = { false }
        var failWith: Exception? = null
        var cursorMovesOnPull = true
    }

    private fun TestScope.live(server: Server, allowed: () -> Boolean = { true }): LiveSync {
        val live = LiveSync(
            scope = backgroundScope,
            linked = { true },
            cursor = { server.cursor },
            wait = { since, entities, hold ->
                val w = Wait(since, entities, hold)
                server.waits += w
                server.failWith?.let { throw it }
                if (server.answer(w)) true else { delay(hold * 1000L); false }
            },
            pull = { server.pulls++; if (server.cursorMovesOnPull) server.cursor++ },
            backgroundAllowed = allowed,
        )
        live.start()
        return live
    }

    @Test
    fun `nothing is asked while the app is closed and nothing holds the process`() = runTest {
        // Without a foreground service Android cuts a backgrounded app off the
        // network anyway; a wait then is only a failure loop.
        val server = Server()
        live(server)
        advanceTimeBy(10 * 60_000L)
        assertEquals(0, server.waits.size)
    }

    @Test
    fun `on screen it waits for everything and pulls when told`() = runTest {
        val server = Server().apply { answer = { it.since == 0L } }
        live(server).appVisible(true)
        runCurrent()
        assertEquals(Wait(0, null, 55), server.waits.first())
        assertEquals(1, server.pulls)
        advanceTimeBy(LiveSync.BETWEEN_PULLS_MS + 1)
        // Back to waiting, from the new cursor.
        assertEquals(1L, server.waits.last().since)
    }

    @Test
    fun `held in the background it waits for settings only, and longer`() = runTest {
        // Every web edit must not cost a pocketed phone a pull; a sent route
        // is a settings change.
        val server = Server()
        live(server).processHeld(true)
        runCurrent()
        assertEquals(Wait(0, listOf("settings"), 170), server.waits.single())
    }

    @Test
    fun `in the background it does not wait on a metered network`() = runTest {
        var allowed = false
        val server = Server()
        live(server) { allowed }.processHeld(true)
        advanceTimeBy(5 * 60_000L)
        assertEquals(0, server.waits.size)
        // Home, on Wi-Fi: listening starts within a recheck.
        allowed = true
        advanceTimeBy(LiveSync.RECHECK_MS + 1)
        assertTrue(server.waits.isNotEmpty())
    }

    @Test
    fun `coming on screen widens a background wait at once`() = runTest {
        // The wait in flight is for settings only; the app opening must not
        // sit out the rest of its 170 seconds before seeing other changes.
        val server = Server()
        val live = live(server)
        live.processHeld(true)
        runCurrent()
        live.appVisible(true)
        runCurrent()
        assertEquals(Wait(0, null, 55), server.waits.last())
    }

    @Test
    fun `a pull that does not move the cursor is not retried in a loop`() = runTest {
        // Otherwise the server's yes would come straight back, and the phone
        // would pull as fast as the network allows.
        val server = Server().apply { answer = { true }; cursorMovesOnPull = false }
        live(server).appVisible(true)
        advanceTimeBy(LiveSync.STALLED_MS - 1)
        assertEquals(1, server.pulls)
        advanceTimeBy(2)
        assertEquals(2, server.pulls)
    }

    @Test
    fun `a server without the endpoint is asked once, not on a timer`() = runTest {
        val server = Server().apply { failWith = SyncHttpException(404, "Not Found") }
        live(server).appVisible(true)
        advanceTimeBy(30 * 60_000L)
        assertEquals(1, server.waits.size)
    }

    @Test
    fun `no network backs off instead of spinning`() = runTest {
        val server = Server().apply { failWith = java.io.IOException("no route to host") }
        live(server).appVisible(true)
        advanceTimeBy(60_000L)
        // 15 s, then 30 s: three tries in the first minute, not hundreds.
        assertEquals(3, server.waits.size)
    }

    @Test
    fun `backoff grows to five minutes and stays there`() {
        assertEquals(15_000L, LiveSync.backoffMs(1))
        assertEquals(30_000L, LiveSync.backoffMs(2))
        assertEquals(LiveSync.MAX_BACKOFF_MS, LiveSync.backoffMs(20))
    }
}
