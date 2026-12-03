// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.car

import java.net.URLDecoder

/**
 * "Navigate to …" from the car's assistant, read from the `geo:` link the
 * host hands over (docs/android-auto-plan.md, "Destinations from the
 * assistant"; Google's NF-6 and VC-1).
 *
 * The forms a host sends, from Google's car app documentation and Google
 * Maps' own intents:
 *
 * - `geo:47.6,-122.3` and `geo:47.6,-122.3?q=Home` — a point, perhaps named;
 * - `geo:0,0?q=coffee` — a search, the point unknown (0,0 means none);
 * - `geo:0,0?q=47.6,-122.3(Home)` — a point in the query, with a label;
 * - `&mode=d|b|w|l` — drive, bicycle, walk, two-wheeler;
 * - `&intent=navigation|directions|add_a_stop`.
 *
 * **Security.** The link comes from outside the app, so it is read as
 * untrusted: coordinates must be finite and on the Earth, the query and the
 * label are cut to a length a place name never needs, and control
 * characters are dropped. Nothing else in it is acted on. On the car this
 * starts a route only after the driver asked the assistant for it; the same
 * link opened on the phone ([com.tracks.app.MainActivity]) starts nothing.
 */
internal data class GeoRequest(
    /** The destination, when the link names a point. */
    val lat: Double?,
    val lng: Double?,
    /** What to search for, when it names no point; else the point's label. */
    val query: String?,
    /** Tracks' routing mode for the host's travel mode. */
    val mode: String,
    /** Add the place before the stops still ahead rather than start a new trip. */
    val addStop: Boolean,
) {
    val hasPoint: Boolean get() = lat != null && lng != null

    companion object {
        const val SCHEME = "geo"
        private const val MAX_QUERY = 200

        /** The request in [link], or null if it is not a `geo:` link with a place in it. */
        fun parse(link: String?): GeoRequest? {
            link ?: return null
            if (link.length > 4096) return null
            val colon = link.indexOf(':')
            if (colon < 0 || !link.substring(0, colon).equals(SCHEME, ignoreCase = true)) return null
            val rest = link.substring(colon + 1).removePrefix("//")
            val (path, queryString) = rest.split('?', limit = 2).let { it[0] to it.getOrNull(1).orEmpty() }
            val params = queryString.split('&').mapNotNull { pair ->
                val kv = pair.split('=', limit = 2)
                if (kv.size != 2 || kv[0].isEmpty()) null else kv[0].lowercase() to decode(kv[1])
            }.toMap()

            var point = point(path.substringBefore(';'))?.takeIf { (la, ln) -> la != 0.0 || ln != 0.0 }
            var query = clean(params["q"])
            // q=lat,lng(Label): a point after all, and its name.
            query?.let { q ->
                val m = LABELLED.matchEntire(q) ?: return@let
                point(m.groupValues[1] + "," + m.groupValues[2])?.let { p ->
                    point = p
                    query = clean(m.groupValues[3])
                }
            }
            if (point == null && query == null) return null
            return GeoRequest(
                lat = point?.first,
                lng = point?.second,
                query = query,
                mode = mode(params["mode"]),
                addStop = params["intent"] == "add_a_stop",
            )
        }

        /** The host's travel mode letter as Tracks' routing mode; driving by default. */
        fun mode(letter: String?): String = when (letter?.lowercase()) {
            "b" -> "cycling"
            "w" -> "hiking"
            // Two-wheelers ("l") take the roads cars do.
            else -> "car"
        }

        private val LABELLED = Regex("""^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*(?:\((.*)\))?\s*$""")

        private fun point(s: String): Pair<Double, Double>? {
            val parts = s.split(',')
            if (parts.size < 2) return null
            val lat = parts[0].trim().toDoubleOrNull() ?: return null
            val lng = parts[1].trim().toDoubleOrNull() ?: return null
            if (!lat.isFinite() || !lng.isFinite() || lat !in -90.0..90.0 || lng !in -180.0..180.0) return null
            return lat to lng
        }

        private fun decode(s: String): String =
            runCatching { URLDecoder.decode(s, Charsets.UTF_8) }.getOrDefault(s)

        private fun clean(s: String?): String? =
            s?.filter { !it.isISOControl() }?.trim()?.take(MAX_QUERY)?.takeIf { it.isNotEmpty() }
    }
}
