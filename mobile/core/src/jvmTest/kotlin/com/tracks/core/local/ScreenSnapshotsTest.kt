// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.core.local

import com.tracks.core.api.StressDay
import com.tracks.core.api.TrainingLoadPoint
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class ScreenSnapshotsTest {
    @Test
    fun a_dashboard_comes_back_as_it_was_saved() {
        val s = ScreenSnapshots.Dashboard(
            period = "Monthly",
            trainingLoad = listOf(TrainingLoadPoint("2026-10-01", 40.0, 30.0, 35.0, -5.0, 1.2)),
            extras = ScreenSnapshots.Extras(activeDays = 4, busiestSport = "running"),
        )
        assertEquals(s, ScreenSnapshots.decodeDashboard(ScreenSnapshots.encode(s)))
    }

    @Test
    fun a_snapshot_from_an_older_shape_is_ignored_rather_than_crashing_startup() {
        assertNull(ScreenSnapshots.decodeDashboard("""{"trainingLoad": 3}"""))
        assertNull(ScreenSnapshots.decodeHealth("not json"))
        assertNull(ScreenSnapshots.decodeHealth(null))
    }

    /** Stress is packed in the snapshot; it must come back reading the same. */
    @Test
    fun a_health_page_comes_back_with_its_stress_readings() {
        val s = ScreenSnapshots.Health(
            range = "Month",
            stress = listOf(
                StressDay("2026-10-01", listOf(listOf(0, 25), listOf(3, -1), listOf(1439, -2), listOf(720, Int.MAX_VALUE), listOf(5, Int.MIN_VALUE))),
                StressDay("2026-10-02"),
            ),
        )
        assertEquals(s, ScreenSnapshots.decodeHealth(ScreenSnapshots.encode(s)))
    }

    @Test
    fun a_stress_reading_that_is_not_a_pair_is_left_out_as_the_chart_leaves_it_out() {
        val day = StressDay("2026-10-01", listOf(listOf(1, 20), listOf(7), listOf(2, 30, 99)))
        val back = ScreenSnapshots.decodeHealth(ScreenSnapshots.encode(ScreenSnapshots.Health("Month", stress = listOf(day))))!!
        assertEquals(day.samples, back.stress.single().samples)
    }

    /** What a snapshot held before stress was packed: read as nothing, not as a crash. */
    @Test
    fun a_health_snapshot_from_before_packing_is_ignored() {
        assertNull(ScreenSnapshots.decodeHealth("""{"range":"Month","stress":[{"date":"2026-10-01","points":[[0,25]]}]}"""))
    }
}
