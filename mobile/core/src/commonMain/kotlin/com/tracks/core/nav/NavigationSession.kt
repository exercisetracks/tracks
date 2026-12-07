// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.core.nav

import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * Guidance along one route: fixes in, state out (docs/navigation-plan.md,
 * "The phone"). No UI, no Android, no clock of its own, so the Map tab, the
 * notification and a future car screen are views of the same state, and every
 * rule here runs in a unit test.
 *
 * One session is one route. A new route (the user left this one) is a new
 * session; [stopsAhead] says which of the asked-for stops it still has to
 * reach.
 *
 * ## Matching a fix to the line
 *
 * The fix is projected onto the line's segments, searched in a window from
 * just behind the last match to a little ahead of it, never the whole line
 * first. A route that comes back along itself (out and back to a viewpoint,
 * a lollipop loop) has two candidates under the same fix, and the nearest is
 * as likely to be the way back as the way out. The window keeps the far leg
 * out of reach, and within it a candidate further along than the last match
 * pays [AHEAD_PENALTY] a metre, so of two legs a few metres apart the one
 * being travelled wins. Only when nothing in the window is close is the rest
 * of the line ahead searched, for a user who rejoined it further on.
 *
 * ## Off the route
 *
 * More than [OFF_ROUTE_M] from the line for [OFF_ROUTE_FIXES] fixes in a row.
 * The margin grows with the fix's inaccuracy, since a 30 m fix 50 m off is
 * not evidence of anything, and with speed, since a car on a ramp beside the
 * motorway it is leaving looks off for a second. One bad fix never re-routes:
 * three in a row is about three seconds, and a phone in a city canyon throws
 * single fixes across the street.
 *
 * ## Arriving
 *
 * Within [ARRIVE_M] of the line's end, more with a vague fix. A drive also
 * arrives when it leaves the line within [PARK_WITHIN_M] of the end
 * ([parkWithinM]): a route ends on the road beside the destination, and a car
 * park's entrance is often short of that point. A car turning into it has
 * arrived, not left the route, and asking for a new route from the car park
 * would only send the driver back out onto the road. On foot or by bike
 * the strict rule stays: a walker 150 m from a trail's end may be on the
 * far side of a river from it.
 */
