// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app

import com.tracks.core.nav.PhoneRoute
import com.tracks.core.nav.PhoneRouteStop
import kotlin.test.Test
import kotlin.test.assertEquals

class PhoneRouteNoticesTest {

    private var announced = 0L
    private val shown = mutableListOf<PhoneRoute>()
    private var cancels = 0
    private val posted = mutableListOf<String>()
    private val notices = PhoneRouteNotices(
        lastAt = { announced },
        remember = { announced = it },
        notify = { shown += it },
        cancel = { cancels++ },
        post = { posted += it },
    )

    private fun route(at: Long, vararg names: String?) = PhoneRoute(
        stops = names.mapIndexed { i, n -> PhoneRouteStop(i.toDouble(), i.toDouble(), n) },
        mode = "cycling",
        at = at,
    )

    @Test
    fun `a new route is announced in the shade and on the pill`() {
        notices.seen(route(100, null, "Hut"))
        assertEquals(1, shown.size)
        assertEquals(listOf(PhoneRouteNotices.MESSAGE), posted)
    }

    @Test
    fun `the same route is news once, however many syncs bring it`() {
        // Every replica change calls seen(); a sync of unrelated rows must not
        // ring the phone again for a route it already announced.
        val r = route(100, null, "Hut")
        notices.seen(r)
        notices.seen(r)
        notices.seen(r)
        assertEquals(1, shown.size)
    }

    @Test
    fun `sending the same stops again is a new route`() {
        notices.seen(route(100, null, "Hut"))
        notices.seen(route(200, null, "Hut"))
        assertEquals(2, shown.size)
    }

    @Test
    fun `a route taken or put away takes its notification with it`() {
        notices.seen(route(100, null, "Hut"))
        notices.seen(null)
        assertEquals(1, cancels)
    }

    @Test
    fun `the notification says how and where`() {
        assertEquals("Cycling to Hut", PhoneRouteNotices.describe(route(1, null, "Hut")))
        assertEquals("Cycling to Hut · 3 stops", PhoneRouteNotices.describe(route(1, null, "Lake", "Hut")))
        assertEquals("Cycling", PhoneRouteNotices.describe(route(1, null, " ")))
    }
}
