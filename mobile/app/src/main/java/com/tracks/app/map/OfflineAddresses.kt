// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.map

import com.tracks.core.api.OfflineAddress
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.hypot

/**
 * Address search with no server: "123 Maple St, Fairview" against the house
 * numbers downloaded with an area.
 *
 * A port of the server's, which it must agree with or a house is found
 * online and not offline: [splitAddress] is `query_shapes.split_address`
 * (backend/app/routes/poi/query_shapes.py), and [find] is
 * `addresses.find_address` (backend/app/routes/poi/addresses.py) — the
 * mapped house, else an estimate between its neighbours on the same street,
 * same side first — and [street] is its `_the_street`, the street itself when
 * no house on it can be placed. Street words are [OfflineCorners.streetTokens],
 * as there, with directionals written one way ([OfflineCorners.matchWord]).
 */
internal object OfflineAddresses {

    data class Query(val number: String, val street: String, val locality: String?)

    /**
     * A found house, or an estimate ([approximate]) where nobody mapped it;
     * or, with [missing] (the number asked for), the street that number was
     * not found on.
     */
    data class Hit(
        val label: String,
        val lat: Double,
        val lng: Double,
        val approximate: Boolean,
        val missing: String? = null,
    )

    /** "123 Maple St, Springfield" → (123, Maple St, Springfield), or null. */
    fun splitAddress(query: String): Query? {
        val m = HOUSE_NUMBER.matchEntire(query) ?: return null
        val number = m.groupValues[1]
        val rest = m.groupValues[2]
        val comma = rest.indexOf(',')
        val street = UNIT.replace(if (comma >= 0) rest.substring(0, comma) else rest, "").trim(' ', '.')
        val locality = if (comma >= 0) rest.substring(comma + 1).trim(' ', ',').ifEmpty { null } else null
        if (street.isEmpty() || !street.any { it.isLetterOrDigit() }) return null
        return Query(number, street, locality)
    }

    /** The leading whole number: "123A" → 123, "12-14" → 12. */
    fun numberValue(number: String): Int? =
        LEADING_NUMBER.find(number)?.groupValues?.get(1)?.toIntOrNull()

    /** A house with its street's words worked out once, not on every search. */
    class Tokenised(val address: OfflineAddress) {
        val tokens: Set<String> = OfflineCorners.streetTokens(address.street).map(OfflineCorners::matchWord).toSet()
        val value: Int? = numberValue(address.number)
    }

    fun find(
        houses: List<Tokenised>,
        query: Query,
        nearLat: Double?,
        nearLng: Double?,
        limit: Int,
    ): List<Hit> {
        val kind = OfflineCorners.streetType(query.street)
        for ((tokens, place, undirected) in tries(query)) {
            val onStreet = houses.filter {
                if (undirected) it.tokens == tokens.toSet() else it.tokens.containsAll(tokens)
            }
            if (onStreet.isEmpty()) continue
            val exact = exact(onStreet, query.number, place, nearLat, nearLng, limit)
            if (exact.isNotEmpty()) return exact
            val estimated = estimated(onStreet, query.number, place, kind, nearLat, nearLng, limit)
            if (estimated.isNotEmpty()) return estimated
        }
        return emptyList()
    }

