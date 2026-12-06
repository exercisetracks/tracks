// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.map

import android.app.Application
import com.tracks.core.api.InMemoryTokenStore
import com.tracks.core.api.StoredSession
import com.tracks.core.api.TracksClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

/**
 * An area's places downloaded as the phone downloads them, from a server
 * answering from a script: the export first, then the Census Bureau's blocks
 * a page at a time.
 *
 * What this guards is the order of keeping and deleting. A rebuilt area comes
 * back with every block under a new id, so the blocks the server stopped
 * sending can only be told apart once every page has arrived; a download cut
 * short that deleted them anyway would leave the phone with the pages it had
 * so far, and the rest of the county gone until the next download.
 */
@RunWith(RobolectricTestRunner::class)
@Config(application = Application::class)
class OfflinePoiDataDownloadTest {

    private val app: Application get() = RuntimeEnvironment.getApplication()

    /** The `after` of each page of blocks asked for, in order. */
    private val asked = mutableListOf<String?>()

    private fun server(blocks: (after: String?) -> Pair<HttpStatusCode, String>) = TracksClient(
        baseUrl = "https://tracks.example.com",
        tokens = InMemoryTokenStore(StoredSession(accessToken = "t")),
        engine = MockEngine { request ->
            val (status, body) = when (request.url.encodedPath) {
                "/maps/poi/offline" -> HttpStatusCode.OK to EXPORT
                "/maps/poi/offline/ranges" -> request.url.parameters["after"].also { asked += it }.let(blocks)
                else -> NOT_FOUND
            }
            respond(body, status, headersOf(HttpHeaders.ContentType, "application/json"))
        },
    )

    private fun page(vararg blocks: String, next: Long?) =
        HttpStatusCode.OK to """{"ranges":[${blocks.joinToString(",")}],"next":${next ?: "null"}}"""

    /** 100 to 198 up its east side, northward along the line. */
    private fun juniper(id: Long) =
        """{"id":$id,"s":"Juniper Ln","l":"_lgsFnrdt[oK?","lat":40.021,"lng":-150.27,"rf":100,"rt":198,"rp":"E"}"""

    /** 200 to 298 along its north side, westward. */
    private fun alder(id: Long) =
        """{"id":$id,"s":"Alder Way","l":"ojisF~sbt[?nK","lat":40.03,"lng":-150.261,"rf":200,"rt":298,"rp":"E"}"""

    private suspend fun OfflinePoiData.fetch(client: TracksClient) = download(client, -150.3, 39.99, -150.25, 40.05)

    private suspend fun OfflinePoiData.names(query: String) = search(query, 40.0, -150.27).hits.map { it.name }

    @Test
    fun `blocks come down a page at a time and place a number nobody mapped`() = runTest {
        val data = OfflinePoiData(app)
        val client = server { after -> if (after == "0") page(juniper(1), next = 1) else page(alder(2), next = null) }

        assertTrue(data.fetch(client))

        assertEquals(listOf("0", "1"), asked)
        val hit = data.search("150 Juniper Ln", 40.0, -150.27).hits.single()
        assertEquals("≈ 150 Juniper Ln", hit.name)
        assertEquals("Address (estimated)", hit.description)
        assertEquals(40.02102, hit.lat, 1e-9)
        assertEquals(-150.27, hit.lng, 1e-9)
        assertEquals("the second page's too", listOf("≈ 250 Alder Way"), data.names("250 Alder Way"))
    }

    @Test
    fun `a server from before the blocks still finishes the download`() = runTest {
        val data = OfflinePoiData(app)

        assertTrue("its 404 is no blocks, not a failure", data.fetch(server { NOT_FOUND }))

        assertEquals(listOf("Juniper Trailhead"), data.names("juniper trailhead"))
    }

    @Test
    fun `a download cut short keeps every block, and the next whole one drops those not sent again`() = runTest {
        val data = OfflinePoiData(app)
        assertTrue(data.fetch(server { page(juniper(1), alder(2), next = null) }))

        // The area was rebuilt on the server: Juniper Ln is block 9 now,
        // Alder Way is gone, and the second page fails.
        val cut = server { after ->
            if (after == "0") page(juniper(9), next = 9)
            else HttpStatusCode.InternalServerError to """{"detail":"The server hit an error"}"""
        }
        assertFalse("asked for again on the next run", data.fetch(cut))
        assertEquals("nothing deleted before every page arrived", listOf("≈ 250 Alder Way"), data.names("250 Alder Way"))

        assertTrue(data.fetch(server { page(juniper(9), next = null) }))

        assertEquals(emptyList<String>(), data.names("250 Alder Way"))
        assertEquals(listOf("≈ 150 Juniper Ln"), data.names("150 Juniper Ln"))
    }

    private companion object {
        /** One place, so the export alone is something to keep. */
        const val EXPORT = """{"points":[{"id":1,"name":"Juniper Trailhead","kind":"trailhead","lat":40.0,"lng":-150.27}]}"""

        val NOT_FOUND = HttpStatusCode.NotFound to """{"detail":"Not Found"}"""
    }
}
