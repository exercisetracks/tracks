// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.core.api

import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** `/sync/wait` from the phone's side: what it asks and how it reads the answer. */
class SyncWaitTest {

    private val asked = mutableListOf<HttpRequestData>()

    private fun answering(status: HttpStatusCode, body: String = "") = TracksClient(
        baseUrl = "https://tracks.example.com",
        tokens = InMemoryTokenStore(StoredSession(accessToken = "t")),
        engine = MockEngine { req ->
            asked += req
            respond(body, status, headersOf(HttpHeaders.ContentType, "application/json"))
        },
    )

    @Test
    fun `something to pull is a yes`() = runTest {
        assertTrue(answering(HttpStatusCode.OK, """{"changed":true}""").syncWait(41, listOf("settings"), 170))
        val url = asked.single().url
        assertEquals("/sync/wait", url.encodedPath)
        assertEquals("41", url.parameters["since"])
        assertEquals(listOf("settings"), url.parameters.getAll("entity"))
        assertEquals("170", url.parameters["timeout"])
    }

    @Test
    fun `a wait that ran out is a no, not an error`() = runTest {
        // 204 is the normal end of most waits; an exception here would back
        // the listener off for nothing.
        assertFalse(answering(HttpStatusCode.NoContent).syncWait(0, null, 55))
        assertEquals(null, asked.single().url.parameters["entity"])
    }

    @Test
    fun `a server without the endpoint says so by its status`() = runTest {
        // LiveSync stops asking on a 404: an older server will not grow one.
        val e = assertFailsWith<SyncHttpException> {
            answering(HttpStatusCode.NotFound, """{"detail":"Not Found"}""").syncWait(0, null, 55)
        }
        assertEquals(404, e.status)
    }
}
