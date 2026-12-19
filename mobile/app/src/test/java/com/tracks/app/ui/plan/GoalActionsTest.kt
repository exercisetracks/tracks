// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.plan

import androidx.compose.material3.Surface
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import com.tracks.app.ui.theme.ThemeMode
import com.tracks.app.ui.theme.TracksTheme
import com.tracks.core.api.TrainingGoal
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.time.LocalDate

/**
 * The goal actions the web's goal cards have, on the phone too. The phone
 * could not pause a goal, mark one done from the list, set a fitness goal's
 * days and ramp on its card, or delete a goal once it was completed (only its
 * sheet could, and a completed goal no longer opens one).
 */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(application = android.app.Application::class, qualifiers = "w400dp-h2000dp-xxhdpi")
class GoalActionsTest {

    @get:Rule val compose = createComposeRule()

    private val today = LocalDate.of(2026, 9, 24)
    private val fitness = TrainingGoal(id = 1, uid = "g1", goalType = "fitness", isActive = true,
        eventSport = "cycling", daysPerWeek = 4, ctlRampPerWeek = 2.0)
    private val waiting = TrainingGoal(id = 2, uid = "g2", goalType = "event", eventName = "Spring Race",
        eventSport = "running", eventDate = "2026-11-01")
    private val done = TrainingGoal(id = 3, uid = "g3", goalType = "event", eventName = "Summer Race",
        eventSport = "running", eventDate = "2026-08-01", completedAt = "2026-08-01")

    private val paused = mutableListOf<Int>()
    private val completed = mutableListOf<Int>()
    private val deleted = mutableListOf<Int>()

    private fun show(goals: List<TrainingGoal>, weekKm: Double? = null) {
        compose.setContent {
            TracksTheme(mode = ThemeMode.Light) {
                Surface {
                    TrainingContent(
                        PlanUiState(loading = false, goals = goals, weekKm = weekKm),
                        TrainingActions(
                            onDeactivate = { paused += it.id },
                            onComplete = { completed += it.id },
                            onDeleteGoal = { deleted += it.id },
                        ),
                        today = today,
                    )
                }
            }
        }
    }

    @Test
    fun the_active_goal_can_be_paused_and_a_fitness_goal_set_on_its_card() {
        show(listOf(fitness))
        compose.onNodeWithText("Workout days per week").assertExists()
        compose.onNodeWithText("+2 CTL / week", substring = true).assertExists()
        compose.onNodeWithText("Pause").performClick()
        assertEquals(listOf(1), paused)
    }

    @Test
    fun a_goal_in_the_list_can_be_completed_and_a_completed_one_deleted() {
        show(listOf(fitness, waiting, done))
        // The active card's Complete first, then the waiting goal's.
        compose.onAllNodesWithText("Complete")[1].performScrollTo().performClick()
        assertEquals(listOf(2), completed)
        assertEquals(2, compose.onAllNodesWithText("Complete").fetchSemanticsNodes().size)
        compose.onNodeWithText("Delete").performScrollTo().performClick()
        assertEquals(emptyList<Int>(), deleted)   // the first tap only asks
        compose.onNodeWithText("Tap again").performClick()
        assertEquals(listOf(3), deleted)
    }

    @Test
    fun a_weekly_volume_goal_shows_this_weeks_progress() {
        show(listOf(TrainingGoal(id = 4, goalType = "volume_target", isActive = true,
            targetWeeklyKm = 40.0, volumeSport = "running")), weekKm = 10.0)
        compose.onNodeWithText("25%").assertExists()
        compose.onNodeWithText("This week", substring = true).assertExists()
    }
}
