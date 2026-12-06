// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.map.packs

import android.app.Application
import androidx.test.core.app.ApplicationProvider
import com.tracks.core.api.PackCell
import com.tracks.core.api.PackEntry
import com.tracks.core.api.PackManifest
import com.tracks.core.api.PackResponse
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowStatFs
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.security.MessageDigest
import okhttp3.ResponseBody.Companion.toResponseBody

@RunWith(RobolectricTestRunner::class)
@Config(application = Application::class)
class PackStoreTest {

    private lateinit var store: PackStore
    private val fixture = File(javaClass.getResource("/pmtiles/fixture.pmtiles")!!.toURI())

    @Before
    fun setUp() {
        val app = ApplicationProvider.getApplicationContext<Application>()
        File(app.filesDir, "map-packs.json").delete()
        store = PackStore(app)
        // Plenty of room unless a test says otherwise.
        ShadowStatFs.registerStats(store.root().apply { mkdirs() }, 1_000_000, 900_000, 900_000)
    }

    private fun manifest(vararg cells: Pair<String, String>, shared: String? = "s1") = PackManifest(
        cells = cells.map { (cell, v) ->
            PackCell(cell, covered = true, layers = mapOf("basemap" to PackEntry(v, 100, null, "/api/maps/packs/$cell/basemap?v=$v")))
        },
        shared = if (shared == null) emptyMap()
        else mapOf("world" to PackEntry(shared, 100, null, "/api/maps/packs/shared/world?v=$shared")),
    )

    private fun sha(b: ByteArray) = MessageDigest.getInstance("SHA-256").digest(b).joinToString("") { "%02x".format(it) }

    /** A server that serves `body` honouring Range/If-Range, optionally dropping the connection. */
    private class FakeServer(var body: ByteArray, var etag: String, var dropAfter: Int? = null, var status: Int? = null) :
        PackDownloader.Fetch {
        val asked = mutableListOf<Pair<Long, String?>>()
        override suspend fun fetch(
            url: String, from: Long, ifRange: String?,
            onStatus: (Int, String?) -> Unit, sink: suspend (ByteArray, Int) -> Unit,
        ): PackResponse {
            asked += from to ifRange
            status?.let { return PackResponse(it, null, null) }
            val partial = from > 0 && ifRange == "\"$etag\""
            val start = if (partial) from.toInt() else 0
            val code = if (partial) 206 else 200
            onStatus(code, "\"$etag\"")
            var sent = 0
            for (i in start until body.size step 7) {
                val chunk = body.copyOfRange(i, minOf(i + 7, body.size))
                if (dropAfter != null && sent >= dropAfter!!) { dropAfter = null; throw IOException("connection reset") }
                sink(chunk, chunk.size)
                sent += chunk.size
            }
            return PackResponse(code, "\"$etag\"", (body.size - start).toLong())
        }
    }

    private fun downloader(server: PackDownloader.Fetch, refreshed: MutableList<String> = mutableListOf()) =
        PackDownloader(store, server) { refreshed += it.key }

    @Test
    fun a_pack_downloads_verifies_and_serves() = runBlocking {
        store.addArea("A", listOf(0.0, 0.0, 1.0, 1.0), manifest("8/4/4" to "v1"))
        val body = fixture.readBytes()
        val server = FakeServer(body, sha(body))
        assertTrue(downloader(server).run())
        val p = store.state.value.packs.getValue("8/4/4/basemap")
        assertTrue(p.current)
        assertArrayEquals(body, File(p.file!!).readBytes())
    }

    /** One pack dropping does not stop the others; it resumes in the same run. */
    @Test
    fun one_dropped_pack_does_not_stop_the_rest() = runBlocking {
        store.addArea("A", listOf(0.0, 0.0, 1.0, 1.0), manifest("8/4/4" to "v1"))
        val body = fixture.readBytes()
        val server = FakeServer(body, sha(body), dropAfter = 70_000)
        assertTrue(downloader(server).run())
        assertTrue(store.state.value.packs.values.all { it.current })
    }

