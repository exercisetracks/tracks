// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.core.nav

/**
 * The modes directions are given for and the limits on asking, the same on
 * the phone as on the server (app.services.navigation.directions,
 * brouter_downloader.NAVIGATION_PROFILES), so a route the phone refuses
 * offline is one the server would refuse too, with the same words.
 */
object Navigation {

    /** Each mode's BRouter profile: Tracks' own, from brouter/profiles/. */
    val PROFILES: Map<String, String> = linkedMapOf(
        "car" to "tracks-car.brf",
        "cycling" to "tracks-cycling.brf",
        "mtb" to "tracks-mtb.brf",
        "hiking" to "tracks-hiking.brf",
        "overland" to "tracks-overland.brf",
    )
    val MODES: List<String> = PROFILES.keys.toList()

    /** Straight-line legs between stops. BRouter is not hierarchical; past
     *  this a search runs for minutes and ends out of memory, on a phone sooner. */
    const val MAX_ROUTE_M = 500_000.0
    const val MAX_STOPS = 25

    /**
     * A request directions cannot answer, with the server's code: `too_far`,
     * `outside_areas`, `closed_to_bikes`, `no_route`, `bad_stops`,
     * `unknown_mode`, `routing_failed`. The code says whether trying again
     * elsewhere (online, another mode) can help.
     */
    class Refused(val code: String, override val message: String) : Exception(message)

    /**
     * The server's checks before routing. [covered] says whether a point is
     * inside a downloaded area: directions are given only there, where the
     * tiles that name the streets are.
     */
    fun check(stops: List<List<Double>>, mode: String, covered: (lng: Double, lat: Double) -> Boolean) {
        if (mode !in PROFILES) throw Refused("unknown_mode", "Mode must be one of ${MODES.joinToString(", ")}")
        if (stops.size !in 2..MAX_STOPS || stops.any { it.size < 2 }) {
            throw Refused("bad_stops", "Between 2 and $MAX_STOPS stops")
        }
        if (stops.any { it[0] !in -180.0..180.0 || it[1] !in -90.0..90.0 }) {
            throw Refused("bad_stops", "A stop is not on the earth")
        }
        val legs = stops.zipWithNext().sumOf { (a, b) -> Geo.haversineM(a, b) }
        if (legs > MAX_ROUTE_M) {
            throw Refused("too_far", "Routes are limited to ${(MAX_ROUTE_M / 1000).toInt()} km for now")
        }
        if (stops.any { !covered(it[0], it[1]) }) {
            throw Refused("outside_areas", "Directions are only available inside downloaded areas")
        }
    }
}
