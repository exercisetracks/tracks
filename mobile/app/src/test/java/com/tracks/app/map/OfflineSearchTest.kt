// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.map

import android.app.Application
import android.database.sqlite.SQLiteDatabase
import com.tracks.core.api.SEARCH_PACK_FORMAT
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.io.File

/**
 * Offline search against search packs the server built: spec/fixtures/
 * search_pack.sqlite, one cell of invented ground, and search_shared.sqlite,
 * its category table, both written by the server's own builder
 * (backend/tests/test_services/test_search_packs.py). Read with SQLite
 * itself, because the reading is SQL a list could not catch out, and from
 * the server's files, because the words a street is found by are the ones
 * the server stored: a pack the phone reads differently from how the server
 * wrote it finds nothing, and every case here would say so.
 */
@RunWith(RobolectricTestRunner::class)
@Config(application = Application::class)
class OfflineSearchTest {

    @get:Rule
    val tmp = TemporaryFolder()

    private val fixtures: File by lazy {
        var dir: File? = File("").absoluteFile
        while (dir != null && !File(dir, "spec/fixtures/search_pack.sqlite").exists()) dir = dir.parentFile
        File(dir!!, "spec/fixtures")
    }

    /** The fixture's cell, 8/21/96, and a copy of each pack to read. */
    private fun held(pack: File = copy("search_pack.sqlite"), shared: File? = copy("search_shared.sqlite")) =
        OfflineSearch.Held(listOf(OfflineSearch.Cell(21, 96, pack)), shared)

    private fun copy(name: String): File =
        File(fixtures, name).copyTo(File(tmp.root, "${System.nanoTime()}-$name"))

    private fun search(query: String, held: OfflineSearch.Held = held()) =
        runBlocking { OfflineSearch { held }.search(query, 40.0, -150.27) }

    @Test
    fun `the packs are in the format this phone reads`() {
        SQLiteDatabase.openDatabase(File(fixtures, "search_pack.sqlite").path, null, SQLiteDatabase.OPEN_READONLY).use { db ->
            db.rawQuery("SELECT value FROM meta WHERE key = 'format'", null).use {
                assertTrue(it.moveToFirst())
                assertEquals(SEARCH_PACK_FORMAT.toString(), it.getString(0))
            }
        }
    }

    @Test
    fun `a mapped house is found by its number and street`() {
        val hits = search("120 Juniper Ln").hits
        assertEquals(listOf("120 Juniper Lane, Fairview"), hits.map { it.name })
        assertEquals("Address", hits[0].description)
        assertEquals(40.0212, hits[0].lat, 1e-9)
    }

    @Test
    fun `a directional typed short is the one the server wrote out`() {
        // The server stored "N Alder Street" under north and alder.
        assertEquals(listOf("12A N Alder Street"), search("12A North Alder St").hits.map { it.name })
    }

    @Test
    fun `a number nobody mapped is placed along its census block`() {
        val hit = search("150 Juniper Ln").hits.single()
        assertEquals("≈ 150 Juniper Ln", hit.name)
        assertEquals("Address (estimated)", hit.description)
        // Even, so on the right side, numbered 100 to 198: about halfway along.
        assertEquals(-150.272 + 0.002 * 50 / 98, hit.lng, 1e-5)
    }

    @Test
    fun `a number past every block is answered with the street itself`() {
        val hit = search("9000 Alder Ct").hits.single()
        assertEquals("Alder Ct", hit.name)
        assertEquals("Street · 9000 not found", hit.description)
    }

    @Test
    fun `two streets are answered with the corner where they meet`() {
        val hit = search("Juniper and Alder").hits.single()
        assertEquals("Juniper Lane & N Alder Street", hit.name)
        assertEquals("Intersection", hit.description)
    }

    @Test
    fun `a category is answered with that kind of place, nearest first`() {
        val found = search("cafes")
        assertEquals("cafes", found.category)
        assertEquals(listOf("Alder Cafe", "Harbor Coffee"), found.hits.map { it.name })
        assertEquals(listOf("Maple Fuel"), search("nearest gas stations").hits.map { it.name })
    }