    @Test
    fun a_dropped_download_resumes_where_it_stopped() = runBlocking {
        store.addArea("A", listOf(0.0, 0.0, 1.0, 1.0), manifest("8/4/4" to "v1", shared = null))
        val body = fixture.readBytes()
        val server = FakeServer(body, sha(body), dropAfter = 70_000)
        assertFalse(downloader(server).run())
        assertFalse(store.state.value.packs.getValue("8/4/4/basemap").current)
        assertTrue(downloader(server).run())
        val resumedFrom = server.asked.last { it.second != null }.first
        assertTrue("asked for the rest, not the whole", resumedFrom >= 70_000)
        assertArrayEquals(body, File(store.state.value.packs.getValue("8/4/4/basemap").file!!).readBytes())
    }

    @Test
    fun a_pack_that_changed_since_the_partial_starts_over() = runBlocking {
        store.addArea("A", listOf(0.0, 0.0, 1.0, 1.0), manifest("8/4/4" to "v1", shared = null))
        val old = fixture.readBytes()
        val server = FakeServer(old, sha(old), dropAfter = 50_000)
        downloader(server).run()
        val new = old.copyOf().also { it[200] = (it[200] + 1).toByte() }
        server.body = new; server.etag = sha(new)
        assertTrue(downloader(server).run())
        assertArrayEquals(new, File(store.state.value.packs.getValue("8/4/4/basemap").file!!).readBytes())
    }

    @Test
    fun a_damaged_download_is_never_served() = runBlocking {
        store.addArea("A", listOf(0.0, 0.0, 1.0, 1.0), manifest("8/4/4" to "v1"))
        val body = fixture.readBytes()
        downloader(FakeServer(body, "0".repeat(64))).run()
        val p = store.state.value.packs.getValue("8/4/4/basemap")
        assertNull(p.file)
        assertNotNull(p.error)
    }

    @Test
    fun a_pack_rebuilt_on_the_server_asks_for_the_manifest_again() = runBlocking {
        store.addArea("A", listOf(0.0, 0.0, 1.0, 1.0), manifest("8/4/4" to "v1"))
        val refreshed = mutableListOf<String>()
        downloader(FakeServer(ByteArray(1), "x", status = 409), refreshed).run()
        assertTrue("8/4/4/basemap" in refreshed)
    }

    @Test
    fun a_full_phone_stops_with_the_reason_not_a_retry_loop() = runBlocking {
        // Free space just over the reserve: nothing more fits.
        ShadowStatFs.registerStats(store.root(), 1_000_000, 1, 1)
        store.addArea("A", listOf(0.0, 0.0, 1.0, 1.0), manifest("8/4/4" to "v1"))
        downloader(FakeServer(fixture.readBytes(), "x")).run()
        val p = store.state.value.packs.getValue("8/4/4/basemap")
        assertEquals(PackStore.State.FAILED, p.state)
        assertTrue(p.error!!.contains("space"))
    }

    @Test
    fun a_newer_version_keeps_the_old_file_serving_until_it_lands() = runBlocking {
        store.addArea("A", listOf(0.0, 0.0, 1.0, 1.0), manifest("8/4/4" to "v1"))
        val body = fixture.readBytes()
        downloader(FakeServer(body, sha(body))).run()
        store.applyManifest(manifest("8/4/4" to "v2"))
        val p = store.state.value.packs.getValue("8/4/4/basemap")
        assertEquals("v2", p.version)
        assertNotNull("still serving v1", p.file)
        assertFalse(p.current)
    }

    @Test
    fun removing_an_area_frees_only_what_no_other_area_needs() = runBlocking {
        val a = store.addArea("A", listOf(0.0, 0.0, 1.0, 1.0), manifest("8/4/4" to "v1", "8/4/5" to "v1"))
        store.addArea("B", listOf(0.0, 0.0, 1.0, 1.0), manifest("8/4/5" to "v1"))
        store.removeArea(a.id)
        val keys = store.state.value.packs.keys
        assertFalse("8/4/4/basemap" in keys)
        assertTrue("8/4/5/basemap" in keys)
        assertTrue("shared/world" in keys)
    }

