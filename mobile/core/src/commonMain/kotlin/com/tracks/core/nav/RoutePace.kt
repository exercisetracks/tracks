// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.core.nav

import com.tracks.core.parse.PyMath
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import kotlin.math.abs
import kotlin.math.atan
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.floor
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sin

/**
 * Expected travel time for the modes a person powers: the port of the
 * server's `app/services/navigation/pace.py`, held to it by
 * `spec/fixtures/navigation.json` (`pace`, `curves`).
 *
 *     time of a stretch = length × generic pace(grade) × your ratio(grade)
 *                         ÷ terrain factor(way tags)
 *
 * The generic curves are Tobler's for hiking and a 150 W power balance for
 * cycling and MTB. The person's ratios ([PaceModel]) are built on the server
 * from their activities and fetched with `GET /maps/route/pace`, so an
 * offline route is priced as an online one is. Car and overland keep
 * BRouter's own times.
 */
object RoutePace {

    const val GRADE_BIN = 0.02

    /** Half the window a grade is measured over, on the route and in the data alike. */
    const val GRADE_HALF_WINDOW_M = 50.0

    val PERSONAL_MODES = listOf("hiking", "cycling", "mtb")

    private val MAX_GRADE = mapOf("hiking" to 0.6, "cycling" to 0.3, "mtb" to 0.4)

    private const val G = 9.81
    private const val RHO = 1.2

    /** watts, kg with bike, rolling resistance, CdA m², top m/s, bottom m/s */
    private class Rider(val watts: Double, val mass: Double, val crr: Double, val cda: Double, val top: Double, val bottom: Double)

    private val RIDER = mapOf(
        "cycling" to Rider(150.0, 90.0, 0.006, 0.45, 13.9, 0.8),
        "mtb" to Rider(150.0, 95.0, 0.02, 0.55, 10.0, 0.8),
    )

    /** The slowest a bike is priced at, after every factor: walking it. */
    const val PUSHING_MPS = 0.7

    /** Seconds per metre on even ground of this grade. */
    fun genericPace(mode: String, grade: Double): Double {
        val m = MAX_GRADE.getValue(mode)
        val g = max(-m, min(m, grade))
        if (mode == "hiking") {
            // Tobler (1993): 6 e^(-3.5 |g + 0.05|) km/h, fastest a little downhill.
            return 3.6 / (6.0 * exp(-3.5 * abs(g + 0.05)))
        }
        val r = RIDER.getValue(mode)
        val theta = atan(g)
        val resist = r.mass * G * (r.crr * cos(theta) + sin(theta))
        // Bisection with a fixed count, as the server's, so the answer agrees to the bit.
        var lo = 0.0
        var hi = 40.0
        repeat(60) {
            val v = (lo + hi) / 2
            if (v * resist + 0.5 * RHO * r.cda * (v * v * v) > r.watts) hi = v else lo = v
        }
        return 1.0 / max(r.bottom, min(r.top, (lo + hi) / 2))
    }

    fun gradeBin(mode: String, grade: Double): Int {
        val m = MAX_GRADE.getValue(mode)
        val g = max(-m, min(m, grade))
        return floor(g / GRADE_BIN + 0.5).toInt()
    }

    private val SAC = mapOf(
        "hiking" to 1.0, "mountain_hiking" to 0.9, "demanding_mountain_hiking" to 0.75,
        "alpine_hiking" to 0.6, "demanding_alpine_hiking" to 0.45, "difficult_alpine_hiking" to 0.35,
    )
    private val PAVED = setOf("asphalt", "paved", "concrete", "concrete:plates", "concrete:lanes", "chipseal")
    private val SETT = setOf("paving_stones", "sett", "cobblestone", "unhewn_cobblestone", "metal", "wood")
    private val FIRM = setOf("compacted", "fine_gravel")
    private val LOOSE = setOf("gravel", "unpaved", "pebblestone")
    private val SOFT = setOf("dirt", "ground", "earth", "grass", "sand", "mud", "rock", "roots", "grass_paver")
    private val TRACKTYPE = mapOf("grade1" to 1.0, "grade2" to 0.9, "grade3" to 0.8, "grade4" to 0.7, "grade5" to 0.6)

