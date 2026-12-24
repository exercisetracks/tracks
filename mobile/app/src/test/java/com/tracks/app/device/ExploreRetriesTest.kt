// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.device

import com.tracks.app.device.ExploreRetries.Step
import org.junit.Test
import kotlin.test.assertEquals

class ExploreRetriesTest {

    /**
     * The failure that greeted the app on every open: one failed first
     * session, cleared by the next. It is retried, and nobody is told.
     */
    @Test
    fun a_single_failure_is_retried_without_telling_anyone() {
        val r = ExploreRetries()
        assertEquals(Step.SAME_LINK, r.onFailure())
        r.onSuccess()
        assertEquals(Step.SAME_LINK, r.onFailure(), "a session that finished starts the count again")
    }

    /** A link left in a bad state is rebuilt before the person hears of it. */
    @Test
    fun a_second_failure_rebuilds_the_link_and_a_third_is_reported() {
        val r = ExploreRetries()
        assertEquals(listOf(Step.SAME_LINK, Step.FRESH_LINK, Step.TELL, Step.TELL), List(4) { r.onFailure() })
    }
}