    /**
     * The street itself, when [find] placed no house on it: the number is past
     * every one mapped, or the street has none. Where it runs nearest
     * [nearLat]/[nearLng], from its houses and the corners it makes; once per
     * stretch ([STREET_SPACING_M]), so Main Street in two towns is two answers.
     *
     * As the server's `_the_street`: only a street of exactly the words asked
     * for ("12 Maple" is never Maple Grove Road), not one of another type, nor
     * one recorded in another town than the one named. The server also keeps
     * the street to the reach of a town it can find in its gazetteer; the
     * phone carries no towns, and goes by nearness alone.
     */
    fun street(
        houses: List<Tokenised>,
        corners: List<OfflineCorners.Tokenised>,
        query: Query,
        nearLat: Double?,
        nearLng: Double?,
        limit: Int,
    ): List<Hit> {
        val kind = OfflineCorners.streetType(query.street)
        for ((tokens, place, _) in tries(query)) {
            val words = tokens.toSet()
            val found = mutableListOf<Triple<String, Double, Double>>()
            houses.filter { it.tokens == words }
                .filter { place == null || it.address.city.isNullOrEmpty() || matchesPlace(it.address.city, place) }
                .forEach { found += Triple(it.address.street, it.address.lat, it.address.lng) }
            corners.filter { it.tokens.containsAll(words) }.forEach { c ->
                c.corner.names.filter { name ->
                    OfflineCorners.streetTokens(name).map(OfflineCorners::matchWord).toSet() == words
                }.forEach { found += Triple(it, c.corner.lat, c.corner.lng) }
            }
            val ofKind = found.filter { (name, _, _) ->
                val type = OfflineCorners.streetType(name)
                kind == null || type == null || type == kind
            }.sortedBy { (_, lat, lng) -> distance2(lat, lng, nearLat, nearLng) }
            val picked = mutableListOf<Triple<String, Double, Double>>()
            for (f in ofKind) {
                if (picked.any { it.first.equals(f.first, ignoreCase = true) &&
                        metres(it.second, it.third, f.second, f.third) < STREET_SPACING_M }) continue
                picked += f
                if (picked.size == limit) break
            }
            if (picked.isNotEmpty()) {
                return picked.map { (name, lat, lng) -> Hit(name, lat, lng, approximate = false, missing = query.number) }
            }
        }
        return emptyList()
    }

    /**
     * The readings of the street to try, in order: its words and the town
     * ([variants]), then, last, a directional the map left off — only a
     * street of exactly the other words, so "N Park Blvd" may be Park
     * Boulevard, never South Park Boulevard or Old Park Road (the server's
     * undirected try).
     */
    private fun tries(query: Query): List<Triple<List<String>, String?, Boolean>> {
        val tries = variants(query).map { Triple(it.first, it.second, false) }.toMutableList()
        val first = tries.firstOrNull()
        if (first != null) {
            val bare = first.first.filterNot(OfflineCorners::isDirectional)
            if (bare.isNotEmpty() && bare.size < first.first.size) tries += Triple(bare, query.locality, true)
        }
        return tries
    }

    /** "N" alone is a direction, not a street: as one it found the number
     *  on every North street. */
    private fun aStreet(tokens: List<String>) = tokens.any { !OfflineCorners.isDirectional(it) }

    /** The street's words, and with no comma, the same with up to three
     *  trailing words read as the town ("123 Maple St Springfield"). */
    private fun variants(query: Query): List<Pair<List<String>, String?>> = buildList {
        val tokens = OfflineCorners.streetTokens(query.street).map(OfflineCorners::matchWord)
        if (!aStreet(tokens)) return@buildList
        add(tokens to query.locality)
        if (query.locality == null) {
            val words = query.street.split(Regex("\\s+"))
            for (cut in 1..minOf(3, words.size - 1)) {
                val head = OfflineCorners.streetTokens(words.dropLast(cut).joinToString(" ")).map(OfflineCorners::matchWord)
                if (aStreet(head)) add(head to words.takeLast(cut).joinToString(" "))
            }
        }
    }

    private fun exact(
        onStreet: List<Tokenised>, number: String, place: String?,
        nearLat: Double?, nearLng: Double?, limit: Int,
    ): List<Hit> = onStreet
        .filter { it.address.number.equals(number, ignoreCase = true) }
        .sortedWith(compareBy<Tokenised> { !matchesPlace(it.address.city, place) }
            .thenBy { distance2(it.address.lat, it.address.lng, nearLat, nearLng) })
        .take(limit)
        .map { Hit(label(it.address.number, it.address.street, it.address.city, false), it.address.lat, it.address.lng, false) }

