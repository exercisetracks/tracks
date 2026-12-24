// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.car

import android.graphics.Color
import androidx.car.app.model.CarIcon
import androidx.car.app.model.Distance
import androidx.car.app.navigation.model.Destination
import androidx.car.app.navigation.model.Maneuver
import androidx.car.app.navigation.model.MessageInfo
import androidx.car.app.navigation.model.NavigationTemplate.NavigationInfo
import androidx.car.app.navigation.model.RoutingInfo
import androidx.car.app.navigation.model.Step
import androidx.car.app.navigation.model.TravelEstimate
import androidx.car.app.navigation.model.Trip
import androidx.core.graphics.drawable.IconCompat
import com.tracks.app.nav.Navigator
import com.tracks.app.ui.map.ManeuverGlyph
import com.tracks.app.ui.map.wayBackText
import com.tracks.core.nav.DirectionsWords
import com.tracks.core.nav.RouteStep
import com.tracks.core.nav.TurnCues
import java.time.ZonedDateTime
import kotlin.math.roundToInt

/**
 * [Navigator.State] in the Car App Library's words: the turn card, the
 * arrival estimate, and the trip the host is told about.
 *
 * The same state the phone's banner draws, so the two screens agree on
 * every turn and distance. The words are the phone's ([DirectionsWords]),
 * in the short form a card that narrow needs; the host lays them out in its
 * own turn card, which is what makes the car screen look like every other
 * navigation app there, Google Maps included.
 */
internal class CarGuidance(private val imperial: () -> Boolean) {

    private val icons = HashMap<com.tracks.core.nav.Maneuver, CarIcon>()

    /**
     * Everything the car shows for [state], reduced to what a driver would
     * see change: the step, its distance as rounded, the minutes left, the
     * way back as worded. Equal values mean the screen and the trip need no
     * rebuild. Fixes come every second, but most move a distance within its
     * rounding, and hosts throttle an app that sends templates faster than
     * the screen visibly changes.
     */
    fun shownOf(state: Navigator.State?): Any? {
        if (state == null) return null
        val g = state.guidance
        val imperial = imperial()
        return listOf(
            // A new route after a reroute is a new screen even at the same step.
            System.identityHashCode(state.doc),
            state.arrived,
            state.rerouting,
            g?.offRoute,
            g?.wayBack?.let(::wayBackText),
            g?.step,
            g?.let { shown(it.toStepM, imperial) },
            g?.let { shown(it.remainingM, imperial) },
            (g?.remainingS ?: state.doc.summary.durationS)?.let { (it / 60).roundToInt() },
            g?.let { thenStep(state, it.step) != null },
            imperial,
        )
    }

    /** What the template's top card shows for [state]. */
    fun navigationInfo(state: Navigator.State): NavigationInfo {
        val g = state.guidance
        return when {
            state.arrived -> MessageInfo.Builder("You have arrived").apply {
                if (state.destination.isNotEmpty()) setText(state.destination)
                setImage(icon(com.tracks.core.nav.Maneuver("arrive")))
            }.build()
            // A new route is on its way: the host's own loading card.
            state.rerouting -> RoutingInfo.Builder().setLoading(true).build()
            g?.offRoute == true -> MessageInfo.Builder("Off the route").apply {
                setText(g.wayBack?.let(::wayBackText) ?: "Head back to the line")
            }.build()
            // No fix yet: nothing honest to say about distance.
            g == null -> RoutingInfo.Builder().setLoading(true).build()
            else -> {
                val steps = state.doc.steps
                val current = steps.getOrNull(g.step) ?: return RoutingInfo.Builder().setLoading(true).build()
                RoutingInfo.Builder()
                    .setCurrentStep(step(current, state.destination), distance(g.toStepM))
                    .apply { thenStep(state, g.step)?.let { setNextStep(step(it, state.destination)) } }
                    .build()
            }
        }
    }

