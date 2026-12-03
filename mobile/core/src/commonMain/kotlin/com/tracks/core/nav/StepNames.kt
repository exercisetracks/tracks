// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.core.nav

import com.tracks.core.parse.PyMath
import kotlin.math.abs
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min

/**
 * Street names for a route's steps, from the road lines the map draws: the
 * port of the matching half of the server's `app/services/navigation/names.py`,
 * held to it by `spec/fixtures/navigation.json` (`names`, `continuations`).
 *
 * BRouter's data has no names, so a step is named afterwards from the lines
 * near it: the basemap's `roads` (name and ref) and the overlay's `trails`.
 * Reading those from the phone's packs is the caller's ([lines] is handed
 * in); this is the arithmetic both producers share.
 *
 * - **Samples** are taken along the step's first stretch, from 8 m past the
 *   junction, 12 m apart. At the junction itself the crossing street is as
 *   near as the one turned onto.
 * - **Each sample** takes the nearest line within 20 m whose bearing agrees
 *   with the route's to within 35°, undirected. Unnamed lines take part, so a
 *   service road beside a named street is not given the street's name.
 * - **The step** takes the result most samples agree on.
 */
object StepNames {

    const val SAMPLE_FIRST_M = 8.0
    const val SAMPLE_EVERY_M = 12.0
    const val SAMPLE_COUNT = 4
    const val MATCH_M = 20.0
    const val BEARING_DEG = 35.0

    /** z14: the deepest zoom the overlay and basemap both keep whole. */
    const val NAME_ZOOM = 14

    private const val M_PER_DEG = Geo.EARTH_M * kotlin.math.PI / 180

    /** A road or trail line near the route, `[lng, lat]` points. */
    data class Line(val name: String?, val ref: String?, val coords: List<List<Double>>)

    /** One sample: the step it names, where it is, and the route's bearing there. */
    data class Sample(val step: Int, val lng: Double, val lat: Double, val bearing: Double)

    fun samples(doc: DirectionsDoc): List<Sample> {
        val coords = doc.geometry.coordinates
        val n = coords.size
        val along = Geo.along(coords)
        val steps = doc.steps
        val out = mutableListOf<Sample>()
        for ((k, step) in steps.withIndex()) {
            if (step.maneuver.type == "arrive" || k + 1 >= steps.size) continue
            val start = along[step.at]
            val end = along[steps[k + 1].at]
            val length = end - start
            if (length <= 0) continue
            val offsets = (0 until SAMPLE_COUNT).map { SAMPLE_FIRST_M + SAMPLE_EVERY_M * it }
                .filter { it < length - 2.0 }.ifEmpty { listOf(length / 2) }
            var i = step.at
            for (o in offsets) {
                val s = start + o
                while (i + 1 < n - 1 && along[i + 1] <= s) i++
                // The segment the sample is on, or the next one with a length:
                // a bearing needs two distinct points.
                var j = i
                while (j + 1 < n && along[j + 1] - along[j] <= 0) j++
                if (j + 1 >= n) continue
                val a = coords[j]
                val b = coords[j + 1]
                val t = (if (j != i) 0.0 else (s - along[j]) / (along[j + 1] - along[j])).coerceIn(0.0, 1.0)
                val lng = a[0] + (b[0] - a[0]) * t
                val lat = a[1] + (b[1] - a[1]) * t
                out += Sample(k, lng, lat, bearing(a, b, lat))
            }
        }
        return out
    }

