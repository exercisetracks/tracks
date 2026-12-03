// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.core.nav

import com.tracks.core.format.Units
import kotlin.math.floor
import kotlin.math.max
import kotlin.math.roundToInt

/**
 * What to say, and when, as a session's guidance changes
 * (docs/navigation-plan.md: "Spoken turns follow RunCues").
 *
 * Three cues a turn: early, near, and at it. Early and near are distances
 * scaled by speed, so a car on a motorway hears the exit two kilometres out
 * and the same car in town hears its turn a few hundred metres before, and a
 * walker hears neither from a kilometre off. Each is said at most once a
 * step; a cue reached already inside a later one's distance (a short step
 * after the last turn) is skipped for the later one rather than said late,
 * since "In 300 metres" said at 40 metres is wrong where it matters.
 *
 * Words only; speaking them, and the buzz that goes with the near and at
 * cues, is the app's (RunCues), so this is tested without a speech engine.
 */
class TurnCues(
    private val mode: String,
    private val arriveAt: String = "",
    private val imperial: () -> Boolean = { Units.imperial },
) {

    enum class Kind { Early, Near, At, Arrived }

    data class Cue(val step: Int, val kind: Kind, val text: String) {
        /** Near, at and arrival buzz as well: those are the ones to act on. */
        val buzz: Boolean get() = kind != Kind.Early
    }

    private val said = HashSet<Pair<Int, Kind>>()

    /** The cue [g] calls for, if any; each is given once. */
    fun next(doc: DirectionsDoc, g: NavigationSession.Guidance, speedMps: Double?): Cue? {
        if (g.arrived) {
            return once(doc.steps.lastIndex, Kind.Arrived) {
                if (arriveAt.isNotEmpty()) "You have arrived at $arriveAt" else "You have arrived"
            }
        }
        if (g.offRoute) return null
        val step = doc.steps.getOrNull(g.step) ?: return null
        val speed = speedMps?.takeIf { it.isFinite() && it > 0 }
        val d = distances(speed)
        val at = g.toStepM
        val sentence = DirectionsWords.stepText(step, arriveAt, spoken = true)
        val arriving = step.maneuver.type == "arrive"
        return when {
            // The arrival has its own cue, a moment later; "Arrive at the
            // lake. You have arrived at the lake" is one sentence too many.
            at <= d.at && arriving -> null
            at <= d.at -> once(g.step, Kind.At) {
                // The next turn close behind this one is said with it: there
                // will be no time for its own near cue.
                val then = doc.steps.getOrNull(g.step + 1)
                    ?.takeIf { step.distanceM < d.near }
                    ?.let { DirectionsWords.stepText(it, arriveAt, spoken = true) }
                if (then != null) "$sentence, then ${lowerFirst(then)}" else sentence
            }
            at <= d.near -> if (said(g.step, Kind.At)) null else once(g.step, Kind.Near) {
                "In ${spokenDistance(at, imperial())}, ${lowerFirst(sentence)}"
            }
            // Only well outside the near distance: early said just before
            // near is the same sentence twice.
            at <= d.early && at > d.near * 1.5 ->
                if (said(g.step, Kind.Near) || said(g.step, Kind.At)) null
                else once(g.step, Kind.Early) { "In ${spokenDistance(at, imperial())}, ${lowerFirst(sentence)}" }
            else -> null
        }
    }

    /**
     * The opening line: where it goes, and the first thing to do. Naming the
     * first turn here stands for its early cue, which would only repeat it.
     */
    fun opening(doc: DirectionsDoc): String {
        val first = doc.steps.firstOrNull()
        val start = first?.let { DirectionsWords.stepText(it, arriveAt, spoken = true) } ?: "Start"
        val toward = if (arriveAt.isNotEmpty()) "Directions to $arriveAt. " else ""
        val next = doc.steps.getOrNull(1)?.takeIf { it.maneuver.type != "arrive" }
        val then = if (next != null && first != null) {
            said += 1 to Kind.Early
            ", then in ${spokenDistance(first.distanceM, imperial())}, ${lowerFirst(DirectionsWords.stepText(next, arriveAt, spoken = true))}"
        } else {
            ""
        }
        return "$toward$start$then"
    }

    /** A new route: what has been said is about the old one's steps. */
    fun reset() = said.clear()

    private fun said(step: Int, kind: Kind) = (step to kind) in said

    private inline fun once(step: Int, kind: Kind, text: () -> String): Cue? =
        if (said.add(step to kind)) Cue(step, kind, text()) else null

    private class Distances(val early: Double, val near: Double, val at: Double)

    private fun distances(speed: Double?): Distances {
        val (early, near, atFloor) = bands(mode)
        // Unknown speed: the long end, so nothing is said too late.
        fun Band.at(seconds: Double) = if (speed == null) hi else (speed * seconds).coerceIn(lo, hi)
        return Distances(early.at(EARLY_S), near.at(NEAR_S), max(atFloor, (speed ?: 0.0) * AT_S))
    }

    private data class Band(val lo: Double, val hi: Double)

    companion object {
        private fun bands(mode: String): Triple<Band, Band, Double> = when (mode) {
            "car", "overland" -> Triple(Band(500.0, 2000.0), Band(100.0, 300.0), 30.0)
            "cycling", "mtb" -> Triple(Band(250.0, 1000.0), Band(40.0, 150.0), 15.0)
            else -> Triple(Band(200.0, 500.0), Band(25.0, 50.0), 10.0)
        }

        /**
         * How close behind a turn the next one must come to be given with
         * it: the longest near distance for [mode]. The car's turn card
         * shows the next turn as a "then" from this distance, the screen's
         * version of the spoken "…, then …".
         */
        fun thenWithinM(mode: String): Double = bands(mode).second.hi

        /** How long before a turn each cue comes, at the current speed. */
        const val EARLY_S = 75.0
        const val NEAR_S = 15.0
        const val AT_S = 3.0

        /**
         * A distance as it is said: "300 metres", "1.5 kilometres", "500
         * feet", "half a mile". Rounded more coarsely than it is shown,
         * since "in 287 metres" is harder to act on than "in 300".
         */
        fun spokenDistance(metres: Double, imperial: Boolean): String {
            if (imperial) {
                val miles = metres / 1609.344
                if (miles < 0.2) {
                    val feet = max(50, roundTo(metres * 3.28084, if (metres * 3.28084 >= 300) 100.0 else 50.0))
                    return "$feet feet"
                }
                if (miles < 0.375) return "a quarter of a mile"
                if (miles < 0.625) return "half a mile"
                if (miles < 0.875) return "three quarters of a mile"
                return plural(tenths(miles), "mile")
            }
            if (metres < 1000) {
                val m = max(10, roundTo(metres, if (metres >= 100) 50.0 else 10.0))
                return if (m >= 1000) "1 kilometre" else "$m metres"
            }
            return plural(tenths(metres / 1000), "kilometre")
        }

        private fun roundTo(x: Double, step: Double): Int = (floor(x / step + 0.5) * step).roundToInt()

        /** Tenths below ten, whole numbers above: "1.5", "12". */
        private fun tenths(x: Double): String =
            if (x < 10) {
                val t = floor(x * 10 + 0.5) / 10
                if (t == floor(t)) t.toInt().toString() else t.toString()
            } else {
                floor(x + 0.5).toInt().toString()
            }

        private fun plural(n: String, unit: String) = if (n == "1") "1 $unit" else "$n ${unit}s"

        private fun lowerFirst(s: String) = s.replaceFirstChar { it.lowercase() }
    }
}