    @Test
    fun `a name is found however it is capitalised, accents included`() {
        // The pack holds each name lower-cased by the server, and the phone
        // lower-cases what was typed the same way, accented letters too.
        assertEquals(listOf("Café École"), search("ÉCOLE").hits.map { it.name })
        assertEquals("Pizza", search("café").hits.single().description)
    }

    @Test
    fun `the map marks a category only inside the view`() {
        val search = OfflineSearch { held() }
        val all = runBlocking { search.inView("cafes", -150.28, 40.01, -150.24, 40.04) }
        assertEquals(setOf("Alder Cafe", "Harbor Coffee"), all.hits.map { it.name }.toSet())
        val west = runBlocking { search.inView("cafes", -150.28, 40.01, -150.26, 40.025) }
        assertEquals(listOf("Alder Cafe"), west.hits.map { it.name })
        assertTrue(runBlocking { search.inView("juniper", -150.28, 40.01, -150.24, 40.04) }.hits.isEmpty())
    }

    @Test
    fun `only the cells under the view are read`() {
        val cell = OfflineSearch.Cell(21, 96, File("unused"))
        assertTrue(OfflineSearch.overlaps(cell, -150.28, 40.01, -150.24, 40.04))
        assertFalse(OfflineSearch.overlaps(cell, -140.0, 40.01, -139.9, 40.04))
        assertFalse(OfflineSearch.overlaps(cell, -150.28, 10.0, -150.24, 10.1))
    }

    @Test
    fun `a pack in another format is not read`() {
        // Misread, it would answer wrongly; the server offers only the format
        // the phone asks for, so this is a file from somewhere else.
        val pack = copy("search_pack.sqlite")
        SQLiteDatabase.openDatabase(pack.path, null, SQLiteDatabase.OPEN_READWRITE).use {
            it.execSQL("UPDATE meta SET value = '${SEARCH_PACK_FORMAT + 1}' WHERE key = 'format'")
        }
        assertTrue(search("120 Juniper Ln", held(pack)).hits.isEmpty())
    }

    @Test
    fun `a pack that cannot be read is passed over and the rest still answer`() {
        val broken = File(tmp.root, "broken.sqlite").apply { writeText("not a database") }
        val both = OfflineSearch.Held(
            listOf(OfflineSearch.Cell(20, 96, broken), OfflineSearch.Cell(21, 96, copy("search_pack.sqlite"))),
            copy("search_shared.sqlite"),
        )
        assertEquals(listOf("Juniper Trailhead"), search("trailhead", both).hits.map { it.name })
    }

    @Test
    fun `with no shared pack nothing is a category and names still answer`() {
        val found = search("cafes", held(shared = null))
        assertNull(found.category)
        assertTrue(found.hits.isEmpty())
        assertEquals(listOf("Alder Cafe"), search("alder cafe", held(shared = null)).hits.map { it.name })
    }

    @Test
    fun `a pack taken off the phone is no longer searched`() {
        var now = held()
        val search = OfflineSearch { now }
        assertEquals(1, runBlocking { search.search("trailhead") }.hits.size)
        now = OfflineSearch.Held()
        assertTrue(runBlocking { search.search("trailhead") }.hits.isEmpty())
    }

    @Test
    fun `forgetting the old index deletes it and nothing else`() {
        val app = org.robolectric.RuntimeEnvironment.getApplication()
        val old = listOf("offline_poi.json", "offline_corners.json", "offline_addresses.json.part")
            .map { File(app.filesDir, it).apply { writeText("[]") } }
        val blocks = app.getDatabasePath("offline_ranges.db").apply { parentFile!!.mkdirs(); writeText("x") }
        val kept = File(app.filesDir, "map-packs.json").apply { writeText("{}") }
        OfflineSearch.forgetOldIndex(app)
        assertTrue(old.none(File::exists))
        assertFalse(blocks.exists())
        assertTrue(kept.exists())
    }
}