    @Test
    fun tiles_are_found_in_the_pack_that_holds_them() = runBlocking {
        store.addArea("A", listOf(0.0, 0.0, 1.0, 1.0), manifest("8/4/4" to "v1"))
        val body = fixture.readBytes()
        downloader(FakeServer(body, sha(body))).run()
        // The fixture holds z0-7, so the shared world pack answers low zooms.
        assertArrayEquals("3/1/1".toByteArray(), store.tile("basemap", 3, 1, 1))
        assertNull("nothing for an unsaved layer", store.tile("master_contours", 9, 10, 10))
    }

    @Test
    fun the_registry_survives_the_process_and_resumes_what_was_running() {
        store.addArea("A", listOf(0.0, 0.0, 1.0, 1.0), manifest("8/4/4" to "v1"))
        store.markDownloading("8/4/4/basemap", 10)
        val again = PackStore(ApplicationProvider.getApplicationContext<Application>())
        assertEquals(PackStore.State.QUEUED, again.state.value.packs.getValue("8/4/4/basemap").state)
        assertEquals(1, again.state.value.areas.size)
    }

    /**
     * An area saved before places were versioned had `"extras": true` even
     * when a state-sized box had been refused both; reading that as done
     * would leave it without routing or offline search for good.
     */
    @Test
    fun an_area_marked_done_by_the_old_flag_is_due_its_routing_and_search_again() = runBlocking {
        store.addArea("A", listOf(0.0, 0.0, 1.0, 1.0), manifest("8/4/4" to "v1"))
        assertTrue(downloader(FakeServer(fixture.readBytes(), sha(fixture.readBytes()))).run())
        val registry = File(ApplicationProvider.getApplicationContext<Application>().filesDir, "map-packs.json")
        registry.writeText(registry.readText()
            .replace(Regex(""""routingVersion":\d+,"placesVersion":\d+"""), """"extras":true"""))

        val again = PackStore(ApplicationProvider.getApplicationContext<Application>())

        assertEquals(listOf("A"), again.routingDue().map { it.name })
        assertEquals(listOf("A"), again.searchDue().map { it.name })
    }

    @Test
    fun an_area_is_due_its_routing_only_once_its_maps_are_in_and_until_it_is_fetched() = runBlocking {
        val area = store.addArea("A", listOf(0.0, 0.0, 1.0, 1.0), manifest("8/4/4" to "v1"))
        assertTrue("its maps are still to come", store.routingDue().isEmpty())
        assertTrue(downloader(FakeServer(fixture.readBytes(), sha(fixture.readBytes()))).run())
        assertEquals(1, store.routingDue().size)

        store.markRouted(area.id)
        assertTrue(store.routingDue().isEmpty())
    }

    /** [manifest], with a search pack for each of [cells] and the shared one. */
    private fun withSearch(m: PackManifest, vararg cells: String, version: String = "q1") = m.copy(
        cells = m.cells.map { c ->
            if (c.cell in cells) c.copy(layers = c.layers + ("search" to searchEntry("${c.cell}/search", version))) else c
        } + cells.filter { cell -> m.cells.none { it.cell == cell } }.map { cell ->
            PackCell(cell, covered = true, layers = mapOf("search" to searchEntry("$cell/search", version)))
        },
        shared = m.shared + ("search" to searchEntry("shared/search", version)),
    )

    private fun searchEntry(key: String, v: String) = PackEntry(v, 64, null, "/api/maps/packs/$key?v=$v")

    @Test
    fun an_area_saved_with_its_search_packs_offered_is_not_due_them() {
        store.addArea("A", listOf(0.0, 0.0, 1.0, 1.0), withSearch(manifest("8/4/4" to "v1"), "8/4/4"))
        assertTrue(store.searchDue().isEmpty())
        assertEquals(PackStore.State.QUEUED, store.state.value.packs.getValue("8/4/4/search").state)
        assertNotNull(store.state.value.packs["shared/search"])
    }

    /**
     * Its cells offered no search pack while the server indexed them; were
     * the area taken as done, they would never be asked for again.
     */
    @Test
    fun an_area_saved_while_its_ground_was_indexed_takes_in_its_search_packs_later() {
        val area = store.addArea("A", listOf(0.0, 0.0, 1.0, 1.0),
            manifest("8/4/4" to "v1").copy(pending = true, shared = mapOf("search" to searchEntry("shared/search", "q1"))))
        assertEquals(listOf("A"), store.searchDue().map { it.name })

        store.adoptSearch(area.id, withSearch(manifest("8/4/4" to "v1"), "8/4/4"))

        assertTrue(store.searchDue().isEmpty())
        assertEquals("q1", store.state.value.packs.getValue("8/4/4/search").version)
    }

