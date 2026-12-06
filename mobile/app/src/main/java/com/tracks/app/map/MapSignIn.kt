// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.map

import com.tracks.core.api.apiOrigin
import okhttp3.Authenticator
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.Interceptor
import okhttp3.Request
import okhttp3.Response
import okhttp3.Route

/**
 * Signs MapLibre's requests to this phone's Tracks server.
 *
 * The server hands its tiles, glyphs, icon sheet and style only to a signed-in
 * account. Caddy asks the backend before every tile, because the areas a
 * server has tiles for show roughly where its people live, and a server on
 * the internet used to answer anyone who found it. MapLibre fetches all of
 * these over its own OkHttp client (TracksApplication), not TracksClient's,
 * so they are signed here. The interceptor adds the access token, and the
 * authenticator renews it once when the server refuses it.
 *
 * **Only to the server's own origin**: the same scheme, host and port as the
 * API's ([apiOrigin], the `base_url` the server builds every URL in its style
 * from). A style can name other hosts, and the token is a key to everything
 * this account holds, so it never goes to one of them.
 *
 * Installed after PackInterceptor. A tile answered from a pack on this phone
 * never reaches here, so a saved map needs no sign-in, offline or signed out.
 */
class MapSignIn(
    /** The API base the phone talks to (AppContainer's apiBase or server URL), or null with none. */
    private val apiBase: () -> String?,
    /** The access token now, or null when signed out. */
    private val token: () -> String?,
    /**
     * A token to use in place of one the server refused, or null when there
     * is none (TracksClient.renewAccessToken). Blocking: OkHttp calls this on
     * its own thread and waits for the answer.
     */
    private val renew: (refused: String) -> String?,
) : Interceptor, Authenticator {

    /** The last base parsed, so a map's hundreds of tiles do not each parse it. */
    @Volatile private var parsed: Pair<String, HttpUrl?>? = null

    override fun intercept(chain: Interceptor.Chain): Response {
        val request = chain.request()
        if (request.header(AUTHORIZATION) != null || !toServer(request.url)) return chain.proceed(request)
        // Signed out, the request still goes: the server refuses it. A server
        // still in setup answers anyone, as its API does.
        val t = token() ?: return chain.proceed(request)
        return chain.proceed(request.newBuilder().header(AUTHORIZATION, "Bearer $t").build())
    }

    override fun authenticate(route: Route?, response: Response): Request? {
        val request = response.request
        // Only once. If the renewed token is refused too, that is the real
        // answer: signed out elsewhere, or the account is gone. A map has
        // dozens of tiles in flight, and asking again for each would flood
        // the server with retries.
        if (response.priorResponse != null || !toServer(request.url)) return null
        val refused = request.header(AUTHORIZATION)?.removePrefix("Bearer ") ?: return null
        val fresh = runCatching { renew(refused) }.getOrNull()?.takeIf { it != refused } ?: return null
        return request.newBuilder().header(AUTHORIZATION, "Bearer $fresh").build()
    }

    private fun toServer(url: HttpUrl): Boolean {
        val server = server() ?: return false
        return url.scheme == server.scheme && url.host == server.host && url.port == server.port
    }

    private fun server(): HttpUrl? {
        val base = apiBase()?.takeIf { it.isNotBlank() } ?: return null
        parsed?.let { (b, url) -> if (b == base) return url }
        return apiOrigin(base).toHttpUrlOrNull().also { parsed = base to it }
    }

    private companion object {
        const val AUTHORIZATION = "Authorization"
    }
}
