// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.core.nav

import com.tracks.core.parse.PyMath
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlin.math.max
import kotlin.math.round

/**
 * BRouter's answer → the [DirectionsDoc]: the port of the server's
 * `app/services/navigation/steps.py`, held to it by
 * `spec/fixtures/navigation.json` (`cases`).
 *
 * Everything is plain arithmetic on BRouter's JSON, which the phone's
 * vendored engine writes exactly as the server's does:
 *
 * - **Steps** come from the voice hints (`voicehints`, present when the
 *   request set `timode`), each `[geometry index, command, roundabout exit,
 *   distance, angle]`, with btools.router.VoiceHint's command codes.
 * - **Distances** are measured on the geometry, not taken from the hints,
 *   which round to the metre and leave the last leg out.
 * - **Roads** (class and surface) come from `messages`: one row per stretch
 *   of identical way tags, ending at the row's point. Names are added
 *   afterwards from the map's tiles ([StepNames]).
 * - **Times** are BRouter's own (`times`), which [RoutePace] may replace for
 *   the modes a person powers.
 * - **A roundabout's angle** is measured on the geometry ([roundaboutTurn]):
 *   BRouter's is the turning summed round the ring, which drew a straight-on
 *   exit as a left turn. Its exit number, signed by BRouter, is kept positive.
 */
object DirectionSteps {

    private val MANEUVERS = mapOf(
        1 to "straight",
        2 to "turn_left",
        3 to "turn_slight_left",
        4 to "turn_sharp_left",
        5 to "turn_right",
        6 to "turn_slight_right",
        7 to "turn_sharp_right",
        8 to "keep_left",
        9 to "keep_right",
        10 to "u_turn_left",
        11 to "u_turn_right",
        13 to "roundabout",
        14 to "roundabout",
        15 to "u_turn_left",
        17 to "off_ramp_left",
        18 to "off_ramp_right",
    )

    /** Roundabout left (14) is the one driven clockwise: left-hand traffic. */
    private const val CLOCKWISE = 14

    /** Off route (12), beeline (16) and end (100) are BRouter's states, not directions. */
    private val SKIPPED = setOf(12, 16, 100)

    /** The directions document for one BRouter answer (a FeatureCollection). */
    fun build(brouter: JsonObject, mode: String): DirectionsDoc {
        val feature = brouter["features"]!!.jsonArray[0].jsonObject
        val props = feature["properties"] as? JsonObject ?: JsonObject(emptyMap())
        val coords = feature["geometry"]!!.jsonObject["coordinates"]!!.jsonArray
            .map { c -> c.jsonArray.map { (it as JsonPrimitive).content.toDouble() } }
        val n = coords.size
        val along = Geo.along(coords)

        var times = (props["times"] as? JsonArray).orEmpty().map { num(it) ?: 0.0 }
        if (times.size != n) times = emptyList()
        val roads = roads(messages(props), coords)
        val tags = tagsPerPoint(messages(props), coords)

        val marks = mutableListOf(0 to Maneuver("depart"))
        for (hint in (props["voicehints"] as? JsonArray).orEmpty()) {
            val h = hint.jsonArray
            // int() of a JSON number truncates, as Python's does.
            val at = num(h[0])!!.toInt()
            val command = num(h[1])!!.toInt()
            val exitNumber = num(h[2])!!.toInt()
            if (command in SKIPPED || command !in MANEUVERS || at <= 0 || at >= n - 1) continue
            val roundabout = command == 13 || command == 14
            marks += at to Maneuver(
                type = MANEUVERS.getValue(command),
                exit = if (roundabout) kotlin.math.abs(exitNumber) else null,
                clockwise = if (roundabout) command == CLOCKWISE else null,
                angle = when {
                    roundabout -> roundaboutTurn(coords, tags, at)
                    h.size > 4 -> round(num(h[4])!!).toInt()
                    else -> null
                },
            )
        }
        marks += (n - 1) to Maneuver("arrive")

        val steps = marks.mapIndexed { k, (at, maneuver) ->
            val end = if (k + 1 < marks.size) marks[k + 1].first else at
            RouteStep(
                maneuver = maneuver,
                at = at,
                distanceM = PyMath.round(along[end] - along[at], 1),
                road = if (maneuver.type != "arrive") roads[at] else null,
                durationS = if (times.isNotEmpty()) PyMath.round(times[end] - times[at], 1) else null,
            )
        }

        val eles = coords.filter { it.size > 2 }.map { it[2] }
        val ascent = intOf(props["filtered ascend"])
            ?: round(PyMath.sum(eles.zipWithNext { a, b -> max(0.0, b - a) })).toInt()
        // BRouter reports only the filtered climb; the filtered descent is the
        // same climb less the net rise, exact for any filter that does not
        // depend on direction.
        val descent = if (eles.size >= 2) round(ascent - (eles.last() - eles.first())).toInt() else 0

        val totalTime = if (times.isNotEmpty()) times.last() else num(props["total-time"])
        return DirectionsDoc(
            mode = mode,
            geometry = LineGeometry(coordinates = coords),
            summary = RouteSummary(
                distanceM = if (n > 0) PyMath.round(along[n - 1], 1) else 0.0,
                durationS = totalTime?.let { PyMath.round(it, 1) },
                durationSource = "brouter",
                ascentM = ascent,
                descentM = max(0, descent),
            ),
            steps = steps,
        )
    }

