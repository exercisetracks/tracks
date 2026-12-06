// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.map

import android.app.Application
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import java.io.File

/**
 * The tile folder earlier versions kept beside the DEM packs. It grew with
 * every point anyone looked at, was counted in no storage total, and named
 * each tile by where it was, so a phone updated past it must lose it, and
 * lose nothing else.
 */
@RunWith(RobolectricTestRunner::class)
@Config(application = Application::class)
class OfflineDemTest {

    @Test
    fun `forgetting the old tile cache deletes it and nothing else`() {
        val app = RuntimeEnvironment.getApplication()
        val tile = File(app.filesDir, "dem/12/1/2.webp").apply { parentFile!!.mkdirs(); writeText("x") }
        val kept = File(app.filesDir, "map-packs.json").apply { writeText("{}") }

        OfflineDem.forgetOldCache(app)

        assertFalse(tile.exists())
        assertFalse(File(app.filesDir, "dem").exists())
        assertTrue(kept.exists())
    }
}
