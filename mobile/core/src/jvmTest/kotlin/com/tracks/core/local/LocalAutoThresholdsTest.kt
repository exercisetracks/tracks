// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.core.local

import app.cash.sqldelight.driver.jdbc.sqlite.JdbcSqliteDriver
import com.tracks.core.replica.ReplicaStore
import com.tracks.core.replica.TracksSchema
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.add
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.put
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/**
 * Auto thresholds on the phone: manual, else the latest field test, else the
 * whole history — the same rule and the same numbers as the server's
 * backend/tests/test_services/test_field_test_precedence.py, which builds the
 * same rides.
 */
class LocalAutoThresholdsTest {

    private class World(val sources: LocalSources, val library: LocalLibrary)

    private fun world(): World = runBlocking {
        val driver = JdbcSqliteDriver(JdbcSqliteDriver.IN_MEMORY)
        TracksSchema.create(driver)
        val library = LocalLibrary(driver)
        val sources = LocalSources(ReplicaStore(driver, { 1_790_000_000_000L }), library)
        sources.writeSetting("ftp_mode", "auto")
        sources.writeSetting("threshold_hr_mode", "auto")
        sources.writeSetting("max_hr_mode", "auto")
        World(sources, library)
    }

    /** A ride whose best 20 minutes average [watts]: 41 points a minute apart. */
    private fun World.ride(uid: String, watts: Int, sport: String = "cycling", maxHr: Long = 170,
                           startEpoch: Long = 1_790_000_000L, durationSeconds: Long = 2400,
                           best20: Double? = null) {
        val start = isoAt(startEpoch)
        val detail = buildJsonObject {
            put("data_points", buildJsonArray {
                for (i in 0..40) add(buildJsonObject {
                    put("recorded_at", isoAt(startEpoch + 60L * i)); put("power", watts); put("heart_rate", JsonNull)
                })
            })
            best20?.let { put("power_curve", buildJsonObject { put("1200", it) }) }
        }
        val summary = buildJsonObject {
            put("started_at", start); put("sport", sport); put("duration_seconds", durationSeconds)
            put("max_heart_rate", maxHr)
        }
        library.q.upsertActivity(uid, "sha-$uid", "serial", start, sport, null, null, durationSeconds, 20000.0,
            null, maxHr, null, null, null, null, null, null, watts.toLong(), null, summary.toString(), detail.toString())
        library.q.insertAlias(uid)
    }

    private suspend fun World.completedFtpTest(activityUid: String, date: String) {
        sources.replica.create("planned_workout", mapOf(
            "scheduled_date" to JsonPrimitive(date), "sport" to JsonPrimitive("cycling"),
            "workout_type" to JsonPrimitive("field_test:ftp20"), "is_complete" to JsonPrimitive(true),
            "completed_activity_uid" to JsonPrimitive(activityUid), "completion_pct" to JsonPrimitive(1.0),
        ))
    }

    @Test
    fun history_fills_what_no_field_test_set() = runBlocking {
        val w = world()
        w.ride("r1", 300)
        val t = w.sources.importThresholds()
        assertEquals(285.0, t.ftp)      // round(300 * 0.95), as on the server
        assertEquals(170.0, t.maxHr)
    }

    /**
     * Each ride's best 20 minutes is kept between calls (LocalLibrary.perActivity),
     * so a ride's file imported again, with other numbers, must be measured
     * again rather than answered from what the old row gave.
     */
    @Test
    fun a_ride_imported_again_is_measured_again() = runBlocking {
        val w = world()
        w.ride("r1", 300)
        assertEquals(285.0, w.sources.importThresholds().ftp)
        w.ride("r1", 200)
        assertEquals(190.0, w.sources.importThresholds().ftp)
    }

    @Test
    fun a_field_test_beats_the_history_estimate() = runBlocking {
        val w = world()
        w.ride("r1", 300)
        w.ride("t1", 250, startEpoch = 1_790_100_000L, durationSeconds = 1500, maxHr = 180, best20 = 250.0)
        w.completedFtpTest("t1", "2026-09-26")
        val t = w.sources.importThresholds()
        assertEquals(238.0, t.ftp)          // round(250 * 0.95), not history's 285
        assertEquals(167.0, t.thresholdHr)  // round(180 * 0.93)
    }