    /**
     * Speed on this way relative to the mode's usual ground. Mild on purpose:
     * the person's ratio already holds part of the cost of the ground they
     * usually ride, which the server cannot see.
     */
    fun terrainFactor(mode: String, tags: Map<String, String>?): Double {
        if (tags.isNullOrEmpty()) return 1.0
        val highway = tags["highway"]
        if (mode == "hiking") return SAC[tags["sac_scale"]] ?: 1.0
        val surface = tags["surface"]
        if (mode == "cycling") {
            return when {
                highway == "steps" -> 0.15
                surface in PAVED -> 1.0
                surface in SETT || surface in FIRM -> 0.9
                surface in LOOSE -> 0.8
                surface in SOFT -> 0.7
                tags["tracktype"] in TRACKTYPE -> TRACKTYPE.getValue(tags["tracktype"]!!)
                highway == "track" -> 0.8
                highway == "path" || highway == "footway" || highway == "bridleway" -> 0.7
                else -> 1.0
            }
        }
        // MTB: relative to dirt trail, where most of its activities are.
        if (highway == "steps") return 0.2
        val base = when {
            surface in PAVED -> 1.3
            surface in SETT || surface in FIRM -> 1.15
            surface in LOOSE -> 1.05
            surface == "rock" || surface == "roots" || surface == "mud" || surface == "sand" -> 0.8
            else -> 1.0
        }
        val scale = (tags["mtb:scale"] ?: "").take(1)
        val factor = when (scale) {
            "0" -> 1.0
            "1" -> 0.9
            "2" -> 0.75
            "3" -> 0.55
            else -> if (scale.isNotEmpty() && scale[0].isDigit()) 0.4 else 1.0
        }
        return base * factor
    }

    /** The grade of each segment, over [GRADE_HALF_WINDOW_M] either side of its middle. */
    fun routeGrades(coords: List<List<Double>>, along: DoubleArray): DoubleArray {
        val n = coords.size
        if (n < 2 || coords.any { it.size < 3 }) return DoubleArray(max(0, n - 1))
        val total = along[n - 1]

        fun eleAt(s: Double, hint: Int): Pair<Double, Int> {
            var j = hint
            while (j + 1 < n - 1 && along[j + 1] < s) j++
            val span = along[j + 1] - along[j]
            val t = if (span <= 0) 0.0 else min(1.0, max(0.0, (s - along[j]) / span))
            return coords[j][2] + (coords[j + 1][2] - coords[j][2]) * t to j
        }

        val out = DoubleArray(n - 1)
        var jl = 0
        var jh = 0
        for (i in 0 until n - 1) {
            val mid = (along[i] + along[i + 1]) / 2
            val lo = max(0.0, mid - GRADE_HALF_WINDOW_M)
            val hi = min(total, mid + GRADE_HALF_WINDOW_M)
            if (hi - lo <= 0) continue
            val (eLo, l) = eleAt(lo, jl)
            val (eHi, h) = eleAt(hi, jh)
            jl = l
            jh = h
            out[i] = (eHi - eLo) / (hi - lo)
        }
        return out
    }

    /**
     * [doc] with its times priced from [model]; null, or a mode the model does
     * not price, keeps BRouter's. [brouter] is the answer the doc was built
     * from, for its way tags.
     */
    fun apply(doc: DirectionsDoc, brouter: JsonObject, model: PaceModel?): DirectionsDoc {
        val feature = brouter["features"]!!.let { (it as kotlinx.serialization.json.JsonArray)[0] as JsonObject }
        val props = feature["properties"] as? JsonObject ?: JsonObject(emptyMap())
        return apply(doc, DirectionSteps.tagsPerPoint(DirectionSteps.messages(props), doc.geometry.coordinates), model)
    }