    /**
     * The rest of a manifest is an update the person is asked about; taking
     * in search packs must not apply it behind their back, nor add packs
     * for cells the area does not cover.
     */
    @Test
    fun taking_in_search_packs_takes_nothing_else() {
        val area = store.addArea("A", listOf(0.0, 0.0, 1.0, 1.0), manifest("8/4/4" to "v1"))
        val newer = withSearch(manifest("8/4/4" to "v2", shared = "s2"), "8/4/4", "8/9/9")

        store.adoptSearch(area.id, newer)

        val packs = store.state.value.packs
        assertEquals("v1", packs.getValue("8/4/4/basemap").version)
        assertEquals("s1", packs.getValue("shared/world").version)
        assertNotNull(packs["8/4/4/search"])
        assertNull("not this area's cell", packs["8/9/9/search"])
        assertNotNull(packs["shared/search"])
    }

    /** A server from before search packs offers none: when it is updated, they come. */
    @Test
    fun an_area_stays_due_its_search_packs_while_the_server_offers_none() {
        val area = store.addArea("A", listOf(0.0, 0.0, 1.0, 1.0), manifest("8/4/4" to "v1"))
        assertEquals(1, store.searchDue().size)
        store.adoptSearch(area.id, manifest("8/4/4" to "v1"))
        assertEquals(1, store.searchDue().size)
        assertTrue(store.extrasDue())
    }

    @Test
    fun a_search_pack_is_kept_as_sqlite_and_checked_as_one() {
        store.addArea("A", listOf(0.0, 0.0, 1.0, 1.0), withSearch(manifest("8/4/4" to "v1"), "8/4/4"))
        val cell = store.state.value.packs.getValue("8/4/4/search")
        val shared = store.state.value.packs.getValue("shared/search")
        assertTrue(store.destination(cell).name.endsWith(".sqlite"))
        assertTrue(store.destination(shared).name.endsWith(".sqlite"))

        val sqlite = "SQLite format 3\u0000".toByteArray() + ByteArray(48)
        listOf(cell, shared).forEach { p ->
            val file = store.destination(p).apply { parentFile!!.mkdirs(); writeBytes(sqlite) }
            store.markReady(p.key, p.version, file)
        }
        store.verifyFiles()
        assertNotNull("a SQLite file is what a search pack is", store.state.value.packs.getValue(cell.key).file)

        store.destination(cell).writeBytes("PMTiles".toByteArray() + ByteArray(sqlite.size - 7))
        store.verifyFiles()
        assertNull(store.state.value.packs.getValue(cell.key).file)
        assertEquals(PackStore.State.QUEUED, store.state.value.packs.getValue(cell.key).state)
    }

    @Test
    fun the_search_packs_held_are_listed_with_their_cells() {
        store.addArea("A", listOf(0.0, 0.0, 1.0, 1.0), withSearch(manifest("8/4/4" to "v1"), "8/4/4"))
        assertTrue("nothing held yet", store.searchPacks().cells.isEmpty())
        val packs = store.state.value.packs
        listOf("8/4/4/search", "shared/search").forEach { key ->
            val p = packs.getValue(key)
            store.markReady(key, p.version, store.destination(p).apply { parentFile!!.mkdirs(); writeText("x") })
        }
        val held = store.searchPacks()
        assertEquals(listOf(4 to 4), held.cells.map { it.x to it.y })
        assertEquals(store.destination(packs.getValue("8/4/4/search")), held.cells.single().file)
        assertEquals(store.destination(packs.getValue("shared/search")), held.shared)
    }

