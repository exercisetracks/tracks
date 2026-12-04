// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.map

import android.util.DisplayMetrics
import kotlin.test.Test
import kotlin.test.assertEquals
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(application = android.app.Application::class)
class TrailEmblemsTest {
    /**
     * MapLibre sizes an added image by its bitmap's density. The badge is
     * 96 px meant at three pixels a point, as the web adds it; at the default
     * density it would draw three times the size of the web's.
     */
    @Test
    fun `a badge is drawn at the web's size`() {
        val badge = TrailEmblems.shield("CT", TrailEmblems.parseColor("#7a4b1f"))
        assertEquals(96, badge.width)
        assertEquals(DisplayMetrics.DENSITY_XXHIGH, badge.density)
    }

    /** A colour the tiles got wrong draws the default green, not nothing. */
    @Test
    fun `a badge with an unreadable colour falls back to green`() {
        assertEquals(0xFF3F7A3F.toInt(), TrailEmblems.parseColor("not a colour"))
        assertEquals(0xFF3F7A3F.toInt(), TrailEmblems.parseColor(null))
    }
}
