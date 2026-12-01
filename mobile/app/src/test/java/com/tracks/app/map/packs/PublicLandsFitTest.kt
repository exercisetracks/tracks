// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.map.packs

import android.app.Application
import com.tracks.app.map.packs.PackStore.Pack
import com.tracks.app.map.packs.PackStore.State
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder

/**
 * The phone's own list of public-land regions the overlay leaves to the
 * public-land packs (see [PublicLandsFit]). The rule under test: public land
 * is never missing because of that list. A region leaves the overlay only
 * where a file the phone serves can draw it.
 */
@RunWith(RobolectricTestRunner::class)
@Config(application = Application::class)
class PublicLandsFitTest {

    @get:Rule val tmp = TemporaryFolder()

    /** Regions per file path: what each file's metadata would say. */
    private val regions = mutableMapOf<String, Set<String>>()
    private val regionsOf: (Pack) -> Set<String> = { p -> p.file?.let { regions[it] }.orEmpty() }

    private fun held(key: String, vararg region: String, state: State = State.READY, version: String = "v1"): Pair<String, Pack> {
        val file = "/packs/$key.$version.pmtiles"
        regions[file] = region.toSet()
        return key to Pack(key, version, "/u", 1, state, file = file, fileVersion = version, fileBytes = 1)
    }

    private fun notYet(key: String, state: State) = key to Pack(key, "v1", "/u", 1, state, done = if (state == State.DOWNLOADING) 1 else 0)

    /**
     * The case that blanked public land offline: the area was saved before its
     * region had a pack, so the overlay is tagged and nothing else holds the
     * land. Hiding it from the overlay draws it nowhere.
     */
    @Test
    fun `a phone with tagged overlay packs and no public lands pack keeps the overlay's public lands`() {
        val packs = mapOf(held("8/1/2/overlay"), held("8/1/2/basemap"))
        assertEquals(emptyList<String>(), PublicLandsFit.overlayMayHide(listOf("us"), packs, regionsOf))
        assertEquals(listOf<String>(), overlayLists(PublicLandsFit.fit(style("us"), packs, regionsOf)).single())
    }

    /**
     * Without this the phone would draw every public land twice, from the
     * overlay and the pack, wherever it holds both.
     */
    @Test
    fun `once it holds the matching public lands packs the overlay gives those regions way`() {
        val packs = mapOf(held("8/1/2/overlay"), held("8/1/2/publiclands", "us"),
                          held("shared/overlay-low"), held("shared/publiclands-low", "us"))
        assertEquals(listOf("us"), PublicLandsFit.overlayMayHide(listOf("us"), packs, regionsOf))
    }

    /**
     * One list serves every cell and zoom, so a single cell (or the low-zoom
     * pack) without the region would be blank under it.
     */
    @Test
    fun `a region only some of the phone's public lands packs hold stays in the overlay`() {
        val oneCellShort = mapOf(held("8/1/2/overlay"), held("8/1/2/publiclands", "us"),
                                 held("8/3/4/overlay"), held("8/3/4/publiclands"))
        assertEquals(emptyList<String>(), PublicLandsFit.overlayMayHide(listOf("us"), oneCellShort, regionsOf))
        val lowShort = mapOf(held("8/1/2/overlay"), held("8/1/2/publiclands", "us"), held("shared/overlay-low"))
        assertEquals(emptyList<String>(), PublicLandsFit.overlayMayHide(listOf("us"), lowShort, regionsOf))
    }

    /**
     * With no packs every tile is the server's, which its own list already
     * fits; a rewrite here would only cost a style reload.
     */
    @Test
    fun `a phone with no offline areas follows the server's list`() {
        val style = style("us")
        assertSame(style, PublicLandsFit.fit(style, emptyMap(), regionsOf))
        val basemapOnly = mapOf(held("8/1/2/basemap"), held("shared/world"))
        assertSame(style, PublicLandsFit.fit(style, basemapOnly, regionsOf))
    }

