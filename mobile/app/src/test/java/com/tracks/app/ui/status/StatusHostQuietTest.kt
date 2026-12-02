// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.status

import androidx.compose.material3.Surface
import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithText
import com.tracks.app.ui.theme.ThemeMode
import com.tracks.app.ui.theme.TracksTheme
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/**
 * The map is for looking at: the pill popped over it, at the top, where the
 * map's own search and controls are. There its news goes to the drawer alone.
 */
@RunWith(RobolectricTestRunner::class)
@Config(application = android.app.Application::class, qualifiers = "w400dp-h800dp-xxhdpi")
class StatusHostQuietTest {

    @get:Rule val compose = createComposeRule()

    private val failure = StatusNote(1, StatusSource.Watch, "The watch couldn't finish syncing", failed = true)
    private val quiet = mutableStateOf(false)

    private fun host() {
        compose.mainClock.autoAdvance = true
        compose.setContent {
            TracksTheme(mode = ThemeMode.Light) {
                Surface {
                    StatusHost(
                        board = StatusBoard(),
                        jobs = emptyMap(),
                        notes = listOf(failure),
                        onDismiss = {}, onExpirePosted = {}, onSyncNow = {},
                        quiet = quiet.value,
                    )
                }
            }
        }
        compose.mainClock.advanceTimeBy(1_000)
    }

    @Test
    fun `news pops up on a page`() {
        host()
        compose.onNodeWithText(failure.text, substring = true).assertExists()
    }

    @Test
    fun `nothing pops up over the map`() {
        quiet.value = true
        host()
        compose.onNodeWithText(failure.text, substring = true).assertDoesNotExist()
    }

    /** Leaving the map is not news: what came while it was open is in the drawer. */
    @Test
    fun `what came in on the map does not pop up on leaving it`() {
        quiet.value = true
        host()
        quiet.value = false
        compose.mainClock.advanceTimeBy(1_000)
        compose.onNodeWithText(failure.text, substring = true).assertDoesNotExist()
    }
}
