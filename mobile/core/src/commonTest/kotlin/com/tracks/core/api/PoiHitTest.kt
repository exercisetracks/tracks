// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.core.api

import kotlin.test.Test
import kotlin.test.assertEquals

/** The line a search hit shows under its name. */
class PoiHitTest {

    @Test
    fun `the line under a hit does not repeat its name`() {
        assertEquals("Cafe · Fairview, ZZ", hitDetail("Hollowbrook Coffee", "Hollowbrook Coffee, Cafe · Fairview, ZZ"))
    }

    @Test
    fun `a name holding a comma loses only itself`() {
        assertEquals("Shop", hitDetail("Smith, Jones & Co", "Smith, Jones & Co, Shop"))
    }

    @Test
    fun `a place_name that is only the name is left as it is`() {
        assertEquals("Granite Peak", hitDetail("Granite Peak", "Granite Peak"))
    }
}
