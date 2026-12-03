// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.map

import android.util.Log
import btools.router.FormatJson
import btools.router.OsmNodeNamed
import btools.router.OsmNogoPolygon
import btools.router.RoutingContext
import btools.router.RoutingEngine
import com.tracks.core.nav.Navigation
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * BRouter, running on the phone.
 *
 * ## The same engine, not a simplified one
 *
 * This is the routing core the `brouter` container runs, vendored into
 * `:routing-brouter` and handed the same rd5 segments and the same
 * `trekking.brf`. That matters more than it sounds: a route planned in a valley
 * and the same route re-planned at home must agree, or the feature is a
 * different feature depending on signal. Because both ends finish in BRouter's
 * own [FormatJson], an offline result is not merely equivalent to the server's
 * — it is the same document, down to the `filtered ascend` property the map
 * screen reads.
 *
 * ## What it costs
 *
 * The search is CPU and memory over memory-mapped rd5, so it runs on the IO
 * dispatcher and is given a deadline. BRouter's own Android app routes tens of
 * kilometres in a second or two on hardware far older than this; a route that
 * has not finished in [TIMEOUT_MS] is not slow, it is a search that has escaped
 * into a region with no connecting ways and would otherwise run until the
 * process died.
 */
class OfflineRouter(private val data: OfflineRoutingData) {

    /**
     * Snap [coordinates] (in `[lng, lat]` order, as the server takes them) to
     * trails, returning BRouter's GeoJSON.
     *
     * Returns null when the phone cannot answer at all — no profile, a missing
     * segment, or a search that found nothing. Null rather than an exception
     * because "route online instead" is the caller's ordinary next move, not an
     * error path.
     */
    suspend fun snap(
        coordinates: List<List<Double>>,
    ): String? = withContext(Dispatchers.IO) {
        if (coordinates.size < 2) return@withContext null

        val profile = data.profile() ?: return@withContext null
        val lngs = coordinates.map { it[0] }
        val lats = coordinates.map { it[1] }
        if (!data.covers(lngs.min(), lats.min(), lngs.max(), lats.max())) return@withContext null

        val context = RoutingContext().apply {
            // A path, not a name. With no `profileBaseDir` system property set,
            // ProfileCache treats this as the file itself and looks for
            // lookups.dat next to it — which is why the two are downloaded into
            // the same directory.
            localFunction = profile.absolutePath
        }
        run(coordinates, context)
    }

    /**
     * Directions between [stops] for one mode, as BRouter's GeoJSON with the
     * voice hints the steps are built from: the request the server makes of
     * its own BRouter (app.services.navigation.directions), so the answer is
     * the one [com.tracks.core.nav.DirectionSteps] was held to.
     *
     * [noGo] rings (`[lng, lat]`, unclosed) are absolute no-go areas, as the
     * server's `polygons` are: an MTB route's closed land.
     *
     * Throws [Navigation.Refused]: `routing_failed` when the phone lacks the
     * profile or a segment (fetched with the area's routing data), `no_route`
     * or `closed_to_bikes` when BRouter found nothing.
     */
    suspend fun directions(
        stops: List<List<Double>>,
        mode: String,
        allow4x4: Boolean,
        noGo: List<List<DoubleArray>>,
    ): String = withContext(Dispatchers.IO) {
        val profile = data.profileFor(mode)
            ?: throw Navigation.Refused("routing_failed", "Offline directions need routing data this phone has not downloaded yet")
        val lngs = stops.map { it[0] }
        val lats = stops.map { it[1] }
        // The server fetches a little past the stops for a route that bends
        // out of their box; the phone can only check it holds them.
        if (!data.holdsSegments(lngs.min() - 0.2, lats.min() - 0.2, lngs.max() + 0.2, lats.max() + 0.2)) {
            throw Navigation.Refused("routing_failed", "This phone holds no routing data for all of this route")
        }
        val context = RoutingContext().apply {
            localFunction = profile.absolutePath
            // Any mode but 0 adds the voice hints; the profiles say 1, "auto",
            // which keeps this. 2 is what the server asks for.
            turnInstructionMode = 2
            setAlternativeIdx(0)
            if (allow4x4 && mode == "overland") keyValues = hashMapOf("allow_4x4" to "1")
            if (noGo.isNotEmpty()) {
                nogopoints = noGo.map { ring ->
                    OsmNogoPolygon(true).apply {
                        // BRouter's own parse of `polygons`, which the server's go through.
                        for (p in ring) addVertex(micro(p[0], 180.0), micro(p[1], 90.0))
                        nogoWeight = Double.NaN
                        calcBoundingCircle()
                    }
                }
            }
        }
        run(stops, context) ?: throw Navigation.Refused(
            if (noGo.isNotEmpty()) "closed_to_bikes" else "no_route",
            if (noGo.isNotEmpty()) {
                // As the server says it: with closed land barred, a failure is
                // nearly always that land.
                "No way there by mountain bike stays out of wilderness and national parks"
            } else {
                "No route was found between these stops"
            },
        )
    }

    private fun micro(deg: Double, offset: Double) = ((deg + offset) * 1_000_000.0 + 0.5).toInt()

    /** One search, in memory; null when BRouter found nothing or failed. */
    private fun run(coordinates: List<List<Double>>, context: RoutingContext): String? {
        val waypoints = coordinates.mapIndexed { index, point ->
            OsmNodeNamed().apply {
                name = when (index) {
                    0 -> "from"
                    coordinates.lastIndex -> "to"
                    else -> "via$index"
                }
                ilon = micro(point[0], 180.0)
                ilat = micro(point[1], 90.0)
            }
        }

        return runCatching {
            val engine = RoutingEngine(
                // No output file and no log file: the result is wanted in
                // memory. Passing a log base also switches on BRouter's own
                // verbose info logging, which is not useful here.
                null,
                null,
                data.segmentsDir,
                waypoints,
                context,
                RoutingEngine.BROUTER_ENGINEMODE_ROUTING,
            )
            engine.quite = true
            engine.doRun(TIMEOUT_MS)

            val error = engine.errorMessage
            if (error != null) {
                Log.i(TAG, "offline route not found: $error")
                return@runCatching null
            }
            val track = engine.foundTrack ?: return@runCatching null
            FormatJson(context).format(track)
        }.onFailure {
            // Includes the OOM path BRouter guards internally: an rd5 for a
            // dense area plus a long search is the one thing here that can
            // genuinely exhaust a phone.
            Log.w(TAG, "offline routing failed", it)
        }.getOrNull()
    }

    private companion object {
        const val TAG = "TracksRouting"

        /** Generous for a day's route, short enough that a search which has
         *  wandered into unconnected ways gives the map back to the user. */
        const val TIMEOUT_MS = 30_000L
    }
}