    @Test
    fun the_interceptor_answers_held_tiles_and_passes_the_rest_on() = runBlocking {
        store.addArea("A", listOf(0.0, 0.0, 1.0, 1.0), manifest("8/4/4" to "v1"))
        val body = fixture.readBytes()
        downloader(FakeServer(body, sha(body))).run()
        var reachedNetwork = 0
        val client = okhttp3.OkHttpClient.Builder()
            .addInterceptor(PackInterceptor { store })
            .addInterceptor { chain ->
                reachedNetwork++
                okhttp3.Response.Builder().request(chain.request()).protocol(okhttp3.Protocol.HTTP_1_1)
                    .code(204).message("network").body(ByteArray(0).toResponseBody(null)).build()
            }
            .build()
        fun get(path: String) = client.newCall(okhttp3.Request.Builder()
            .url("https://tracks.example.com$path?v=123").build()).execute()
        get("/api/tiles/basemap/3/1/1.mvt").use { r ->
            assertEquals(200, r.code)
            assertArrayEquals("3/1/1".toByteArray(), r.body!!.bytes())
        }
        assertEquals("a held tile never reaches the network", 0, reachedNetwork)
        get("/api/tiles/master_overlay/12/700/1400.mvt").use { assertEquals(204, it.code) }
        assertEquals(1, reachedNetwork)
    }

    /** A layer the server has nothing for is dropped, not failed: the area completes. */
    @Test
    fun a_pack_the_server_has_nothing_for_is_dropped_not_failed() = runBlocking {
        store.addArea("A", listOf(0.0, 0.0, 1.0, 1.0), manifest("8/4/4" to "v1", shared = null))
        assertTrue(downloader(FakeServer(ByteArray(1), "x", status = 404)).run())
        assertFalse("8/4/4/basemap" in store.state.value.packs)
    }

    /** Wi-Fi blips on a large download are waited out, never counted toward giving up. */
    @Test
    fun repeated_dropped_connections_never_fail_a_pack() = runBlocking {
        store.addArea("A", listOf(0.0, 0.0, 1.0, 1.0), manifest("8/4/4" to "v1", shared = null))
        val body = fixture.readBytes()
        val server = FakeServer(body, sha(body))
        repeat(PackStore.MAX_FAILURES + 2) {
            server.dropAfter = 7
            downloader(server).run()
        }
        val p = store.state.value.packs.getValue("8/4/4/basemap")
        assertEquals(PackStore.State.QUEUED, p.state)
        assertTrue(downloader(server).run())
    }

    /**
     * A pack offered since an area was saved counts as an update, and each
     * pack once. The check counted only held packs whose version moved, so an
     * area saved before the public-land packs existed was never offered them
     * (and, public land being drawn from those packs alone, showed none
     * offline), and a shared pack was counted once per area.
     */
    @Test
    fun packs_offered_since_an_area_was_saved_count_as_an_update_once_each() {
        store.addArea("A", listOf(0.0, 0.0, 1.0, 1.0), manifest("8/4/4" to "v1"))
        store.addArea("B", listOf(0.0, 0.0, 1.0, 1.0), manifest("8/4/5" to "v1"))
        fun later(cell: String) = PackManifest(
            cells = listOf(PackCell(cell, covered = true, layers = mapOf(
                "basemap" to PackEntry("v1", 100, null, "/api/maps/packs/$cell/basemap?v=v1"),
                "publiclands" to PackEntry("p1", 30, null, "/api/maps/packs/$cell/publiclands?v=p1"),
            ))),
            shared = mapOf(
                "world" to PackEntry("s1", 100, null, "/api/maps/packs/shared/world?v=s1"),
                "publiclands-low" to PackEntry("q1", 7, null, "/api/maps/packs/shared/publiclands-low?v=q1"),
            ),
        )
        val held = store.state.value.packs
        assertEquals("nothing new", 0L, PackSaver.updateBytes(held, listOf(manifest("8/4/4" to "v1"), manifest("8/4/5" to "v1"))))
        assertEquals("a moved version", 100L, PackSaver.updateBytes(held, listOf(manifest("8/4/4" to "v2"))))
        assertEquals("new packs, the shared one once", 30L + 30L + 7L,
                     PackSaver.updateBytes(held, listOf(later("8/4/4"), later("8/4/5"))))
    }

