// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.core.nav

import com.tracks.core.format.Units
import com.tracks.core.format.fixed
import kotlin.math.floor
import kotlin.math.max
import kotlin.math.roundToInt

/**
 * Words for the directions document. The server sends maneuvers in the Car
 * App Library's vocabulary, not sentences, so each client words them; this
 * is the web's wording (frontend/src/pages/maps/utils/directions.js), the
 * same sentences on the phone's screen and in its voice.
 */
object DirectionsWords {

    val MODE_LABELS: Map<String, String> = linkedMapOf(
        "car" to "Car", "cycling" to "Cycling", "mtb" to "MTB", "hiking" to "Hiking", "overland" to "Overland",
    )

    // What a road with no name is called, by its class: "Turn left onto the
    // track" says more than "Turn left" on a hillside with three ways off it.
    private val UNNAMED = mapOf(
        "path" to "the trail", "track" to "the track", "footway" to "the footpath",
        "bridleway" to "the bridleway", "cycleway" to "the cycle path", "steps" to "the steps",
        "motorway_link" to "the ramp", "trunk_link" to "the ramp", "service" to "the service road",
        "ferry" to "the ferry",
    )

    private val VERBS = mapOf(
        "straight" to "Continue straight",
        "turn_left" to "Turn left", "turn_right" to "Turn right",
        "turn_slight_left" to "Bear left", "turn_slight_right" to "Bear right",
        "turn_sharp_left" to "Turn sharp left", "turn_sharp_right" to "Turn sharp right",
        "keep_left" to "Keep left", "keep_right" to "Keep right",
        "u_turn_left" to "Make a U-turn", "u_turn_right" to "Make a U-turn",
        "off_ramp_left" to "Take the exit on the left", "off_ramp_right" to "Take the exit on the right",
    )

    /**
     * A road as shown: "High Street (B1234)", "A1", "the track", or "".
     * [spoken] drops the reference beside a name: read aloud, a bracket is
     * either silence or the word "bracket", and the name is what the sign says.
     */
    fun roadLabel(road: Road?, spoken: Boolean = false): String {
        if (road == null) return ""
        val name = road.name
        val ref = road.ref
        if (name != null && ref != null && !name.contains(ref)) return if (spoken) name else "$name ($ref)"
        return name ?: ref ?: UNNAMED[road.roadClass] ?: ""
    }

    /**
     * One step as a car's turn card words it: the road, as Google Maps' card
     * does, because the arrow beside it already shows the turn. The full
     * sentence ([stepText]) wrapped to two or three lines on a card a third
     * of the screen wide, and hosts shrink a long cue to fit, so the card's
     * height and its text size changed from one turn to the next.
     *
     * A road with a name or number is named as speech names it (the number
     * in brackets beside a name made the line longest of all). Where nothing
     * names it, the sentence stays: "Turn left onto the track" says what
     * the arrow cannot. A roundabout keeps its exit, which no arrow shows;
     * an exit ramp keeps only its verb, which already says it is a ramp.
     */
    fun cardText(step: RouteStep, arriveAt: String = ""): String {
        val r = step.road
        val named = if (r?.name != null || r?.ref != null) roadLabel(r, spoken = true) else ""
        val type = step.maneuver.type
        return when {
            type == "arrive" -> arriveAt.ifEmpty { "Arrive" }
            type == "roundabout" -> {
                val exit = step.maneuver.exit?.let { "${ordinal(it)} exit" } ?: "exit"
                if (named.isNotEmpty()) "${exit.replaceFirstChar(Char::uppercaseChar)} onto $named" else "Take the $exit"
            }
            named.isNotEmpty() -> named
            type.startsWith("off_ramp") -> VERBS.getValue(type)
            else -> stepText(step, arriveAt)
        }
    }

    fun ordinal(n: Int): String {
        val v = n % 100
        val suffix = if (v in 11..13) "th" else when (n % 10) { 1 -> "st"; 2 -> "nd"; 3 -> "rd"; else -> "th" }
        return "$n$suffix"
    }

    /** One step as a sentence; [arriveAt] names the last stop. [spoken]: see [roadLabel]. */
    fun stepText(step: RouteStep, arriveAt: String = "", spoken: Boolean = false): String {
        val road = roadLabel(step.road, spoken)
        return when (step.maneuver.type) {
            "depart" -> if (road.isNotEmpty()) "Start on $road" else "Start"
            "arrive" -> if (arriveAt.isNotEmpty()) "Arrive at $arriveAt" else "Arrive"
            "roundabout" -> {
                val exit = step.maneuver.exit?.let { "take the ${ordinal(it)} exit" } ?: "take the exit"
                "At the roundabout, $exit${if (road.isNotEmpty()) " onto $road" else ""}"
            }
            else -> {
                val verb = VERBS[step.maneuver.type] ?: "Continue"
                if (road.isNotEmpty()) "$verb onto $road" else verb
            }
        }
    }

    /** "1 h 25 min", "12 min", "< 1 min"; days for a trip that long. */
    fun travel(seconds: Double?): String {
        if (seconds == null || !seconds.isFinite()) return "—"
        val minutes = jsRound(seconds / 60)
        if (minutes < 1) return "< 1 min"
        if (minutes < 60) return "$minutes min"
        val h = minutes / 60
        val m = minutes % 60
        if (h >= 24) return "${h / 24} d ${h % 24} h"
        return if (m != 0) "$h h $m min" else "$h h"
    }

    /** The same, short enough for a mode's chip: "3h 11m", "47m", "1d 2h". */
    fun travelShort(seconds: Double?): String {
        if (seconds == null || !seconds.isFinite()) return "—"
        val minutes = jsRound(seconds / 60)
        if (minutes < 1) return "<1m"
        if (minutes < 60) return "${minutes}m"
        val h = minutes / 60
        if (h >= 24) return "${h / 24}d ${h % 24}h"
        return if (minutes % 60 != 0) "${h}h ${minutes % 60}m" else "${h}h"
    }

    /** A leg's length: metres up to a kilometre, then km (or feet, then miles). */
    fun leg(metres: Double, imperial: Boolean = Units.imperial): String {
        if (imperial) {
            val feet = metres * 3.28084
            if (feet < 1000) return "${max(10, jsRound(feet / 10) * 10)} ft"
            val mi = metres / 1609.344
            return if (mi < 10) "${fixed(mi, 1)} mi" else "${jsRound(mi)} mi"
        }
        if (metres < 1000) return "${max(10, jsRound(metres / 10) * 10)} m"
        val km = metres / 1000
        return if (km < 10) "${fixed(km, 1)} km" else "${jsRound(km)} km"
    }

    /** Where the time came from, said plainly beside it. */
    fun timeSource(source: String, mode: String): String = when {
        source == "your_pace" -> if (mode == "hiking") "From your recent hikes" else "From your recent rides"
        source == "tobler" -> "Typical hiking pace (Tobler), with terrain"
        mode == "car" || mode == "overland" -> "Estimated from the roads"
        else -> "Typical pace"
    }

    /** A refusal as what to do about it. */
    fun refusal(r: Navigation.Refused): String = when (r.code) {
        "outside_areas" -> "${r.message}. Download the area under Offline maps first."
        else -> r.message
    }

    // JavaScript's Math.round: halves round up, as the web's wording does.
    private fun jsRound(x: Double): Int = floor(x + 0.5).roundToInt()
}