    /**
     * The turn after the next one, when it comes so close behind that it
     * must be shown with it: the screen's "…, then …". Within the same
     * distance the voice uses ([TurnCues.thenWithinM]).
     */
    fun thenStep(state: Navigator.State, current: Int): RouteStep? {
        val steps = state.doc.steps
        val now = steps.getOrNull(current) ?: return null
        return steps.getOrNull(current + 1)?.takeIf { now.distanceM <= TurnCues.thenWithinM(state.mode) }
    }

    /** Time and distance left, and when it arrives; null when the route has no times. */
    fun destinationEstimate(state: Navigator.State, now: ZonedDateTime = ZonedDateTime.now()): TravelEstimate? {
        val g = state.guidance
        val seconds = (g?.remainingS ?: state.doc.summary.durationS) ?: return null
        val metres = g?.remainingM ?: state.doc.summary.distanceM
        return estimate(metres, seconds, now)
    }

    /**
     * The trip for the host and an instrument cluster: the next maneuver
     * and the destination, each with its estimate. Loading while a new
     * route is asked for, which the host may show as it likes.
     */
    fun trip(state: Navigator.State, now: ZonedDateTime = ZonedDateTime.now()): Trip {
        val g = state.guidance
        if (state.rerouting || g == null) return Trip.Builder().setLoading(true).build()
        val builder = Trip.Builder()
        val destEstimate = destinationEstimate(state, now)
        val current = state.doc.steps.getOrNull(g.step)
        if (current != null && destEstimate != null && !state.arrived) {
            // The time to the turn is a share of the time left, as the
            // phone's remaining time is a share of the steps' times.
            val toTurnS = g.remainingS?.let { s -> if (g.remainingM > 0) s * g.toStepM / g.remainingM else 0.0 } ?: 0.0
            builder.addStep(step(current, state.destination), estimate(g.toStepM, toTurnS, now))
            // A step's road is the one it leaves on, so the road the car is
            // on now is the previous step's.
            state.doc.steps.getOrNull(g.step - 1)?.road
                ?.let(DirectionsWords::roadLabel)?.takeIf { it.isNotEmpty() }
                ?.let(builder::setCurrentRoad)
        }
        if (destEstimate != null) {
            builder.addDestination(
                Destination.Builder().setName(state.destination.ifEmpty { "Destination" }).build(),
                destEstimate,
            )
        }
        return builder.build()
    }

    private fun estimate(metres: Double, seconds: Double, now: ZonedDateTime): TravelEstimate =
        TravelEstimate.Builder(distance(metres), now.plusSeconds(seconds.toLong()))
            .setRemainingTimeSeconds(seconds.toLong().coerceAtLeast(0))
            .build()

    /**
     * The card's words are the short ones ([DirectionsWords.cardText]): the
     * road, beside an arrow that shows the turn. [Step.Builder.setRoad] still
     * carries the road's full label for a cluster or a head-up display.
     */
    private fun step(s: RouteStep, destination: String): Step =
        Step.Builder(DirectionsWords.cardText(s, destination))
            .setManeuver(maneuver(s))
            .apply { s.road?.let { r -> DirectionsWords.roadLabel(r).takeIf { it.isNotEmpty() }?.let(::setRoad) } }
            .build()

    private fun maneuver(s: RouteStep): Maneuver {
        val m = s.maneuver
        val type = maneuverType(m.type, m.exit, m.clockwise)
        return Maneuver.Builder(type)
            .apply { if (needsExit(type)) setRoundaboutExitNumber(m.exit!!.coerceAtLeast(1)) }
            .setIcon(icon(m))
            .build()
    }

    // Keyed by the whole maneuver: a roundabout's drawing changes with its exit and angle.
    private fun icon(m: com.tracks.core.nav.Maneuver): CarIcon = icons.getOrPut(m) {
        CarIcon.Builder(IconCompat.createWithBitmap(ManeuverGlyph.bitmap(m, ICON_PX, Color.WHITE))).build()
    }

    fun distance(metres: Double): Distance = shown(metres, imperial()).let { Distance.create(it.value, it.unit) }

    /** A distance as the turn card shows it. */
    data class Shown(val value: Double, val unit: Int)