    /**
     * The doc with each step's road named from [picks]. [lines] returns the
     * candidate lines near a sample and must hold every line within [MATCH_M].
     */
    fun assign(doc: DirectionsDoc, picks: List<Sample>, lines: (lng: Double, lat: Double) -> List<Line>): DirectionsDoc {
        // step → name → (count, total distance, ref)
        val votes = LinkedHashMap<Int, LinkedHashMap<String?, Triple<Int, Double, String?>>>()
        for (p in picks) {
            var best: Best? = null
            val cosLat = cos(Geo.radians(p.lat))
            for (line in lines(p.lng, p.lat)) {
                val pts = line.coords.map { c -> ((c[0] - p.lng) * cosLat * M_PER_DEG) to ((c[1] - p.lat) * M_PER_DEG) }
                for (q in 0 until pts.size - 1) {
                    val (ax, ay) = pts[q]
                    val (bx, by) = pts[q + 1]
                    val dx = bx - ax
                    val dy = by - ay
                    val seg2 = dx * dx + dy * dy
                    if (seg2 < 0.25) continue
                    val diff = pyMod(abs(p.bearing - Geo.degrees(atan2(dx, dy))), 180.0)
                    if (min(diff, 180.0 - diff) > BEARING_DEG) continue
                    val t = max(0.0, min(1.0, -(ax * dx + ay * dy) / seg2))
                    val d = hypot(ax + dx * t, ay + dy * t)
                    if (d > MATCH_M) continue
                    val name = line.name?.ifEmpty { null }
                    val cand = Best(d, name == null, name ?: "", line.ref?.ifEmpty { null })
                    if (best == null || cand < best) best = cand
                }
            }
            val b = best ?: continue
            val tally = votes.getOrPut(p.step) { LinkedHashMap() }
            val name = b.name.ifEmpty { null }
            val (count, total, ref) = tally[name] ?: Triple(0, 0.0, null)
            tally[name] = Triple(count + 1, total + b.d, ref ?: b.ref)
        }

        val steps = doc.steps.toMutableList()
        for ((k, tally) in votes) {
            val road = steps[k].road ?: continue
            // Most votes; then the nearer on average; then named before unnamed.
            val (name, v) = tally.entries.minWith(
                compareBy<Map.Entry<String?, Triple<Int, Double, String?>>>(
                    { -it.value.first },
                    { it.value.second / it.value.first },
                    { it.key == null },
                    { it.key ?: "" },
                ),
            )
            // A motorway is often unnamed with a ref ("I 90"), which is what a
            // driver reads off the signs.
            steps[k] = steps[k].copy(road = road.copy(name = name, ref = v.third))
        }
        return doc.copy(steps = steps)
    }

    /**
     * Fold each step that only says to go straight on along the road it is
     * already on into the step before it. BRouter hints "straight" wherever a
     * junction offers other ways, before any names are known; "Turn right onto
     * Main Street" then "Continue straight onto Main Street" 230 m later is a
     * second instruction that changes nothing. Only a named or numbered road
     * folds: two unnamed tracks in a row may be two tracks.
     */
    fun dropContinuations(doc: DirectionsDoc): DirectionsDoc {
        val out = doc.steps.take(1).toMutableList()
        for (step in doc.steps.drop(1)) {
            val prev = out.last()
            val road = step.road
            val before = prev.road
            if (step.maneuver.type == "straight" && road != null && before != null &&
                (!road.name.isNullOrEmpty() || !road.ref.isNullOrEmpty()) &&
                road.name == before.name && road.ref == before.ref
            ) {
                val dur = if (prev.durationS != null && step.durationS != null) {
                    PyMath.round(prev.durationS + step.durationS, 1)
                } else {
                    prev.durationS
                }
                out[out.lastIndex] = prev.copy(distanceM = PyMath.round(prev.distanceM + step.distanceM, 1), durationS = dur)
                continue
            }
            out += step
        }
        return doc.copy(steps = out)
    }

    /** Samples, matching and the fold together: what the server's name_steps does once tiles are read. */
    fun name(doc: DirectionsDoc, lines: (lng: Double, lat: Double) -> List<Line>): DirectionsDoc {
        val picks = samples(doc)
        if (picks.isEmpty()) return doc
        return dropContinuations(assign(doc, picks, lines))
    }

    private data class Best(val d: Double, val unnamed: Boolean, val name: String, val ref: String?) : Comparable<Best> {
        // Python compares the tuple's first three: distance, unnamed, name.
        override fun compareTo(other: Best): Int =
            compareValuesBy(this, other, { it.d }, { it.unnamed }, { it.name })
    }

    private fun bearing(a: List<Double>, b: List<Double>, lat: Double): Double {
        val c = cos(Geo.radians(lat))
        return Geo.degrees(atan2((b[0] - a[0]) * c, b[1] - a[1]))
    }

    /** Python's float `%`: the result takes the divisor's sign. */
    private fun pyMod(x: Double, y: Double): Double {
        val r = x % y
        return if (r != 0.0 && (r < 0) != (y < 0)) r + y else r
    }

    /** The z/x/y tile holding a point, for reading the lines near a sample. */
    fun tileOf(lng: Double, lat: Double, z: Int): Pair<Int, Int> {
        val scale = 1 shl z
        val x = ((lng + 180.0) / 360.0 * scale).toInt()
        val s = kotlin.math.sin(Geo.radians(lat))
        val y = ((0.5 - kotlin.math.ln((1 + s) / (1 - s)) / (4 * kotlin.math.PI)) * scale).toInt()
        return x.coerceIn(0, scale - 1) to y.coerceIn(0, scale - 1)
    }

    /** Whether a sample is within reach of a line's box: a cheap cut before [assign] measures. */
    fun near(box: DoubleArray, lng: Double, lat: Double): Boolean {
        val dlat = MATCH_M / M_PER_DEG
        val dlng = dlat / max(0.01, cos(Geo.radians(lat)))
        return box[0] - dlng <= lng && lng <= box[2] + dlng && box[1] - dlat <= lat && lat <= box[3] + dlat
    }
}