    /** The tag that marks a ring's ways; see steps.py's `_RING`. */
    private val RING = setOf("roundabout", "circular")

    /** How far along each road its heading is taken; steps.py's `_APPROACH_M`. */
    private const val APPROACH_M = 20.0

    /**
     * The turn a roundabout makes, from the road in to the road out, in
     * degrees (negative is left); null when the ring cannot be told from the
     * route. The port of steps.py's `roundabout_turn`, which says why.
     */
    fun roundaboutTurn(coords: List<List<Double>>, tags: List<Map<String, String>?>, at: Int): Int? {
        val n = coords.size
        fun ring(j: Int): Boolean {
            val t = if (j in 0 until n - 1) tags[j] else null
            return t != null && t["junction"] in RING
        }
        var start = listOf(at, at + 1, at - 1).firstOrNull { ring(it) } ?: return null
        while (start > 0 && ring(start - 1)) start--
        var end = start
        while (end < n - 1 && ring(end)) end++
        if (start == 0 || end >= n - 1) return null
        var i = start
        while (i > 0 && Geo.haversineM(coords[i], coords[start]) < APPROACH_M) i--
        var k = end
        while (k < n - 1 && Geo.haversineM(coords[end], coords[k]) < APPROACH_M) k++
        val lat = coords[start][1]
        val turn = bearing(coords[end], coords[k], lat) - bearing(coords[i], coords[start], lat)
        // Python's float %, which takes the divisor's sign.
        val m = (turn + 180.0) % 360.0
        return round((if (m < 0) m + 360.0 else m) - 180.0).toInt()
    }

    private fun bearing(a: List<Double>, b: List<Double>, lat: Double): Double {
        val c = kotlin.math.cos(Geo.radians(lat))
        return Geo.degrees(kotlin.math.atan2((b[0] - a[0]) * c, b[1] - a[1]))
    }

    /** BRouter's `messages` table: a header row, then one row per stretch. */
    fun messages(props: JsonObject): List<List<String?>> =
        (props["messages"] as? JsonArray).orEmpty().map { row ->
            (row as? JsonArray).orEmpty().map { (it as? JsonPrimitive)?.takeIf { p -> p !is JsonNull }?.content }
        }

    /**
     * The way tags of the stretch leaving each geometry point, from the message
     * row whose stretch contains the segment after it. Points on one stretch
     * share one map.
     */
    fun tagsPerPoint(messages: List<List<String?>>, coords: List<List<Double>>): List<Map<String, String>?> {
        val n = coords.size
        val out = arrayOfNulls<Map<String, String>>(n)
        if (messages.size < 2 || n == 0) return out.toList()
        val header = messages[0]
        val ilng = header.indexOf("Longitude")
        val ilat = header.indexOf("Latitude")
        val itags = header.indexOf("WayTags")
        if (ilng < 0 || ilat < 0 || itags < 0) return out.toList()
        // Python's round(): half-to-even, as kotlin.math.round is.
        val keys = coords.map { round(it[0] * 1e6).toLong() to round(it[1] * 1e6).toLong() }
        var start = 0
        for (row in messages.drop(1)) {
            val key = runCatching { row[ilng]!!.trim().toLong() to row[ilat]!!.trim().toLong() }.getOrNull() ?: continue
            val end = (start + 1 until n).firstOrNull { keys[it] == key } ?: continue
            val tags = LinkedHashMap<String, String>()
            for (t in (row.getOrNull(itags) ?: "").split(WHITESPACE)) {
                val eq = t.indexOf('=')
                if (eq >= 0) tags[t.substring(0, eq)] = t.substring(eq + 1)
            }
            for (i in start until end) out[i] = tags
            start = end
        }
        // The last point leaves on nothing; anything after the last matched
        // row keeps the last stretch seen.
        for (i in start until n - 1) out[i] = if (i > 0) out[i - 1] else null
        return out.toList()
    }

    private val WHITESPACE = Regex("\\s+")

    /** The road (class and surface) leaving each geometry point. */
    private fun roads(messages: List<List<String?>>, coords: List<List<Double>>): List<Road?> {
        val made = HashMap<Map<String, String>, Road>()
        return tagsPerPoint(messages, coords).map { tags ->
            tags?.let { made.getOrPut(it) { road(it) } }
        }
    }

    private fun road(tags: Map<String, String>) = Road(
        roadClass = tags["highway"]?.ifEmpty { null } ?: if (tags["route"] == "ferry") "ferry" else null,
        surface = tags["surface"],
    )

    /** A JSON number or numeric string, as Python's float() reads it. */
    internal fun num(e: JsonElement?): Double? =
        (e as? JsonPrimitive)?.takeIf { it !is JsonNull }?.let { it.doubleOrNull ?: it.content.trim().toDoubleOrNull() }

    private fun intOf(e: JsonElement?): Int? = num(e)?.let { round(it).toInt() }
}