    /** As above, with the way tags of the stretch leaving each point already read. */
    fun apply(doc: DirectionsDoc, tags: List<Map<String, String>?>, model: PaceModel?): DirectionsDoc {
        val mode = doc.mode
        if (model == null || mode !in PERSONAL_MODES) return doc
        val coords = doc.geometry.coordinates
        val n = coords.size
        if (n < 2) return doc
        val along = Geo.along(coords)
        val times = times(mode, along, routeGrades(coords, along), tags, model)

        val steps = doc.steps.mapIndexed { k, step ->
            val end = if (k + 1 < doc.steps.size) doc.steps[k + 1].at else step.at
            step.copy(durationS = PyMath.round(times[end] - times[step.at], 1))
        }
        return doc.copy(
            steps = steps,
            summary = doc.summary.copy(durationS = PyMath.round(times[n - 1], 1), durationSource = model.source),
        )
    }

    /** Seconds to reach each point, segment by segment. */
    private fun times(
        mode: String,
        along: DoubleArray,
        grades: DoubleArray,
        tags: List<Map<String, String>?>,
        model: PaceModel,
    ): DoubleArray {
        val ratios = model.bins.associate { it[0].toInt() to it[1] }
        val overall = model.ratio.takeIf { it != 0.0 } ?: 1.0
        val times = DoubleArray(along.size)
        for (i in 0 until along.size - 1) {
            val g = grades[i]
            var speed = terrainFactor(mode, tags.getOrNull(i)) /
                (genericPace(mode, g) * (ratios[gradeBin(mode, g)] ?: overall))
            if (mode != "hiking") speed = max(PUSHING_MPS, speed)
            times[i + 1] = times[i] + (along[i + 1] - along[i]) / speed
        }
        return times
    }

    /** Tobler with terrain: the hiking fallback, needing no activities. */
    val TOBLER = PaceModel(source = "tobler", ratio = 1.0, bins = emptyList())

    /** The bikes' fallback for a saved track, which has no BRouter time to keep. */
    val TYPICAL = PaceModel(source = "typical", ratio = 1.0, bins = emptyList())

    /** A saved track's sport as the pace modes know it (pace.SPORT_MODES). */
    val SPORT_MODES: Map<String, String> = mapOf(
        "hiking" to "hiking", "walking" to "hiking", "mountaineering" to "hiking",
        "cycling" to "cycling", "road_cycling" to "cycling", "gravel_cycling" to "cycling", "e_biking" to "cycling",
        "mountain_biking" to "mtb", "mtb" to "mtb",
    )

    /** A saved track's expected time: what it was priced for, how long, and from what. */
    data class TrackTime(val mode: String, val durationS: Double, val source: String)

    /**
     * A saved track's expected time from its height profile (`[metres,
     * elevation]`, the elevation null off the DEM), as the server's
     * pace.profile_seconds prices it: even ground of each grade, the
     * person's ratio carrying their usual surfaces.
     */
    fun profileSeconds(points: List<Pair<Double, Double?>>, mode: String, model: PaceModel?): Double? {
        if (mode !in PERSONAL_MODES || points.size < 2) return null
        val m = model ?: if (mode == "hiking") TOBLER else TYPICAL
        val along = DoubleArray(points.size) { points[it].first }
        val first = points.firstNotNullOfOrNull { it.second }
        val grades = if (first != null) {
            var last: Double = first
            val filled = points.map { (_, e) -> last = e ?: last; listOf(0.0, 0.0, last) }
            routeGrades(filled, along)
        } else {
            DoubleArray(points.size - 1)
        }
        return PyMath.round(times(mode, along, grades, List(points.size) { null }, m).last(), 1)
    }

    /** [profileSeconds] for a track of [sport], with the model [modelFor] gives its mode. */
    fun trackTime(sport: String?, points: List<Pair<Double, Double?>>, modelFor: (String) -> PaceModel?): TrackTime? {
        val mode = SPORT_MODES[sport.orEmpty()] ?: return null
        val model = modelFor(mode)
        val seconds = profileSeconds(points, mode, model) ?: return null
        return TrackTime(mode, seconds, (model ?: if (mode == "hiking") TOBLER else TYPICAL).source)
    }
}

/**
 * A person's pace for one mode, as `GET /maps/route/pace` sends it: their
 * moving pace over the generic curve, overall and per 2 % grade bin.
 */
@Serializable
data class PaceModel(
    /** `your_pace` or `tobler`. */
    val source: String,
    val ratio: Double,
    /** `[bin, ratio]` pairs; a bin is `floor(grade / 0.02 + 0.5)`. */
    val bins: List<List<Double>>,
)
