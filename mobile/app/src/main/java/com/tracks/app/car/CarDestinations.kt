// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.car

import com.tracks.app.map.PhoneDirections
import com.tracks.core.api.PoiHit
import com.tracks.core.api.PoiSearch
import com.tracks.core.nav.DirectionsWords
import com.tracks.core.nav.Navigation
import com.tracks.core.nav.PhoneRouteStop
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch

/**
 * A destination asked for from the car, by the assistant ("Hey Google,
 * navigate to …") or another app on the car (docs/android-auto-plan.md,
 * "Destinations from the assistant"). Google's review requires a navigation
 * app to take these (NF-6, VC-1); with no keyboard on a car screen, voice is
 * how a trip starts there.
 *
 * A point is routed to at once. A name is searched for, as the phone's map
 * searches: the server first, and the phone's own downloaded gazetteer when
 * the server cannot be reached. One answer is routed to; a category
 * ("gas stations") with several is offered as a short list, nearest first,
 * since the driver has to choose. "Add a stop" puts the place before the
 * stops still ahead and keeps the trip going.
 *
 * The trip is the phone's, started as the phone starts one, so it is guided,
 * spoken and shown in the phone's notification exactly the same.
 *
 * Everything that touches the system comes in as a function, so the order
 * of the steps and every failure's words can be tested without a car.
 */
internal class CarDestinations(
    private val scope: CoroutineScope,
    /** Where the car is now; null if no fix comes soon enough. */
    private val here: suspend () -> PhoneRouteStop?,
    /** The trip under way, if any: its mode and the stops ahead. */
    private val trip: () -> Pair<String, List<PhoneRouteStop>>?,
    private val search: suspend (query: String, lat: Double, lng: Double) -> PoiSearch,
    private val route: suspend (stops: List<PhoneRouteStop>, mode: String) -> PhoneDirections.Answer,
    /** Start guiding; false if guidance could not be started. */
    private val start: (PhoneDirections.Answer, List<PhoneRouteStop>, String) -> Boolean,
    /** A line on the car's screen, or null to clear it. */
    private val say: (String?) -> Unit,
    /** Offer a choice of places; the callback takes the driver's pick. */
    private val choose: (title: String, places: List<PoiHit>, pick: (PoiHit) -> Unit) -> Unit,
) {

    private var job: Job? = null

    fun handle(request: GeoRequest) {
        job?.cancel()
        job = scope.launch {
            try {
                go(request)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                say(failure(e))
            }
        }
    }

    private suspend fun go(request: GeoRequest) {
        val from = here() ?: return say(NO_FIX)
        if (request.hasPoint) {
            val name = request.query ?: DESTINATION
            return routeTo(request, from, PhoneRouteStop(request.lng!!, request.lat!!, name))
        }
        val query = request.query ?: return
        say("Searching for $query")
        val found = search(query, from.lat, from.lng)
        val hits = found.hits
        val category = found.category
        when {
            hits.isEmpty() -> say("No places found for $query")
            category != null && hits.size > 1 -> {
                say(null)
                choose(category, hits.take(MAX_CHOICES)) { hit ->
                    job?.cancel()
                    job = scope.launch {
                        try {
                            routeTo(request, here() ?: from, hit.asStop())
                        } catch (e: CancellationException) {
                            throw e
                        } catch (e: Exception) {
                            say(failure(e))
                        }
                    }
                }
            }
            else -> routeTo(request, from, hits.first().asStop())
        }
    }

    private suspend fun routeTo(request: GeoRequest, from: PhoneRouteStop, place: PhoneRouteStop) {
        val going = trip()
        // A stop joins the trip in its own mode; a new trip takes the host's.
        val (mode, stops) = if (request.addStop && going != null) {
            going.first to listOf(from, place) + going.second
        } else {
            request.mode to listOf(from, place)
        }
        say("Finding a route to ${place.name ?: DESTINATION}")
        val answer = route(stops, mode)
        if (start(answer, stops, mode)) say(null) else say(NO_GUIDANCE)
    }

    private fun PoiHit.asStop() = PhoneRouteStop(lng, lat, name)

    private fun failure(e: Exception): String =
        (e as? Navigation.Refused)?.let { "No route. ${DirectionsWords.refusal(it)}" } ?: NO_ROUTE

    companion object {
        /** A car's list shows about six rows; more is scrolling while driving. */
        const val MAX_CHOICES = 6
        const val DESTINATION = "Destination"
        const val NO_FIX = "Waiting for your location"
        const val NO_ROUTE = "Directions failed"
        const val NO_GUIDANCE = "Open Tracks on your phone to start guidance"
    }
}