class NavigationSession(
    val doc: DirectionsDoc,
    /** The stops this route was asked for, `[lng, lat]`, in order. */
    private val stops: List<List<Double>>,
) {

    data class Fix(
        val lng: Double,
        val lat: Double,
        val accuracyM: Double? = null,
        val speedMps: Double? = null,
    )

    data class Guidance(
        /** Index into the doc's steps of the next maneuver: the arrival at the end. */
        val step: Int,
        /** Along the line to that maneuver. */
        val toStepM: Double,
        val remainingM: Double,
        /** Null when the route had no times. */
        val remainingS: Double?,
        /** How far along the line the user is. */
        val alongM: Double,
        /** The matched point on the line, `[lng, lat]`. */
        val onLine: List<Double>,
        val offRoute: Boolean,
        /** Off the route: which way, and how far, back to it. */
        val wayBack: WayBack?,
        val arrived: Boolean,
    )

    /** Degrees from true north, and metres. */
    data class WayBack(val bearingDeg: Double, val metres: Double)

    private val coords = doc.geometry.coordinates
    private val along = Geo.along(coords)
    private val total = along.lastOrNull() ?: 0.0
    private val stepAlong = DoubleArray(doc.steps.size) { along[doc.steps[it].at.coerceIn(0, along.lastIndex)] }

    /** Where each stop after the first falls along the line, matched in order. */
    private val stopAlong: DoubleArray = run {
        val out = DoubleArray(stops.size)
        var from = 0
        for (s in 1 until stops.size) {
            if (s == stops.lastIndex) {
                out[s] = total
                break
            }
            var best = from
            var bestD = Double.MAX_VALUE
            for (i in from until coords.size) {
                val d = Geo.haversineM(coords[i], stops[s])
                if (d < bestD) {
                    bestD = d
                    best = i
                }
            }
            out[s] = along[best]
            from = best
        }
        out
    }

    private var progress = 0.0
    private var offCount = 0
    private var arrived = false

    /** Off the line this near the end is there; zero outside a car (see the class notes). */
    private val parkWithinM = parkWithinM(doc.mode)

    /** The last guidance given, or null before the first usable fix. */
    var guidance: Guidance? = null
        private set

    /** The next fix. Returns the new guidance; a fix too vague to use leaves it as it was. */
    fun update(fix: Fix): Guidance? {
        if (coords.size < 2) return null
        val accuracy = fix.accuracyM ?: 0.0
        if (accuracy > MAX_ACCURACY_M) return guidance
        if (arrived) return guidance

        val speed = fix.speedMps?.takeIf { it.isFinite() && it >= 0 } ?: 0.0
        val margin = OFF_ROUTE_M + min(accuracy, MAX_ACCURACY_MARGIN_M) + min(speed * SPEED_MARGIN_S, MAX_SPEED_MARGIN_M)

        val ahead = max(WINDOW_AHEAD_M, speed * WINDOW_AHEAD_S)
        var match = nearest(fix, progress - WINDOW_BACK_M, progress + ahead)
        if (match == null || match.distance > margin) {
            // Rejoined further on, past a stretch the window does not reach.
            val further = nearest(fix, progress - WINDOW_BACK_M, Double.MAX_VALUE)
            if (further != null && further.distance <= margin) match = further
        }
        val on = match != null && match.distance <= margin
        offCount = if (on) 0 else offCount + 1
        val off = offCount >= OFF_ROUTE_FIXES
        if (on) progress = match!!.alongM

        val end = coords.last()
        val toEnd = Geo.haversineM(listOf(fix.lng, fix.lat), end)
        val arriveWithin = ARRIVE_M + min(accuracy, ARRIVE_M)
        // Off the line beside the end: the car park, not a wrong turn. The
        // last point matched on the line must be near the end too, or a
        // route that loops back past its own end would arrive early.
        val parked = off && toEnd <= parkWithinM && total - progress <= parkWithinM
        if ((on && total - progress <= arriveWithin) || toEnd <= arriveWithin || parked) {
            arrived = true
            progress = total
        }

        val step = stepAt(progress)
        val wayBack = if (off && !arrived) {
            val back = nearest(fix, progress - WINDOW_BACK_M, Double.MAX_VALUE) ?: nearest(fix, 0.0, Double.MAX_VALUE)
            back?.let { WayBack(bearing(fix.lng, fix.lat, it.point[0], it.point[1]), it.distance) }
        } else {
            null
        }
        return Guidance(
            step = step,
            toStepM = max(0.0, stepAlong.getOrElse(step) { total } - progress),
            remainingM = max(0.0, total - progress),
            remainingS = remainingSeconds(progress),
            alongM = progress,
            onLine = pointAt(progress),
            offRoute = off && !arrived,
            wayBack = wayBack,
            arrived = arrived,
        ).also { guidance = it }
    }

    /**
     * The stops still to reach, as indices into the stops the route was asked
     * for: the ones after the start that lie ahead, and always the last. A new
     * route goes from where the user is to these.
     */
    fun stopsAhead(): List<Int> =
        (1 until stops.size).filter { it == stops.lastIndex || stopAlong[it] > progress + STOP_PASSED_M }

    /** The first maneuver still ahead; the arrival once all are passed. */
    private fun stepAt(at: Double): Int {
        for (i in 1 until stepAlong.size) if (stepAlong[i] > at) return i
        return doc.steps.lastIndex.coerceAtLeast(0)
    }

    /**
     * The time left: the steps ahead in full, and the share of the one being
     * travelled still to go. Falls back to the route's whole time pro rata
     * when a step has none.
     */
    private fun remainingSeconds(at: Double): Double? {
        val steps = doc.steps
        if (steps.isNotEmpty() && steps.all { it.durationS != null || it.maneuver.type == "arrive" }) {
            var s = 0.0
            for (i in steps.indices) {
                val d = steps[i].durationS ?: continue
                val from = stepAlong[i]
                val to = stepAlong.getOrElse(i + 1) { total }
                if (to <= at) continue
                s += if (from >= at || to <= from) d else d * (to - at) / (to - from)
            }
            return s
        }
        val whole = doc.summary.durationS ?: return null
        return if (total > 0) whole * (total - at) / total else 0.0
    }

    private class Match(val alongM: Double, val distance: Double, val point: List<Double>)

    /** The nearest point on the segments overlapping `[from, to]` along the line. */
    private fun nearest(fix: Fix, from: Double, to: Double): Match? {
        // Metres in a plane centred on the fix: over the few hundred metres a
        // window spans, the error is far below a GPS fix's.
        val kx = Geo.radians(1.0) * Geo.EARTH_M * cos(Geo.radians(fix.lat))
        val ky = Geo.radians(1.0) * Geo.EARTH_M
        var best: Match? = null
        var bestScore = Double.MAX_VALUE
        for (k in 0 until coords.size - 1) {
            if (along[k + 1] < from) continue
            if (along[k] > to) break
            val ax = (coords[k][0] - fix.lng) * kx
            val ay = (coords[k][1] - fix.lat) * ky
            val bx = (coords[k + 1][0] - fix.lng) * kx
            val by = (coords[k + 1][1] - fix.lat) * ky
            val dx = bx - ax
            val dy = by - ay
            val len2 = dx * dx + dy * dy
            val t = if (len2 == 0.0) 0.0 else ((-ax * dx - ay * dy) / len2).coerceIn(0.0, 1.0)
            val px = ax + t * dx
            val py = ay + t * dy
            val d = sqrt(px * px + py * py)
            val at = along[k] + t * (along[k + 1] - along[k])
            val score = d + AHEAD_PENALTY * max(0.0, at - progress)
            if (score < bestScore) {
                bestScore = score
                best = Match(at, d, listOf(fix.lng + px / kx, fix.lat + py / ky))
            }
        }
        return best
    }

    /** The point [at] metres along the line. */
    fun pointAt(at: Double): List<Double> {
        if (at <= 0) return coords.first().take(2)
        for (k in 0 until coords.size - 1) {
            if (along[k + 1] >= at) {
                val seg = along[k + 1] - along[k]
                val t = if (seg == 0.0) 0.0 else (at - along[k]) / seg
                return listOf(
                    coords[k][0] + t * (coords[k + 1][0] - coords[k][0]),
                    coords[k][1] + t * (coords[k + 1][1] - coords[k][1]),
                )
            }
        }
        return coords.last().take(2)
    }

    companion object {
        const val OFF_ROUTE_M = 40.0
        const val OFF_ROUTE_FIXES = 3
        /** Of a fix's stated accuracy, the most added to the margin. */
        const val MAX_ACCURACY_MARGIN_M = 50.0
        /** Fixes vaguer than this say nothing about which road the user is on. */
        const val MAX_ACCURACY_M = 100.0
        const val SPEED_MARGIN_S = 2.0
        const val MAX_SPEED_MARGIN_M = 40.0
        const val WINDOW_BACK_M = 30.0
        const val WINDOW_AHEAD_M = 300.0
        const val WINDOW_AHEAD_S = 60.0
        /** Metres of distance a metre of jumping ahead costs, in matching. */
        const val AHEAD_PENALTY = 0.05
        /** Within this of the end (more with a vague fix) is there. */
        const val ARRIVE_M = 25.0
        /** A drive that leaves the line this near its end has parked there. */
        const val PARK_WITHIN_M = 150.0

        /** How near the end leaving the line counts as arriving, by mode: only a car parks. */
        fun parkWithinM(mode: String): Double = if (mode == "car" || mode == "overland") PARK_WITHIN_M else 0.0
        const val STOP_PASSED_M = 20.0

        /** The initial great-circle bearing from one point to another, 0–360. */
        fun bearing(lng1: Double, lat1: Double, lng2: Double, lat2: Double): Double {
            val p1 = Geo.radians(lat1)
            val p2 = Geo.radians(lat2)
            val dl = Geo.radians(lng2 - lng1)
            val y = sin(dl) * cos(p2)
            val x = cos(p1) * sin(p2) - sin(p1) * cos(p2) * cos(dl)
            return (Geo.degrees(atan2(y, x)) + 360.0) % 360.0
        }
    }
}
