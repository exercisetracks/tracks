// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.map

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * A downloaded area asked for in pieces the server's offline exports accept.
 * Before these, an area over 3° a side was refused outright and got no
 * offline places or routing at all.
 */
class OfflineChunksTest {

    @Test
    fun `a small area is asked for whole`() {
        assertEquals(listOf(listOf(-150.0, 39.0, -149.0, 40.0)), offlineChunks(-150.0, 39.0, -149.0, 40.0))
    }

    @Test
    fun `a state-sized area is cut into pieces the server accepts that cover it exactly`() {
        val pieces = offlineChunks(-160.05, 30.0, -153.05, 34.0)
        assertEquals(6, pieces.size)
        pieces.forEach { (w, s, e, n) ->
            assertTrue("$w..$e is too wide", e - w <= 3.0)
            assertTrue("$s..$n is too tall", n - s <= 3.0)
        }
        assertEquals(-160.05, pieces.minOf { it[0] }, 0.0)
        assertEquals(30.0, pieces.minOf { it[1] }, 0.0)
        assertEquals(-153.05, pieces.maxOf { it[2] }, 0.0)
        assertEquals(34.0, pieces.maxOf { it[3] }, 0.0)
        // Neighbours share an edge, so nothing falls between them.
        val columns = pieces.map { it[0] }.distinct().sorted()
        val ends = pieces.map { it[2] }.distinct().sorted()
        assertEquals(columns.drop(1), ends.dropLast(1))
    }
}
