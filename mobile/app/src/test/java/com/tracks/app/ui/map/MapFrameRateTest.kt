// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.map

import android.content.Intent
import android.os.BatteryManager
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/**
 * The phone map's frame rate by power: held to 60 on battery, and left to
 * the screen when plugged in. Read wrong, a phone on a charger would stutter
 * at 60, or one in a pocket would draw at 120.
 */
@RunWith(RobolectricTestRunner::class)
@Config(application = android.app.Application::class)
class MapFrameRateTest {

    private fun battery(plugged: Int) = Intent(Intent.ACTION_BATTERY_CHANGED).putExtra(BatteryManager.EXTRA_PLUGGED, plugged)

    @Test
    fun on_battery_the_map_is_held_to_sixty_frames_a_second() {
        assertEquals(60, MapFrameRate.forPower(pluggedIn = false))
    }

    @Test
    fun plugged_in_the_cap_is_above_any_screens_refresh_rate() {
        assertTrue(MapFrameRate.forPower(pluggedIn = true) >= 240)
    }

    @Test
    fun any_kind_of_power_counts_as_plugged_in() {
        assertTrue(MapFrameRate.pluggedIn(battery(BatteryManager.BATTERY_PLUGGED_AC)))
        assertTrue(MapFrameRate.pluggedIn(battery(BatteryManager.BATTERY_PLUGGED_USB)))
        assertTrue(MapFrameRate.pluggedIn(battery(BatteryManager.BATTERY_PLUGGED_WIRELESS)))
    }

    @Test
    fun unplugged_or_unknown_counts_as_battery() {
        assertFalse(MapFrameRate.pluggedIn(battery(0)))
        assertFalse(MapFrameRate.pluggedIn(null))
    }
}