    @Test
    fun a_deleted_activity_is_not_history() = runBlocking {
        // The server hard-deletes it; the phone keeps the parsed row, so the
        // search must skip it or the two sides disagree about one account.
        val w = world()
        w.ride("r1", 300)
        w.ride("gone", 400, startEpoch = 1_790_100_000L)
        w.sources.deleteUid("activity", "gone")
        assertEquals(285.0, w.sources.importThresholds().ftp)
    }

    @Test
    fun a_sport_correction_changes_what_qualifies() = runBlocking {
        // Recorded as a run, corrected to a ride: the server queries the
        // corrected sport, so FTP comes from it.
        val w = world()
        w.ride("r1", 300, sport = "running")
        assertNull(w.sources.importThresholds().ftp)
        w.sources.replica.edit("activity", "r1", mapOf("sport" to JsonPrimitive("cycling")))
        assertEquals(285.0, w.sources.importThresholds().ftp)
    }

    /**
     * The series is read by SQLite now, not from the parsed detail. It must
     * be the same points: numbers only, each with its time, in time order.
     */
    @Test
    fun a_series_is_read_as_the_parsed_detail_holds_it() {
        val w = world()
        val t0 = 1_790_000_000L
        val points = buildJsonArray {
            add(buildJsonObject { put("recorded_at", isoAt(t0 + 120)); put("power", 251.5) })
            add(buildJsonObject { put("recorded_at", isoAt(t0)); put("power", 240) })
            add(buildJsonObject { put("recorded_at", isoAt(t0 + 60)); put("power", JsonNull) })
            add(buildJsonObject { put("recorded_at", isoAt(t0 + 180)) })
            add(buildJsonObject { put("power", 300) })
            add(buildJsonObject { put("recorded_at", isoAt(t0 + 240)); put("power", "high") })
            add(buildJsonObject { put("recorded_at", isoAt(t0 + 300)); put("power", true) })
            add(buildJsonObject { put("recorded_at", "2026-09-25 07:00:00+02:00"); put("power", 260) })
            add(buildJsonObject { put("recorded_at", isoAt(t0 + 360)); put("power", 0) })
            add(JsonPrimitive(5))
        }
        val detail = buildJsonObject { put("data_points", points) }
        w.library.q.upsertActivity("s1", "sha", null, isoAt(t0), "cycling", null, null, 600, null,
            null, null, null, null, null, null, null, null, null, null, "{}", detail.toString())

        // What series() was before: every point of the parsed detail.
        val parsed = w.library.detailJson("s1")!!["data_points"] as kotlinx.serialization.json.JsonArray
        val before = parsed.mapNotNull { p ->
            val o = p as? kotlinx.serialization.json.JsonObject ?: return@mapNotNull null
            val v = (o["power"] as? JsonPrimitive)?.takeIf { it !is JsonNull }?.doubleOrNull ?: return@mapNotNull null
            val t = (o["recorded_at"] as? JsonPrimitive)?.takeIf { it !is JsonNull }?.content
                ?.let(LocalAutoThresholds::epochSeconds) ?: return@mapNotNull null
            t to v
        }.sortedBy { it.first }
        val now = w.library.series("s1", "power")
            .mapNotNull { (at, v) -> LocalAutoThresholds.epochSeconds(at)?.let { it to v } }.sortedBy { it.first }

        assertEquals(listOf(t0 + 0.0 to 240.0, t0 + 120.0 to 251.5, t0 + 360.0 to 0.0), now)
        assertEquals(before, now)
    }

    @Test
    fun timestamps_convert_exactly_as_python_does() {
        // datetime.fromisoformat(s).timestamp(), recorded from Python.
        mapOf(
            "2026-09-25T07:00:00+00:00" to 1790319600.0,
            "2026-09-25T07:00:00.123456+00:00" to 1790319600.123456,
            "1999-12-31T23:59:59.000001+00:00" to 946684799.000001,
            "2024-02-29T12:30:45.5+00:00" to 1709209845.5,
        ).forEach { (iso, expected) -> assertEquals(expected, LocalAutoThresholds.epochSeconds(iso), iso) }
        assertNull(LocalAutoThresholds.epochSeconds("2026-09-25 07:00:00+02:00"))
    }

    private fun isoAt(epoch: Long): String {
        val day = Math.floorDiv(epoch, 86_400L)
        val secs = Math.floorMod(epoch, 86_400L)
        val date = java.time.LocalDate.ofEpochDay(day)
        return "%sT%02d:%02d:%02d+00:00".format(date, secs / 3600, (secs % 3600) / 60, secs % 60)
    }
}
