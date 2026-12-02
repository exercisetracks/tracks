// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.status

import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Surface
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.test.swipeUp
import com.tracks.app.ui.map.mapNoticeSource
import com.tracks.app.ui.theme.ThemeMode
import com.tracks.app.ui.theme.TracksTheme
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/**
 * The map is for looking at: the pill popped over it, at the top, where the
 * map's own search and controls are. There only the map's own failures pop
 * up, since they answer what the person just did on it; the rest goes to the
 * drawer alone.
 *
 * And a pill dragged up goes to the drawer, from wherever it is.
 */
@RunWith(RobolectricTestRunner::class)
@Config(application = android.app.Application::class, qualifiers = "w400dp-h800dp-xxhdpi")
class StatusHostQuietTest {

    @get:Rule val compose = createComposeRule()

    private val watchFailure = StatusNote(1, StatusSource.Watch, "The watch couldn't finish syncing", failed = true)
    private val mapFailure = StatusNote(2, StatusSource.Maps, "Could not save: a track needs at least two points", failed = true)
    private val mapReceipt = StatusNote(3, StatusSource.Maps, "Saved “Loop”", failed = false)
    private val quiet = mutableStateOf(false)
    private val dismissed = mutableListOf<Long>()

    private fun host(note: StatusNote) {
        compose.mainClock.autoAdvance = true
        compose.setContent {
            TracksTheme(mode = ThemeMode.Light) {
                // Down the screen, so a drag up has room in the window.
                Surface(Modifier.padding(top = 200.dp)) {
                    StatusHost(
                        board = StatusBoard(),
                        jobs = emptyMap(),
                        notes = listOf(note),
                        onDismiss = { dismissed += it }, onExpirePosted = {}, onSyncNow = {},
                        quiet = quiet.value,
                    )
                }
            }
        }
        compose.mainClock.advanceTimeBy(1_000)
    }

    @Test
    fun `news pops up on a page`() {
        host(watchFailure)
        compose.onNodeWithText(watchFailure.text, substring = true).assertExists()
    }

    @Test
    fun `a watch failure does not pop up over the map`() {
        quiet.value = true
        host(watchFailure)
        compose.onNodeWithText(watchFailure.text, substring = true).assertDoesNotExist()
    }

    /** Saving a one-point track on the map said nothing there at all. */
    @Test
    fun `the map's own failure pops up over the map`() {
        quiet.value = true
        host(mapFailure)
        compose.onNodeWithText(mapFailure.text, substring = true).assertExists()
    }

    /** A receipt is not worth covering the map for; it is in the drawer. */
    @Test
    fun `the map's own receipt does not pop up over the map`() {
        quiet.value = true
        host(mapReceipt)
        compose.onNodeWithText(mapReceipt.text, substring = true).assertDoesNotExist()
    }

    /** Leaving the map is not news: what came while it was open is in the drawer. */
    @Test
    fun `what came in on the map does not pop up on leaving it`() {
        quiet.value = true
        host(watchFailure)
        quiet.value = false
        compose.mainClock.advanceTimeBy(1_000)
        compose.onNodeWithText(watchFailure.text, substring = true).assertDoesNotExist()
    }

    /**
     * Under the status bar there is little room above the pill for a finger.
     * It used to take 72 dp past the touch slop to send it up, about 80 on a
     * phone, so swiping it up hardly ever worked. These drags count the slop,
     * which is 16 dp here, twice a phone's.
     */
    @Test
    fun `a short drag up sends the pill to the drawer`() {
        host(watchFailure)
        val pill = compose.onNodeWithText(watchFailure.text, substring = true)
        pill.performTouchInput { swipeUp(startY = centerY, endY = centerY - 50f * density) }
        compose.mainClock.advanceTimeBy(1_000)
        compose.onNodeWithText(watchFailure.text, substring = true).assertDoesNotExist()
        // Gone from the screen, not from the board: the drawer still has it.
        assertTrue(dismissed.isEmpty())
    }

    @Test
    fun `a nudge up springs back`() {
        host(watchFailure)
        val pill = compose.onNodeWithText(watchFailure.text, substring = true)
        pill.performTouchInput { swipeUp(startY = centerY, endY = centerY - 36f * density) }
        compose.mainClock.advanceTimeBy(500)
        compose.onNodeWithText(watchFailure.text, substring = true).assertExists()
    }

    @Test
    fun `the map's notices about its own tracks are the map's, and the watch's stay the watch's`() {
        assertEquals(StatusSource.Maps, mapNoticeSource("Could not save: a track needs at least two points"))
        assertEquals(StatusSource.Maps, mapNoticeSource("Imported “Loop”"))
        assertEquals(StatusSource.Watch, mapNoticeSource("Could not reach the watch: timed out"))
    }
}
