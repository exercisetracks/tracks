// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.core.nav

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlin.math.asin
import kotlin.math.cos
import kotlin.math.min
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * The directions document: one route for one mode, with its turns.
 *
 * Two producers make it, and they must agree (docs/navigation-plan.md, "One
 * contract, two producers"): the server's `POST /maps/route/directions`, and
 * the phone's own BRouter when it has no signal ([DirectionSteps],
 * [StepNames], [RoutePace]). The shape is the server's JSON, field for
 * field, so a route fetched online and one built offline are the same type
 * and the navigation session cannot tell them apart.
 *
 * A step's maneuver uses the vocabulary of Android's Car App Library
 * (`Maneuver`), so a car screen can draw it later without a second mapping.
 */
@Serializable
data class DirectionsDoc(
    val mode: String,
    val geometry: LineGeometry,
    val summary: RouteSummary,
    val steps: List<RouteStep>,
)

@Serializable
data class LineGeometry(
    val type: String = "LineString",
    /** `[lng, lat, ele]`; the elevation is missing only where BRouter had none. */
    val coordinates: List<List<Double>>,
)

@Serializable
data class RouteSummary(
    @SerialName("distance_m") val distanceM: Double,
    @SerialName("duration_s") val durationS: Double? = null,
    /** `brouter`, `your_pace` or `tobler`: what the time was priced from. */
    @SerialName("duration_source") val durationSource: String,
    @SerialName("ascent_m") val ascentM: Int,
    @SerialName("descent_m") val descentM: Int,
)

@Serializable
data class RouteStep(
    val maneuver: Maneuver,
    /** Index into the geometry where the maneuver happens. */
    val at: Int,
    /** Distance from this maneuver to the next. */
    @SerialName("distance_m") val distanceM: Double,
    /** The way the step leaves on; null for the arrival. */
    val road: Road? = null,
    /** Absent when the answer had no times (BRouter without `times`). */
    @SerialName("duration_s") val durationS: Double? = null,
)

@Serializable
data class Maneuver(
    /**
     * `depart`, `arrive`, `straight`, `turn_left`, `turn_slight_left`,
     * `turn_sharp_left` (and the right-hand three), `keep_left`, `keep_right`,
     * `u_turn_left`, `u_turn_right`, `off_ramp_left`, `off_ramp_right`,
     * `roundabout`.
     */
    val type: String,
    /** A roundabout's exit, counted from the entry. */
    val exit: Int? = null,
    /** A roundabout driven clockwise (left-hand traffic). */
    val clockwise: Boolean? = null,
    /**
     * The turn, degrees; negative is left. BRouter's for a turn; for a
     * roundabout, the road out against the road in, measured on the route
     * (BRouter's own is the turning round the ring). Null when not known.
     */
    val angle: Int? = null,
)

@Serializable
data class Road(
    @SerialName("class") val roadClass: String? = null,
    val surface: String? = null,
    val name: String? = null,
    val ref: String? = null,
)

/** Great-circle arithmetic both producers share. */
object Geo {
    /** The server's radius (steps.haversine_m): distances agree to the centimetre. */
    const val EARTH_M = 6371000.0

    // CPython's math.radians/degrees multiply by these constants; the same
    // products keep the last bits the same.
    private const val DEG_TO_RAD = kotlin.math.PI / 180.0
    private const val RAD_TO_DEG = 180.0 / kotlin.math.PI

    fun radians(deg: Double): Double = deg * DEG_TO_RAD
    fun degrees(rad: Double): Double = rad * RAD_TO_DEG

    /** Metres between two `[lng, lat]` points. */
    fun haversineM(a: List<Double>, b: List<Double>): Double {
        val lat1 = radians(a[1])
        val lat2 = radians(b[1])
        val dlat = lat2 - lat1
        val dlng = radians(b[0] - a[0])
        val s1 = sin(dlat / 2)
        val s2 = sin(dlng / 2)
        // Grouped as Python's `a * b * s ** 2` is, for the same rounding.
        val h = s1 * s1 + cos(lat1) * cos(lat2) * (s2 * s2)
        return 2 * EARTH_M * asin(min(1.0, sqrt(h)))
    }

    /** Cumulative distance to each point of a line. */
    fun along(coords: List<List<Double>>): DoubleArray {
        val out = DoubleArray(coords.size)
        for (i in 1 until coords.size) out[i] = out[i - 1] + haversineM(coords[i - 1], coords[i])
        return out
    }
}
