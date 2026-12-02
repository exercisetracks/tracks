// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.map.packs

import kotlin.test.Test
import kotlin.test.assertEquals

/**
 * A pack waits on the server's build, which can take an hour or more, with
 * the phone in a pocket. Asked every five seconds throughout, a mobile radio
 * never dropped to idle.
 */
class PackJobsPollTest {

    @Test
    fun `a build is followed closely only while the screen is on`() {
        assertEquals(5_000L, PackJobs.buildPollMs(screenOn = true))
        assertEquals(30_000L, PackJobs.buildPollMs(screenOn = false))
    }

    /** It was asked every fifteen seconds for as long as it stayed away. */
    @Test
    fun `a server out of reach is asked less and less often`() {
        assertEquals(15_000L, PackJobs.retryAfterMs(0))
        assertEquals(30_000L, PackJobs.retryAfterMs(1))
        assertEquals(120_000L, PackJobs.retryAfterMs(3))
        assertEquals(300_000L, PackJobs.retryAfterMs(5))
        assertEquals(300_000L, PackJobs.retryAfterMs(500))
    }
}