    private fun estimated(
        onStreet: List<Tokenised>, number: String, place: String?, kind: String?,
        nearLat: Double?, nearLng: Double?, limit: Int,
    ): List<Hit> {
        val value = numberValue(number) ?: return emptyList()
        // One street per (name, town): Maple Street in two towns is two streets.
        return onStreet.filter { it.value != null }
            .groupBy { it.address.street to it.address.city }
            .filter { (key, houses) ->
                // As the server: no estimate on the street of that name in
                // another named town, nor on a street of another type
                // (Park Lane for Park Blvd). Mapped houses are not held to either.
                val inTown = place == null || key.second.isNullOrEmpty() ||
                    houses.any { matchesPlace(it.address.city, place) }
                val type = OfflineCorners.streetType(key.first)
                inTown && (kind == null || type == null || type == kind)
            }
            .mapNotNull { (key, houses) ->
                val point = between(value, houses) ?: return@mapNotNull null
                Triple(key, point, houses.any { matchesPlace(it.address.city, place) })
            }
            .sortedWith(compareBy<Triple<Pair<String, String?>, Pair<Double, Double>, Boolean>> { !it.third }
                .thenBy { distance2(it.second.first, it.second.second, nearLat, nearLng) })
            .take(limit)
            .map { (key, point, _) -> Hit(label(number, key.first, key.second, true), point.first, point.second, true) }
    }

    /** The server's `_between`: the nearest lower and higher numbers, same
     *  side of the road first, and the point that fraction of the way along. */
    private fun between(value: Int, houses: List<Tokenised>): Pair<Double, Double>? {
        for (sameSide in listOf(true, false)) {
            val pool = houses.filter { !sameSide || it.value!! % 2 == value % 2 }
            val lo = pool.filter { it.value!! < value }.maxByOrNull { it.value!! }
            val hi = pool.filter { it.value!! > value }.minByOrNull { it.value!! }
            if (lo != null && hi != null && metres(lo.address, hi.address) <= MAX_SPAN_M) {
                val f = (value - lo.value!!).toDouble() / (hi.value!! - lo.value)
                return (lo.address.lat + (hi.address.lat - lo.address.lat) * f) to
                    (lo.address.lng + (hi.address.lng - lo.address.lng) * f)
            }
        }
        return houses.filter { abs(it.value!! - value) <= NEAR_NUMBERS }
            .minByOrNull { abs(it.value!! - value) }
            ?.let { it.address.lat to it.address.lng }
    }

    private fun matchesPlace(city: String?, place: String?): Boolean {
        if (place == null || city == null) return false
        return city.equals(place.substringBefore(',').trim(), ignoreCase = true)
    }

    fun label(number: String, street: String, city: String?, approximate: Boolean): String {
        val label = "$number $street" + (city?.let { ", $it" } ?: "")
        return if (approximate) "≈ $label" else label
    }

    private fun metres(a: OfflineAddress, b: OfflineAddress): Double = metres(a.lat, a.lng, b.lat, b.lng)

    private fun metres(lat1: Double, lng1: Double, lat2: Double, lng2: Double): Double {
        val k = cos(Math.toRadians((lat1 + lat2) / 2))
        return hypot((lat1 - lat2) * 111_320, (lng1 - lng2) * 111_320 * k)
    }

    private fun distance2(lat: Double, lng: Double, nearLat: Double?, nearLng: Double?): Double {
        if (nearLat == null || nearLng == null) return 0.0
        val dx = (lng - nearLng) * cos(Math.toRadians(nearLat))
        val dy = lat - nearLat
        return dx * dx + dy * dy
    }

    private val HOUSE_NUMBER = Regex("^\\s*(\\d{1,7}[a-zA-Z]?(?:-\\d{1,7}[a-zA-Z]?)?)\\s+(.+)$")
    private val UNIT = Regex("\\s*(?:\\b(?:apt|apartment|unit|suite|ste|flat)\\.?\\s*|#\\s*)[0-9a-z-]+\\b\\.?", RegexOption.IGNORE_CASE)
    private val LEADING_NUMBER = Regex("^\\s*(\\d{1,9})")

    /** The server's `_MAX_SPAN_M` and `_NEAR_NUMBERS`. */
    private const val MAX_SPAN_M = 3000.0
    private const val NEAR_NUMBERS = 10

    /** The server's `_STREET_SPACING_M`: one street's stretches this far apart are two answers. */
    private const val STREET_SPACING_M = 2000.0
}
