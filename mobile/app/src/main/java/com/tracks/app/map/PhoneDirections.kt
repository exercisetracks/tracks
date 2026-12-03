// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.map

import android.util.Log
import com.tracks.app.map.packs.PackStore
import com.tracks.core.api.TracksClient
import com.tracks.core.nav.ClosedAreas
import com.tracks.core.nav.DirectionsDoc
import com.tracks.core.nav.Navigation
import com.tracks.core.nav.OfflineDirections
import com.tracks.core.nav.PaceModel
import com.tracks.core.nav.RoutePace
import com.tracks.core.nav.StepNames
import com.tracks.core.nav.VectorTile
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File

/**
 * Directions on the phone: the same document the server's
 * `POST /maps/route/directions` gives, made here when the phone holds the
 * data (docs/navigation-plan.md, "One contract, two producers").
 *
 * **The phone first, whenever it can.** As route drawing does
 * ([com.tracks.app.ui.map.MapToolsViewModel]): asking the server first
 * would make a trip with one weak bar wait out a timeout before using what
 * is already on disk, which is the case this exists for. Both run the same
 * engine, profiles and segments, and build, price and name the answer with
 * code held to the same goldens, so the answer does not depend on which made
 * it. The server is asked when the phone lacks something: a stop outside the
 * areas downloaded to it, a mode's profile, a segment, or (for MTB) the
 * public lands that keep the route out of wilderness.
 *
 * The person's pace model comes from the server ([TracksClient.routePace]),
 * built from their activities there, and is kept in [paceFile] for the
 * routes made with no signal. A phone that has never fetched it prices hikes
 * with Tobler and keeps BRouter's times for bikes, as the server does for
 * someone without enough activities.
 */
