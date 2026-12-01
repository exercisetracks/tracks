// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.map

import com.tracks.core.api.TileVersions
import com.tracks.core.api.TracksJson
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Test

/**
 * The key the phone refetches its map style by: what the server has that the
 * style is written from (PendingRegions.coverageKey).
 */
class ServerCoverageTest {

    /**
     * Installing a public-lands pack on the server changes no area, so a key
     * of areas alone never moved: the phone kept a style naming the old
     * regions until a cold start, and drew their public land from the wrong
     * archive (twice, from the pack and the overlay, once a style had a pack).
     */
    @Test
    fun `a change in the public-land regions alone changes the key`() {
        val before = PendingRegions.coverageKey(setOf(1, 2), listOf("xa"))
        assertNotEquals(before, PendingRegions.coverageKey(setOf(1, 2), listOf("xa", "xb")))
        assertNotEquals(before, PendingRegions.coverageKey(setOf(1, 2), emptyList()))
    }

    /** Each change refetches the whole style, so the same answer must not read as one. */
    @Test
    fun `the same areas and regions give the same key in any order`() {
        assertEquals(
            PendingRegions.coverageKey(setOf(1, 2), listOf("xa", "xb")),
            PendingRegions.coverageKey(setOf(2, 1), listOf("xb", "xa")),
        )
    }

    /**
     * A request that failed says nothing about the regions. Read as "none",
     * each dropped request would refetch the style and the next good one
     * refetch it again.
     */
    @Test
    fun `regions the server could not be asked for stay as last seen`() {
        val last = PendingRegions.coverageKey(setOf(1), listOf("xa"))
        assertEquals(last, PendingRegions.coverageKey(setOf(1), null, last))
        // The areas still count on their own.
        assertNotEquals(last, PendingRegions.coverageKey(setOf(1, 3), null, last))
    }

    /**
     * The server leaves the field out when it has no pack. Read as none, a
     * server without packs keeps the key from before regions were part of
     * it, so updating the app refetches nothing there.
     */
    @Test
    fun `a version response without public lands names no regions`() {
        val none = TracksJson.decodeFromString<TileVersions>("""{"master_overlay": 5, "merged": "m1", "cells": null}""")
        assertEquals(emptyList<String>(), none.publicLandRegions)
        assertEquals(setOf("1", "2"), PendingRegions.coverageKey(setOf(1, 2), none.publicLandRegions))
        val some = TracksJson.decodeFromString<TileVersions>(
            """{"merged": "m1", "cells": {"cells": {}}, "publiclands": {"regions": ["xa"]}}""",
        )
        assertEquals(listOf("xa"), some.publicLandRegions)
    }
}
