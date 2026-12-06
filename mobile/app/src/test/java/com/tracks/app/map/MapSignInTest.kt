// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.map

import com.sun.net.httpserver.HttpServer
import okhttp3.OkHttpClient
import okhttp3.Request
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Test
import java.net.InetSocketAddress
import java.util.Collections

/**
 * MapLibre's requests carry the sign-in to this phone's server, and to no
 * other.
 *
 * The server hands tiles, glyphs, the icon sheet and the style only to an
 * account now. Unsigned, the phone's map was blank wherever no pack on the
 * phone held the ground. Signed for every host, the token, a key to the whole
 * account, would go to any server a style named.
 *
 * Against a real HTTP server on loopback, because the renewal is OkHttp's:
 * its authenticator runs only on a response that came over the network.
 */
class MapSignInTest {

    /** Answers 200 to `Bearer [accepted]` and 401 to anything else, noting what each request carried. */
    private class Server(var accepted: String = "good") : AutoCloseable {
        val seen: MutableList<String?> = Collections.synchronizedList(mutableListOf())
        private val http = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0).apply {
            createContext("/") { exchange ->
                val auth = exchange.requestHeaders.getFirst("Authorization")
                seen += auth
                val ok = auth == "Bearer $accepted"
                val body = (if (ok) "tile" else """{"detail":"Not authenticated"}""").toByteArray()
                exchange.sendResponseHeaders(if (ok) 200 else 401, body.size.toLong())
                exchange.responseBody.use { it.write(body) }
            }
            start()
        }
        val origin: String get() = "http://127.0.0.1:${http.address.port}"
        override fun close() = http.stop(0)
    }

    private val servers = mutableListOf<Server>()
    private fun server(accepted: String = "good") = Server(accepted).also { servers += it }

    @After fun stop() = servers.forEach { it.close() }

    private fun client(signIn: MapSignIn) =
        OkHttpClient.Builder().addInterceptor(signIn).authenticator(signIn).build()

    private fun OkHttpClient.status(url: String) =
        newCall(Request.Builder().url(url).build()).execute().use { it.code }

    @Test fun a_tile_from_this_phones_server_carries_the_sign_in() {
        val s = server()
        val c = client(MapSignIn(apiBase = { "${s.origin}/api" }, token = { "good" }, renew = { null }))

        assertEquals(200, c.status("${s.origin}/api/tiles/basemap/3/1/2.mvt"))
        assertEquals(listOf("Bearer good"), s.seen)
    }

    @Test fun a_request_to_any_other_server_carries_none() {
        // The same host on another port is another server.
        val mine = server()
        val other = server()
        var renewed = false
        val c = client(MapSignIn({ "${mine.origin}/api" }, { "good" }, { renewed = true; null }))

        assertEquals(401, c.status("${other.origin}/api/tiles/basemap/3/1/2.mvt"))
        assertEquals(listOf<String?>(null), other.seen)
        assertFalse(renewed)
    }

    @Test fun a_refused_token_is_renewed_once_and_the_file_fetched_again() {
        val s = server(accepted = "fresh")
        val asked = mutableListOf<String>()
        val c = client(MapSignIn({ s.origin }, { "stale" }, { refused -> asked += refused; "fresh" }))

        assertEquals(200, c.status("${s.origin}/api/fonts/Noto%20Sans%20Regular/0-255.pbf"))
        assertEquals(listOf("stale"), asked)
        assertEquals(listOf("Bearer stale", "Bearer fresh"), s.seen)
    }

    @Test fun a_renewed_token_refused_again_is_the_answer() {
        // Not asked again: a map has dozens of tiles in flight, and each
        // asking would flood the server with retries.
        val s = server(accepted = "nobody")
        val asked = mutableListOf<String>()
        // A new token each time, so only the once-only rule ends the asking.
        val c = client(MapSignIn({ s.origin }, { "stale" }, { asked += it; "fresh${asked.size}" }))

        assertEquals(401, c.status("${s.origin}/api/sprite/usgs.json"))
        assertEquals(listOf("stale"), asked)
        assertEquals(listOf("Bearer stale", "Bearer fresh1"), s.seen)
    }

    @Test fun with_nothing_to_renew_the_refusal_stands() {
        val s = server()
        val c = client(MapSignIn({ s.origin }, { "stale" }, { null }))

        assertEquals(401, c.status("${s.origin}/api/maps/style.json"))
        assertEquals(1, s.seen.size)
    }

    @Test fun signed_out_the_request_goes_unsigned_and_nothing_is_renewed() {
        val s = server()
        var renewed = false
        val c = client(MapSignIn({ s.origin }, { null }, { renewed = true; null }))

        assertEquals(401, c.status("${s.origin}/api/tiles/basemap/0/0/0.mvt"))
        assertEquals(listOf<String?>(null), s.seen)
        assertFalse(renewed)
    }

    @Test fun with_no_server_linked_nothing_is_signed() {
        val s = server()
        val c = client(MapSignIn({ null }, { "good" }, { null }))

        assertEquals(401, c.status("${s.origin}/api/tiles/basemap/0/0/0.mvt"))
        assertEquals(listOf<String?>(null), s.seen)
    }
}