    companion object {
        private const val ICON_PX = 128
        private const val METRES_PER_MILE = 1609.344
        private const val FEET_PER_METRE = 3.28084

        /**
         * Tracks' maneuver words, which were chosen from this library's
         * vocabulary (docs/navigation-plan.md, "structured for a car
         * screen"), as the library's types. A roundabout with its exit
         * counted becomes "enter and exit", which needs the exit number;
         * one without is "enter".
         */
        fun maneuverType(type: String, exit: Int?, clockwise: Boolean?): Int = when (type) {
            "depart" -> Maneuver.TYPE_DEPART
            "arrive" -> Maneuver.TYPE_DESTINATION
            "straight" -> Maneuver.TYPE_STRAIGHT
            "turn_left" -> Maneuver.TYPE_TURN_NORMAL_LEFT
            "turn_right" -> Maneuver.TYPE_TURN_NORMAL_RIGHT
            "turn_slight_left" -> Maneuver.TYPE_TURN_SLIGHT_LEFT
            "turn_slight_right" -> Maneuver.TYPE_TURN_SLIGHT_RIGHT
            "turn_sharp_left" -> Maneuver.TYPE_TURN_SHARP_LEFT
            "turn_sharp_right" -> Maneuver.TYPE_TURN_SHARP_RIGHT
            "keep_left" -> Maneuver.TYPE_KEEP_LEFT
            "keep_right" -> Maneuver.TYPE_KEEP_RIGHT
            "u_turn_left" -> Maneuver.TYPE_U_TURN_LEFT
            "u_turn_right" -> Maneuver.TYPE_U_TURN_RIGHT
            "off_ramp_left" -> Maneuver.TYPE_OFF_RAMP_NORMAL_LEFT
            "off_ramp_right" -> Maneuver.TYPE_OFF_RAMP_NORMAL_RIGHT
            "roundabout" -> when {
                exit != null && exit >= 1 && clockwise == true -> Maneuver.TYPE_ROUNDABOUT_ENTER_AND_EXIT_CW
                exit != null && exit >= 1 -> Maneuver.TYPE_ROUNDABOUT_ENTER_AND_EXIT_CCW
                clockwise == true -> Maneuver.TYPE_ROUNDABOUT_ENTER_CW
                else -> Maneuver.TYPE_ROUNDABOUT_ENTER_CCW
            }
            else -> Maneuver.TYPE_UNKNOWN
        }

        private fun needsExit(type: Int) =
            type == Maneuver.TYPE_ROUNDABOUT_ENTER_AND_EXIT_CW || type == Maneuver.TYPE_ROUNDABOUT_ENTER_AND_EXIT_CCW

        /**
         * Rounded as a driver reads it: 10 m steps close in, 50 and then
         * 100 further out, a tenth of a kilometre or mile below ten, whole
         * ones above. "287 m" is a number to read, "300 m" one to see.
         */
        fun shown(metres: Double, imperial: Boolean): Shown {
            val m = metres.coerceAtLeast(0.0)
            if (imperial) {
                val miles = m / METRES_PER_MILE
                if (miles < 0.1) {
                    val feet = m * FEET_PER_METRE
                    val step = if (feet < 100) 10.0 else 50.0
                    return Shown(roundTo(feet, step), Distance.UNIT_FEET)
                }
                return if (miles < 10) Shown(roundTo(miles, 0.1), Distance.UNIT_MILES_P1)
                else Shown(miles.roundToInt().toDouble(), Distance.UNIT_MILES)
            }
            val step = when {
                m < 100 -> 10.0
                m < 500 -> 50.0
                else -> 100.0
            }
            val rounded = roundTo(m, step)
            if (rounded < 1000) return Shown(rounded, Distance.UNIT_METERS)
            val km = m / 1000
            return if (km < 10) Shown(roundTo(km, 0.1), Distance.UNIT_KILOMETERS_P1)
            else Shown(km.roundToInt().toDouble(), Distance.UNIT_KILOMETERS)
        }

        /** To the nearest [step], kept to one decimal so 0.1 steps do not print as 0.30000000000000004. */
        private fun roundTo(x: Double, step: Double): Double =
            (Math.round(x / step) * step * 10).roundToInt() / 10.0
    }
}
