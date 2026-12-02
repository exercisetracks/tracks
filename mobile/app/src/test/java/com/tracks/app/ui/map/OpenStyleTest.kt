// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.map

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.async
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.yield
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.IOException

/**
 * The Map tab waited for the server before showing the style it had on disk,
 * so with no server in reach it opened only once the request gave up.
 */
class OpenStyleTest {

    @Test
    fun `the cached style is shown before the server answers`() = runBlocking {
        val shown = mutableListOf<String>()
        val answer = CompletableDeferred<String>()
        val opening = async { openStyle("cached", shown::add) { answer.await() } }
        yield()
        assertEquals(listOf("cached"), shown)
        answer.complete("fresh")
        assertNull(opening.await())
        assertEquals(listOf("cached", "fresh"), shown)
    }

    @Test
    fun `a fresh style the same as the cached one is not shown again`() = runBlocking {
        // Each document shown is a full style reload on the map.
        val shown = mutableListOf<String>()
        openStyle("same", shown::add) { "same" }
        assertEquals(listOf("same"), shown)
    }

    @Test
    fun `no server leaves the cached style up and says why`() = runBlocking {
        val shown = mutableListOf<String>()
        val failure = openStyle("cached", shown::add) { throw IOException("unreachable") }
        assertEquals(listOf("cached"), shown)
        assertTrue(failure is IOException)
    }
}
