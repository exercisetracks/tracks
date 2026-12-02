// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.core.local

import com.tracks.core.api.ActivityCalendarPoint
import com.tracks.core.api.DailyCoaching
import com.tracks.core.api.DailyMetricFull
import com.tracks.core.api.Injury
import com.tracks.core.api.Meal
import com.tracks.core.api.MealLog
import com.tracks.core.api.Medication
import com.tracks.core.api.MedicationLog
import com.tracks.core.api.MetricsSummary
import com.tracks.core.api.PlannedWorkout
import com.tracks.core.api.ReadinessHistoryPoint
import com.tracks.core.api.SleepNight
import com.tracks.core.api.SportBreakdown
import com.tracks.core.api.StressDay
import com.tracks.core.api.TrainingLoadPoint
import com.tracks.core.api.Vo2MaxPoint
import com.tracks.core.api.WeeklyVolumePoint
import kotlinx.serialization.ExperimentalSerializationApi
import kotlinx.serialization.KSerializer
import kotlinx.serialization.Serializable
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.descriptors.SerialDescriptor
import kotlinx.serialization.encoding.Decoder
import kotlinx.serialization.encoding.Encoder
import kotlinx.serialization.json.Json
import kotlin.io.encoding.Base64
import kotlin.io.encoding.ExperimentalEncodingApi

/**
 * What the Dashboard and Health screens last showed, so a cold start can show
 * it again on the first frame.
 *
 * Every figure on those screens is computed on the phone from the mirror, and
 * on a cold start that takes long enough to see: the charts and gauges drew
 * empty for a moment and then filled in. Showing the last computed state
 * straight away, and swapping in the fresh one when it is ready, makes opening
 * the app look like returning to it. The data is at most as old as the last
 * time those screens were looked at, and it is replaced within a second.
 *
 * Only the codec lives here (`:core` has the serialisation runtime and the
 * tests); the app seals the text before it touches the disk — see
 * `SealedSnapshots` in `:app`. These are health records, so they are held to
 * the mirror's standard, not a cache's.
 *
 * A snapshot that does not decode — an older shape after an upgrade — is null,
 * and the screen simply loads the slow way once.
 */
object ScreenSnapshots {

    private val json = Json { ignoreUnknownKeys = true; explicitNulls = false }

    /** The Dashboard: windowed slices tagged with their window, plus the all-time ones. */
    @Serializable
    data class Dashboard(
        /** The period the windowed fields were computed for (`Period.name`). */
        val period: String,
        val summary: MetricsSummary? = null,
        val extras: Extras = Extras(),
        val bySport: List<SportBreakdown> = emptyList(),
        val calendar: List<ActivityCalendarPoint> = emptyList(),
        val vo2max: List<Vo2MaxPoint> = emptyList(),
        val readiness: List<ReadinessHistoryPoint> = emptyList(),
        val weeklyVolume: List<WeeklyVolumePoint> = emptyList(),
        val trainingLoad: List<TrainingLoadPoint> = emptyList(),
        val coaching: DailyCoaching? = null,
        val upcoming: List<PlannedWorkout> = emptyList(),
    )

    /** The app's `DashboardExtras`, field for field. */
    @Serializable
    data class Extras(
        val totalAscentM: Double? = null,
        val totalCalories: Int? = null,
        val longestDistanceM: Double? = null,
        val longestDurationSec: Int? = null,
        val activeDays: Int = 0,
        val avgHeartRate: Int? = null,
        val busiestSport: String? = null,
    )

    /** The Health page, for the range it was showing (`HealthRange.name`). */
    @Serializable
    data class Health(
        val range: String,
        val days: List<DailyMetricFull> = emptyList(),
        val selectedNight: String? = null,
        val night: SleepNight? = null,
        @Serializable(with = PackedStressDays::class)
        val stress: List<StressDay> = emptyList(),
        val injuries: List<Injury> = emptyList(),
        val medications: List<Medication> = emptyList(),
        val medicationLog: List<MedicationLog> = emptyList(),
        val meals: List<Meal> = emptyList(),
        val mealLog: List<MealLog> = emptyList(),
    )

    fun encode(s: Dashboard): String = json.encodeToString(Dashboard.serializer(), s)
    fun decodeDashboard(raw: String?): Dashboard? =
        raw?.let { runCatching { json.decodeFromString(Dashboard.serializer(), it) }.getOrNull() }

    fun encode(s: Health): String = json.encodeToString(Health.serializer(), s)
    fun decodeHealth(raw: String?): Health? =
        raw?.let { runCatching { json.decodeFromString(Health.serializer(), it) }.getOrNull() }

    /**
     * A snapshot's stress days, each day's readings packed into one string:
     * every pair as two 32-bit big-endian integers, in base64.
     *
     * Written out as JSON, a month of intraday stress is tens of thousands of
     * two-number arrays, and decoding them was the largest single cost of a
     * cold start after the dashboard's own figures, for a page that is not
     * on the first screen. One string per day decodes in a fraction of that.
     *
     * A pair that is not a pair is left out, as [StressDay.samples] leaves it
     * out; nothing else reads the readings. A snapshot written before this
     * does not decode, and the page loads the slow way once.
     */
    @OptIn(ExperimentalSerializationApi::class, ExperimentalEncodingApi::class)
    internal object PackedStressDays : KSerializer<List<StressDay>> {
        @Serializable
        private class Packed(val date: String, val p: String)

        private val list = ListSerializer(Packed.serializer())
        override val descriptor: SerialDescriptor = SerialDescriptor("ScreenSnapshots.PackedStressDays", list.descriptor)

        override fun serialize(encoder: Encoder, value: List<StressDay>) =
            list.serialize(encoder, value.map { Packed(it.date, pack(it.points)) })

        override fun deserialize(decoder: Decoder): List<StressDay> =
            list.deserialize(decoder).map { StressDay(it.date, unpack(it.p)) }

        fun pack(points: List<List<Int>>): String {
            val pairs = points.filter { it.size >= 2 }
            val out = ByteArray(pairs.size * 8)
            var o = 0
            for (pair in pairs) for (k in 0..1) {
                val v = pair[k]
                out[o++] = (v ushr 24).toByte(); out[o++] = (v ushr 16).toByte()
                out[o++] = (v ushr 8).toByte(); out[o++] = v.toByte()
            }
            return Base64.encode(out)
        }

        fun unpack(text: String): List<List<Int>> {
            val b = Base64.decode(text)
            require(b.size % 8 == 0) { "not whole pairs" }
            fun at(i: Int) = (b[i].toInt() shl 24) or ((b[i + 1].toInt() and 0xff) shl 16) or
                ((b[i + 2].toInt() and 0xff) shl 8) or (b[i + 3].toInt() and 0xff)
            return List(b.size / 8) { n -> listOf(at(n * 8), at(n * 8 + 4)) }
        }
    }
}
