// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.map

import android.app.Application
import android.database.sqlite.SQLiteDatabase
import com.tracks.core.api.OfflineRange
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

/**
 * The phone's copy of the Census Bureau's blocks: what a search reads back,
 * and what a download replaces. Against SQLite itself, because the reading
 * is SQL a list could not catch out (a number bound as text is never between
 * two numbers).
 */
@RunWith(RobolectricTestRunner::class)
@Config(application = Application::class)
class OfflineRangesTest {

    private val app: Application get() = RuntimeEnvironment.getApplication()
    private val store by lazy { OfflineRanges(app) }

    private fun range(
        id: Long,
        street: String,
        lat: Double = 40.0,
        lng: Double = -150.27,
        left: Pair<Int, Int>? = null,
        right: Pair<Int, Int>? = 100 to 198,
    ) = OfflineRange(id, street, "_p~iF~ps|U", lat, lng,
        left?.first, left?.second, left?.let { "O" }, right?.first, right?.second, right?.let { "E" })

    private fun ids(words: Set<String>, exactly: Boolean = false, value: Int? = null) =
        store.of(words, exactly, value, null, null, 50).map { it.id }.toSet()

    @Test
    fun `nothing is read, and no database made, before a block is downloaded`() {
        assertTrue(ids(setOf("maple")).isEmpty())
        assertFalse(app.getDatabasePath(OfflineRanges.NAME).exists())
    }

    @Test
    fun `a street is found by every word of its name, in either spelling`() {
        store.put(store.nextGeneration(), listOf(
            range(1, "N Maple St"), range(2, "Maple Ave"), range(3, "Maple Grove Rd"), range(4, "Juniper Holw"),
        ))
        assertEquals(setOf(1L, 2L, 3L), ids(setOf("maple")))
        assertEquals("a street of those words and no others", setOf(2L), ids(setOf("maple"), exactly = true))
        assertEquals(setOf(1L), ids(setOf("north", "maple")))
        assertEquals(setOf(4L), ids(setOf("juniper", "hollow"), exactly = true))
        assertTrue(ids(setOf("maple", "elm")).isEmpty())
    }

    @Test
    fun `only blocks whose range holds the number are read, whichever way they run`() {
        store.put(store.nextGeneration(), listOf(
            range(1, "Maple St", left = 101 to 199, right = null),
            range(2, "Maple St", right = 298 to 200),
            range(3, "Maple St", right = 300 to 398),
        ))
        assertEquals(setOf(1L), ids(setOf("maple"), value = 150))
        assertEquals(setOf(2L), ids(setOf("maple"), value = 250))
        assertTrue(ids(setOf("maple"), value = 50).isEmpty())
    }

    @Test
    fun `the nearest come first, and no more than asked for`() {
        store.put(store.nextGeneration(), (0 until 3).map { range(it + 1L, "Maple St", lat = 40.0 + it * 0.1) })
        val read = store.of(setOf("maple"), false, 150, 40.19, -150.27, 2)
        assertEquals(listOf(3L, 2L), read.map { it.id })
        assertEquals("Maple St", read[0].street)
        assertEquals(100 to 198, read[0].rightFrom to read[0].rightTo)
    }

    @Test
    fun `a finished download deletes the blocks of its box it did not send`() {
        val first = store.nextGeneration()
        store.put(first, listOf(
            range(1, "Maple St", lat = 40.0), range(2, "Maple St", lat = 40.01), range(3, "Elm St", lat = 45.0, lng = -140.0),
        ))
        // The server rebuilt the area: block 2 is now block 9, and 1 is sent again.
        val second = store.nextGeneration()
        store.put(second, listOf(range(1, "Maple St", lat = 40.0), range(9, "Maple St", lat = 40.01)))
        assertEquals("nothing goes before the whole box has arrived", setOf(1L, 2L, 9L), ids(setOf("maple")))

        store.purge(second, -151.0, 39.0, -150.0, 41.0)

        assertEquals(setOf(1L, 9L), ids(setOf("maple")))
        assertEquals("another area's, outside the box", setOf(3L), ids(setOf("elm")))
    }

    @Test
    fun `taking an area off the phone keeps the blocks of the areas left`() {
        store.put(store.nextGeneration(), listOf(
            range(1, "Maple St", lat = 40.0), range(2, "Maple St", lat = 45.0, lng = -140.0), range(3, "Elm St", lat = 45.0, lng = -140.0),
        ))
        store.retainWithin(listOf(listOf(-151.0, 39.0, -150.0, 41.0)))
        assertEquals(setOf(1L), ids(setOf("maple")))
        assertTrue(ids(setOf("elm")).isEmpty())
    }

    @Test
    fun `clear forgets every block and gives back their space`() {
        store.put(store.nextGeneration(), (1..3000L).map { range(it, "Maple $it", lat = 40.0 + it * 1e-4) })
        val full = store.storedBytes()
        assertEquals(50, ids(setOf("maple")).size)

        store.clear()

        assertTrue(ids(setOf("maple")).isEmpty())
        assertTrue("$full, then ${store.storedBytes()}", store.storedBytes() < full / 4)
    }

    @Test
    fun `a street's words are worked out again when the word tables change`() {
        store.put(store.nextGeneration(), listOf(range(1, "Juniper Holw")))
        // As a release whose tables did not yet know "Holw" stored it.
        SQLiteDatabase.openDatabase(app.getDatabasePath(OfflineRanges.NAME).path, null, SQLiteDatabase.OPEN_READWRITE).use {
            it.execSQL("UPDATE street_words SET word = 'holw' WHERE word = 'hollow'")
            it.execSQL("UPDATE meta SET value = 'older' WHERE key = 'words'")
        }

        val reopened = OfflineRanges(app)

        assertEquals(listOf(1L), reopened.of(setOf("juniper", "hollow"), true, null, null, null, 5).map { it.id })
    }
}