    /**
     * Public lands have packs of their own: one shared low-zoom archive below
     * z8, and a pack per cell from z8. Without the mapping the phone
     * held the packs and still asked the server for every public-land tile —
     * so offline, no public land at all.
     */
    @Test
    fun public_land_tiles_come_from_the_low_pack_below_z8_and_the_cell_pack_from_z8() = runBlocking {
        // Both archives hold the same tiles, so only the routing decides which
        // one answers — and each tile names its archive. 9/132/260 lies in
        // the next cell over, which no pack here is for.
        val tiles = arrayOf(5 to Pair(9, 15), 9 to Pair(130, 260), 9 to Pair(132, 260))
        val low = archive("low", *tiles)
        val cell = archive("cell", *tiles)
        val bodies = mapOf("shared/publiclands-low" to low, "8/65/130/publiclands" to cell)
        store.addArea("A", listOf(0.0, 0.0, 1.0, 1.0), PackManifest(
            cells = listOf(PackCell("8/65/130", covered = true, layers = mapOf(
                "publiclands" to PackEntry("c1", cell.size.toLong(), null, "/api/maps/packs/8/65/130/publiclands?v=c1")))),
            shared = mapOf("publiclands-low" to PackEntry("p1", low.size.toLong(), null, "/api/maps/packs/shared/publiclands-low?v=p1")),
        ))
        val server = PackDownloader.Fetch { url, _, _, onStatus, sink ->
            val body = bodies.entries.single { "/${it.key}?" in url }.value
            onStatus(200, "\"${sha(body)}\"")
            sink(body, body.size)
            PackResponse(200, "\"${sha(body)}\"", body.size.toLong())
        }
        assertTrue(downloader(server).run())

        assertArrayEquals("low 5/9/15".toByteArray(), store.tile("master_publiclands", 5, 9, 15))
        assertArrayEquals("cell 9/130/260".toByteArray(), store.tile("master_publiclands", 9, 130, 260))
        assertNull("another cell's tile is not this cell's to answer", store.tile("master_publiclands", 9, 132, 260))
        assertNull("public land is not the overlay", store.tile("master_overlay", 9, 130, 260))
    }

    /**
     * A PMTiles v3 archive holding just `tiles` (z to x/y), uncompressed, each
     * tile's bytes "$name z/x/y". The fixture stops at z7, and a cell pack
     * starts at z8.
     */
    private fun archive(name: String, vararg tiles: Pair<Int, Pair<Int, Int>>): ByteArray {
        val sorted = tiles.map { (z, xy) -> Triple(z, xy.first, xy.second) }
            .sortedBy { (z, x, y) -> PmTiles.tileId(z, x, y) }
        val bodies = sorted.map { (z, x, y) -> "$name $z/$x/$y".toByteArray() }
        val dir = ByteArrayOutputStream()
        fun varint(v: Long) {
            var n = v
            while (n >= 0x80) { dir.write(((n and 0x7f) or 0x80).toInt()); n = n ushr 7 }
            dir.write(n.toInt())
        }
        varint(sorted.size.toLong())
        var last = 0L
        sorted.forEach { (z, x, y) -> PmTiles.tileId(z, x, y).let { varint(it - last); last = it } }
        sorted.forEach { varint(1) }                                 // run lengths
        bodies.forEach { varint(it.size.toLong()) }                  // lengths
        var offset = 0L
        bodies.forEach { varint(offset + 1); offset += it.size }     // offsets, + 1
        val root = dir.toByteArray()
        val data = bodies.fold(ByteArray(0)) { acc, b -> acc + b }
        val header = ByteBuffer.allocate(PmTiles.HEADER_BYTES).order(ByteOrder.LITTLE_ENDIAN).apply {
            put("PMTiles".toByteArray()); put(3)
            val start = PmTiles.HEADER_BYTES.toLong()
            putLong(start); putLong(root.size.toLong())                     // root directory
            putLong(start + root.size); putLong(0)                          // metadata
            putLong(start + root.size); putLong(0)                          // leaf directories
            putLong(start + root.size); putLong(data.size.toLong())         // tile data
            repeat(3) { putLong(sorted.size.toLong()) }                     // addressed, entries, contents
            put(1); put(PmTiles.COMPRESSION_NONE.toByte()); put(PmTiles.COMPRESSION_NONE.toByte()); put(1)
            put(sorted.minOf { it.first }.toByte()); put(sorted.maxOf { it.first }.toByte())
        }
        return header.array() + root + data
    }
}
