// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.core.api

import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * The map's files are fetched signed in, and a refused token is renewed once
 * however many of them were refused together.
 *
 * The server hands the style, the icon sheet, glyphs and tiles only to an
 * account (backend tests/test_api/test_signed_in_maps.py). This client fetches
 * the style and the sheet itself. Unsigned, both came back 401: the map kept
 * whatever style it had cached, or showed none, and the legend lost its icons.
 * MapLibre fetches the rest over its own HTTP client, which renews a refused
 * token through [TracksClient.renewAccessToken].
 */
class MapFilesSignedInTest {

    private val json = headersOf(HttpHeaders.ContentType, "application/json")

    /** Each request's path and the Authorization it carried. */
    private val seen = mutableListOf<Pair<String, String?>>()
    private val states = mutableListOf<SessionState>()

    private fun clientWith(
        store: TokenStore,
        handler: suspend (path: String, auth: String?) -> Pair<HttpStatusCode, String>,
    ): TracksClient {
        val engine = MockEngine { request ->
            val path = request.url.encodedPath
            val auth = request.headers[HttpHeaders.Authorization]
            seen += path to auth
            val (status, body) = handler(path, auth)
            respond(body, status, json)
        }
        return TracksClient(
            baseUrl = "https://tracks.example.com",
            tokens = store,
            engine = engine,
            onSessionState = { states += it },
        )
    }

    private fun tokenBody(access: String, refresh: String) =
        """{"access_token":"$access","token_type":"bearer","refresh_token":"$refresh"}"""

    private val refused = HttpStatusCode.Unauthorized to """{"detail":"Invalid or expired token"}"""

    /** Answers only `Bearer [token]`, the way the server's sign-in check does. */
    private fun signedIn(token: String, body: String = """{"version":8}""") =
        { _: String, auth: String? -> if (auth == "Bearer $token") HttpStatusCode.OK to body else refused }

    @Test
    fun `the map style is asked for signed in`() = runTest {
        val client = clientWith(InMemoryTokenStore(StoredSession("t1", "r1")), signedIn("t1"))

        assertEquals("""{"version":8}""", client.mapStyleJson())
        assertEquals(listOf<Pair<String, String?>>("/maps/style.json" to "Bearer t1"), seen)
    }

    @Test
    fun `so are the backdrop and the icon sheet`() = runTest {
        val client = clientWith(InMemoryTokenStore(StoredSession("t1", "r1")), signedIn("t1", """{"peak":{}}"""))

        client.backdropStyleJson(dark = true)
        client.spriteManifest()
        client.spriteSheet()

        assertEquals(listOf("/maps/backdrop.json", "/sprite/usgs.json", "/sprite/usgs.png"), seen.map { it.first })
        assertTrue(seen.all { it.second == "Bearer t1" }, "every map file signed: $seen")
    }

    @Test
    fun `a stale token is renewed for the style as for any request`() = runTest {
        val store = InMemoryTokenStore(StoredSession("old", "r1"))
        val client = clientWith(store) { path, auth ->
            when {
                path == "/auth/refresh" -> HttpStatusCode.OK to tokenBody("new", "r2")
                auth == "Bearer new" -> HttpStatusCode.OK to """{"version":8}"""
                else -> refused
            }
        }

        assertEquals("""{"version":8}""", client.mapStyleJson())
        assertEquals(listOf("/maps/style.json", "/auth/refresh", "/maps/style.json"), seen.map { it.first })
        assertEquals("r2", store.load().refreshToken)
    }

    @Test
    fun `a refused icon sheet fails rather than reading as an empty one`() = runTest {
        // The refusal's JSON parsed as a manifest with no symbols in it, and
        // the legend drew its point section empty instead of leaving it out.
        val client = clientWith(InMemoryTokenStore(StoredSession("t1", refreshToken = null))) { _, _ -> refused }

        assertFailsWith<IllegalStateException> { client.spriteManifest() }
        assertFailsWith<IllegalStateException> { client.spriteSheet() }
    }

    @Test
    fun `tiles refused together renew the token once`() = runTest {
        // A map asks for dozens of tiles at once, and a stale token has them
        // all refused at once. Each refreshing would spend the one refresh
        // token again, and rotation reads that as a replay: the whole family
        // revoked, and the person signed out by their own map.
        val store = InMemoryTokenStore(StoredSession("old", "r1"))
        val client = clientWith(store) { path, _ ->
            if (path == "/auth/refresh") HttpStatusCode.OK to tokenBody("new", "r2") else refused
        }

        val tokens = List(6) { async { client.renewAccessToken("old") } }.awaitAll()

        assertEquals(List(6) { "new" }, tokens)
        assertEquals(1, seen.count { it.first == "/auth/refresh" })
        assertEquals(StoredSession("new", "r2"), store.load())
    }

    @Test
    fun `a token renewed meanwhile is taken as it is`() = runTest {
        val client = clientWith(InMemoryTokenStore(StoredSession("new", "r2"))) { _, _ -> refused }

        assertEquals("new", client.renewAccessToken("old"))
        assertTrue(seen.isEmpty(), "nothing to ask the server: $seen")
    }

    @Test
    fun `signed out, there is nothing to renew`() = runTest {
        val client = clientWith(InMemoryTokenStore()) { _, _ -> refused }

        assertNull(client.renewAccessToken("old"))
        assertTrue(seen.isEmpty())
        assertTrue(states.isEmpty(), "a signed-out phone is not signed out again: $states")
    }

    @Test
    fun `a refused refresh signs out, as it does for any request`() = runTest {
        val store = InMemoryTokenStore(StoredSession("old", "r1"))
        val client = clientWith(store) { _, _ -> refused }

        assertNull(client.renewAccessToken("old"))
        assertEquals(listOf<SessionState>(SessionState.LoggedOut), states)
        assertNull(store.load().accessToken)
    }

    @Test
    fun `the account says whether it is the admin, and settings whether maps are on`() = runTest {
        val client = clientWith(InMemoryTokenStore(StoredSession("t1", "r1"))) { path, _ ->
            when (path) {
                "/users/me" -> HttpStatusCode.OK to """{"id":2,"username":"m","is_admin":false}"""
                "/users/me/settings" -> HttpStatusCode.OK to """{"units":"metric","map_enabled":false,"maps_on":true}"""
                else -> refused
            }
        }

        assertFalse(client.currentUser().isAdmin)
        assertEquals(true, client.userSettings().mapsOn)
    }

    @Test
    fun `a server from before the rule says nothing of its maps`() = runTest {
        // Each account's own switch was the server's switch then, so the
        // phone keeps offering it (rememberServerMaps) rather than reading
        // the absence as "off".
        val client = clientWith(InMemoryTokenStore(StoredSession("t1", "r1"))) { path, _ ->
            if (path == "/users/me/settings") HttpStatusCode.OK to """{"units":"metric","map_enabled":true}"""
            else refused
        }

        assertNull(client.userSettings().mapsOn)
    }
}
