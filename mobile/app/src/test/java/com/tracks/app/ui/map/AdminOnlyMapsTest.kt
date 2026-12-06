// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.map

import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.isToggleable
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithText
import com.tracks.app.ui.profile.PrivacyForm
import com.tracks.app.ui.profile.ProfileState
import com.tracks.app.ui.profile.ServerMaps
import com.tracks.app.ui.theme.ThemeMode
import com.tracks.app.ui.theme.TracksTheme
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.maplibre.android.geometry.LatLngBounds
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/**
 * A member's phone shows what the server has, not what only its admin can do.
 *
 * The server's maps and new map areas are its admin's (backend
 * tests/test_api/test_admin_only_maps.py): turning maps on downloads about
 * 3.5 GB for every account, and a new area is gigabytes fetched and built.
 * Offered to a member anyway, the switch saved a setting the server ignores,
 * and the area buttons failed after the tap with the server's refusal.
 */
@RunWith(RobolectricTestRunner::class)
@Config(application = android.app.Application::class, qualifiers = "w400dp-h860dp-xxhdpi")
class AdminOnlyMapsTest {

    @get:Rule val compose = createComposeRule()

    private fun show(content: @Composable () -> Unit) {
        compose.setContent { TracksTheme(mode = ThemeMode.Light) { Surface { content() } } }
        compose.waitForIdle()
    }

    // ── The settings' map row ────────────────────────────────────────────────

    private val profile = ProfileState(values = mapOf("map_enabled" to false), loaded = true)

    private fun privacy(maps: ServerMaps?) =
        show { PrivacyForm(profile, { _, _ -> }, hasDevice = false, serverMaps = maps) {} }

    private fun switches() = compose.onAllNodes(isToggleable()).fetchSemanticsNodes().size

    @Test fun an_admin_has_the_map_switch() {
        privacy(null)
        // Map tiles, weather and wildfires.
        assertEquals(3, switches())
    }

    @Test fun a_member_is_shown_the_servers_maps_on() {
        privacy(ServerMaps(on = true))
        assertEquals(2, switches())
        compose.onNodeWithText("On for this server — turned on by its admin").assertExists()
    }

    @Test fun a_member_is_shown_who_turns_them_on() {
        privacy(ServerMaps(on = false))
        assertEquals(2, switches())
        compose.onNodeWithText("Off — this server's admin turns them on for every account").assertExists()
    }

    // ── Framing an area ──────────────────────────────────────────────────────

    /** Open ocean: a box with nothing of anyone's in it. */
    private val box = LatLngBounds.from(1.0, -149.0, 0.0, -150.0)

    private fun bar(state: RegionsUiState) =
        show { SelectionBar(state, box, onSave = { _, _ -> }, onServerOnly = { _, _ -> }, onDone = {}) }

    @Test fun an_admin_may_build_an_area_on_the_server_only() {
        bar(RegionsUiState(addsGround = true, serverHasIt = false))
        compose.onNodeWithText("Server only").assertIsEnabled()
        compose.onNodeWithText("Save to phone").assertIsEnabled()
    }

    @Test fun a_member_saves_ground_the_server_has() {
        bar(RegionsUiState(addsGround = false, serverHasIt = true, estimateBytes = 40_000_000))
        compose.onNodeWithText("Server only").assertDoesNotExist()
        compose.onNodeWithText("Save to phone").assertIsEnabled()
    }

    @Test fun a_member_is_told_before_the_tap_when_the_server_lacks_the_ground() {
        bar(RegionsUiState(addsGround = false, serverHasIt = false, estimateBytes = 40_000_000))
        compose.onNodeWithText("Server only").assertDoesNotExist()
        compose.onNodeWithText("Save to phone").assertIsNotEnabled()
        compose.onNodeWithText("Its admin adds new ground", substring = true).assertExists()
    }

    @Test fun until_the_server_says_who_is_asking_both_are_offered() {
        // The server's answer stands then: it refuses a member's new ground.
        bar(RegionsUiState())
        compose.onNodeWithText("Server only").assertIsEnabled()
        compose.onNodeWithText("Save to phone").assertIsEnabled()
    }
}