class PhoneDirections(
    private val packs: PackStore,
    private val routingData: OfflineRoutingData,
    private val router: OfflineRouter,
    private val client: () -> TracksClient?,
    private val paceFile: File,
) {

    /** A route, and whether the phone made it (the summary says so). */
    data class Answer(val doc: DirectionsDoc, val onPhone: Boolean)

    /**
     * Directions between [stops] (`[lng, lat]`) for [mode]. Throws
     * [Navigation.Refused] with the server's codes, so the caller words
     * every refusal one way.
     */
    suspend fun route(stops: List<List<Double>>, mode: String, allow4x4: Boolean = false): Answer {
        // The server's limits first, with every point "covered": whether a
        // stop is inside an area is the phone's question only when the phone
        // routes; the server knows its own areas, which may be more.
        Navigation.check(stops, mode) { _, _ -> true }
        val reason = whyNotOnPhone(stops, mode)
        if (reason == null) {
            return Answer(onPhone(stops, mode, allow4x4), onPhone = true)
        }
        val api = client() ?: throw reason
        val doc = try {
            api.directions(stops, mode, allow4x4)
        } catch (r: Navigation.Refused) {
            throw r
        } catch (e: Exception) {
            if (e is kotlinx.coroutines.CancellationException) throw e
            Log.i(TAG, "directions from the server failed", e)
            // Not the network's message: what would let the phone do it.
            throw reason
        }
        refreshPaceSoon(api)
        return Answer(doc, onPhone = false)
    }

    /** Why the phone cannot route this itself, or null when it can. */
    private fun whyNotOnPhone(stops: List<List<Double>>, mode: String): Navigation.Refused? {
        val areas = packs.state.value.areas
        val inside = stops.all { (lng, lat) ->
            areas.any { a -> lng in a.bbox[0]..a.bbox[2] && lat in a.bbox[1]..a.bbox[3] }
        }
        if (!inside) {
            return Navigation.Refused("outside_areas",
                "Offline, directions are only available inside areas downloaded to this phone")
        }
        val lngs = stops.map { it[0] }
        val lats = stops.map { it[1] }
        if (routingData.profileFor(mode) == null ||
            !routingData.holdsSegments(lngs.min() - 0.2, lats.min() - 0.2, lngs.max() + 0.2, lats.max() + 0.2)
        ) {
            return Navigation.Refused("routing_failed",
                "Offline directions need this area's routing data, which downloads with it when online")
        }
        if (mode == "mtb") {
            // Only the stops' own box must be known: the corridor past it
            // often leaves the downloaded areas, and land there is unknown to
            // the server's areas too.
            val (x0, y0) = StepNames.tileOf(lngs.min(), lats.max(), ClosedAreas.ZOOM)
            val (x1, y1) = StepNames.tileOf(lngs.max(), lats.min(), ClosedAreas.ZOOM)
            val known = (x0..x1).all { x -> (y0..y1).all { y -> packs.holds("publiclands", ClosedAreas.ZOOM, x, y) } }
            if (!known) {
                return Navigation.Refused("routing_failed",
                    "Offline mountain bike directions need this area's public lands, to keep out of wilderness")
            }
        }
        return null
    }

    private suspend fun onPhone(stops: List<List<Double>>, mode: String, allow4x4: Boolean): DirectionsDoc =
        withContext(Dispatchers.IO) {
            val noGo = if (mode == "mtb") {
                val areas = closedAreas(stops)
                ClosedAreas.wildernessHolding(stops, areas)?.let { held ->
                    throw Navigation.Refused("closed_to_bikes",
                        "Bikes are not allowed in ${held.name ?: "designated wilderness"}")
                }
                ClosedAreas.noGoRings(stops, areas)
            } else {
                emptyList()
            }
            val text = router.directions(stops, mode, allow4x4, noGo)
            OfflineDirections.assemble(text, mode, paceModel(mode), linesNear()) { what, e ->
                Log.w(TAG, "$what an offline route failed", e)
            }
        }

    private fun closedAreas(stops: List<List<Double>>): List<ClosedAreas.Area> {
        val lngs = stops.map { it[0] }
        val lats = stops.map { it[1] }
        val layers = ClosedAreas.tilesFor(lngs.min(), lats.min(), lngs.max(), lats.max()).mapNotNull { (x, y) ->
            val bytes = packs.tile("master_publiclands", ClosedAreas.ZOOM, x, y) ?: return@mapNotNull null
            val layer = runCatching { VectorTile.layer(bytes, ClosedAreas.LAYER) }.getOrNull() ?: return@mapNotNull null
            ClosedAreas.TileLayer(ClosedAreas.ZOOM, x, y, layer)
        }
        return ClosedAreas.fromLayers(layers)
    }

    /**
     * The road and trail lines near a point, from the packs' z14 tiles: the
     * basemap's `roads` and the overlay's `trails`, as the server reads its
     * masters (app.services.navigation.names). Each tile read once per route.
     */
    private fun linesNear(): (Double, Double) -> List<StepNames.Line> {
        val cache = HashMap<Pair<Int, Int>, List<Pair<StepNames.Line, DoubleArray>>>()
        return { lng, lat ->
            val (x, y) = StepNames.tileOf(lng, lat, StepNames.NAME_ZOOM)
            val lines = cache.getOrPut(x to y) {
                val z = StepNames.NAME_ZOOM
                listOf("basemap" to "roads", "master_overlay" to "trails").flatMap { (set, layer) ->
                    val bytes = packs.tile(set, z, x, y) ?: return@flatMap emptyList()
                    runCatching { VectorTile.lines(bytes, layer, z, x, y) }.getOrDefault(emptyList())
                }
            }
            lines.filter { (_, box) -> StepNames.near(box, lng, lat) }.map { it.first }
        }
    }

    /**
     * A saved track's expected time, priced from its height profile for its
     * sport ([RoutePace.trackTime]), as the server prices it for the web.
     */
    fun trackTime(sport: String?, profile: com.tracks.core.api.CourseProfile?): RoutePace.TrackTime? {
        val points = profile?.points.orEmpty().map { it.distanceKm * 1000 to it.elevationMetres }
        return RoutePace.trackTime(sport, points, ::paceModel)
    }

    // ── The pace model ──────────────────────────────────────────────────────

    @Volatile private var models: Map<String, PaceModel?>? = null
    @Volatile private var fetchedAt = 0L

    private fun paceModel(mode: String): PaceModel? {
        if (mode !in RoutePace.PERSONAL_MODES) return null
        val held = models ?: readPace().also { models = it }
        // Never fetched: the server's answer for someone without activities.
        if (held == null) return if (mode == "hiking") RoutePace.TOBLER else null
        return held[mode]
    }

    /**
     * Fetch the pace model again when the one held is older than [PACE_TTL_MS].
     * Called after the server answered, so it is reachable; the next offline
     * route uses it.
     */
    suspend fun refreshPaceSoon(api: TracksClient? = client()) {
        if (api == null || System.currentTimeMillis() - lastFetch() < PACE_TTL_MS) return
        runCatching { api.routePace() }
            .onSuccess { fresh ->
                models = fresh
                fetchedAt = System.currentTimeMillis()
                withContext(Dispatchers.IO) {
                    runCatching {
                        paceFile.parentFile?.mkdirs()
                        val tmp = File(paceFile.path + ".part")
                        tmp.writeText(OfflineDirections.encodePace(fresh))
                        tmp.renameTo(paceFile)
                    }
                }
            }
            .onFailure { if (it is kotlinx.coroutines.CancellationException) throw it }
    }

    private fun lastFetch(): Long = fetchedAt.takeIf { it > 0 } ?: paceFile.lastModified()

    private fun readPace(): Map<String, PaceModel?>? = runCatching {
        if (!paceFile.isFile) null else OfflineDirections.decodePace(paceFile.readText())
    }.getOrNull()

    private companion object {
        const val TAG = "TracksDirections"
        const val PACE_TTL_MS = 6 * 60 * 60 * 1000L
    }
}