    /**
     * A pack without a file draws nothing, whatever its manifest says, and an
     * update still downloading is not what the phone serves.
     */
    @Test
    fun `a failed or partial pack download never hides a region`() {
        for (state in listOf(State.QUEUED, State.DOWNLOADING, State.FAILED)) {
            val packs = mapOf(held("8/1/2/overlay"), notYet("8/1/2/publiclands", state))
            assertEquals("$state", emptyList<String>(), PublicLandsFit.overlayMayHide(listOf("us"), packs, regionsOf))
        }
        // An older file, still serving while its update downloads, decides.
        val updating = held("8/1/2/publiclands", version = "v1").let { (k, p) -> k to p.copy(version = "v2", state = State.DOWNLOADING) }
        val packs = mapOf(held("8/1/2/overlay"), updating)
        assertEquals(emptyList<String>(), PublicLandsFit.overlayMayHide(listOf("us"), packs, regionsOf))
    }

    /**
     * The list is only as good as this read: the region tag is the one record
     * of what a public-lands file holds, as an object or as the string
     * tippecanoe's tools leave, and a file with none holds none.
     */
    @Test
    fun `a pack's regions are read from its own metadata`() {
        val store = PackStore(androidx.test.core.app.ApplicationProvider.getApplicationContext())
        fun regionsOfFile(meta: String): Set<String> {
            val f = tmp.newFile()
            f.writeBytes(archive(meta))
            return store.publicLandRegions(Pack("8/1/2/publiclands", "v", "/u", 1, State.READY, file = f.path))
        }
        assertEquals(setOf("us"), regionsOfFile("""{"tracks_publiclands":{"schema":1,"regions":["us"]}}"""))
        assertEquals(setOf("us"), regionsOfFile("""{"tracks_publiclands":"{\"schema\":1,\"region\":\"us\"}"}"""))
        assertEquals(emptySet<String>(), regionsOfFile("""{"name":"untagged"}"""))
    }

    /**
     * A layer the phone cannot find a list in keeps the server's, which is the
     * list that blanks public land on a lagging phone.
     */
    @Test
    fun `every overlay public land layer in the built style has a list the phone can fit`() {
        var dir: File? = File("").absoluteFile
        while (dir != null && !File(dir, STYLE).exists()) dir = dir.parentFile
        val layers = JSONObject(File(dir!!, STYLE).readText()).getJSONArray("layers")
        val overlay = (0 until layers.length()).map(layers::getJSONObject)
            .filter { it.getString("id").startsWith(PublicLandsFit.OVERLAY_LAYER_PREFIX) }
        assertTrue(overlay.isNotEmpty())
        overlay.forEach { assertNotNull(it.getString("id"), PublicLandsFit.regionLiteral(it)) }
    }

    // ── helpers ──────────────────────────────────────────────────────────────

    private fun style(vararg hidden: String): String = JSONObject()
        .put("version", 8)
        .put("sources", JSONObject().put("publiclands", JSONObject()).put("overlay", JSONObject()))
        .put("layers", JSONArray().put(JSONObject().put("id", "publiclands_overlay_fill").put("filter", JSONArray(
            """["all",["==",["geometry-type"],"Polygon"],["any",["!",["has","region"]],["!",["in",["get","region"],["literal",${JSONArray(hidden.toList())}]]]]]""",
        )))).toString()

    private fun overlayLists(style: String): List<List<String>> {
        val layers = JSONObject(style).getJSONArray("layers")
        return (0 until layers.length()).mapNotNull { i ->
            PublicLandsFit.regionLiteral(layers.getJSONObject(i))?.getJSONArray(1)?.let { a -> (0 until a.length()).map(a::getString) }
        }
    }

    /** An archive with no tiles and [meta] as its metadata, uncompressed. */
    private fun archive(meta: String): ByteArray {
        val root = byteArrayOf(0)                                           // a directory of no entries
        val blob = meta.toByteArray()
        val start = PmTiles.HEADER_BYTES.toLong()
        val header = ByteBuffer.allocate(PmTiles.HEADER_BYTES).order(ByteOrder.LITTLE_ENDIAN).apply {
            put("PMTiles".toByteArray()); put(3)
            putLong(start); putLong(root.size.toLong())
            putLong(start + root.size); putLong(blob.size.toLong())
            putLong(start + root.size + blob.size); putLong(0)
            putLong(start + root.size + blob.size); putLong(0)
            repeat(3) { putLong(0) }
            put(1); put(PmTiles.COMPRESSION_NONE.toByte()); put(PmTiles.COMPRESSION_NONE.toByte()); put(1)
            put(8); put(12)
        }
        return header.array() + root + blob
    }

    private companion object {
        const val STYLE = "backend/app/static/map_style.json"
    }
}
