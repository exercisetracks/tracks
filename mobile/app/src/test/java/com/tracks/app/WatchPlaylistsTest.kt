// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app

import com.tracks.core.api.RemotePlaylist
import com.tracks.core.api.RemotePlaylistList
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/**
 * The watch's built-in "Liked songs" and "Recently played" beside the server's
 * own playlists.
 *
 * Built-ins were once dropped for a server playlist of the same name, with the
 * tick moved over. A watch set up that way followed a "Recently played" smart
 * playlist Navidrome only refreshes for its owner, and synced the same four
 * songs for weeks while the real play history grew.
 */
class WatchPlaylistsTest {

    private fun remote(vararg names: Pair<String, String>) = RemotePlaylistList(
        playlists = names.map { (id, name) -> RemotePlaylist(id, name, 10) },
        starredCount = 460,
        recentCount = 50,
    )

    @Test
    fun `the built-ins are offered even when the server has playlists of the same names`() {
        val out = watchPlaylistsFor(remote("p1" to "Liked Songs", "p9" to "recently-played", "p2" to "Dancing"))

        assertEquals(listOf("~starred", "~recent", "p1", "p9", "p2"), out.map { it.id })
    }

    @Test
    fun `a server playlist named like a built-in says it is the server's`() {
        val out = watchPlaylistsFor(remote("p9" to "Recently Played", "p2" to "Dancing")).associateBy { it.id }

        assertEquals("Playlist on your server", out.getValue("p9").note)
        assertNull(out.getValue("p2").note)
        assertEquals("Your play history", out.getValue("~recent").note)
    }

    @Test
    fun `built-ins carry the server's counts`() {
        val out = watchPlaylistsFor(remote())

        assertEquals(listOf(460, 50), out.map { it.songCount })
    }
}
