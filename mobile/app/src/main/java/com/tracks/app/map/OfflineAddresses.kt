// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.map

import com.tracks.core.api.OfflineAddress
import com.tracks.core.api.OfflineRange
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.roundToLong

/**
 * Address search with no server: "123 Maple St, Fairview" against the house
 * numbers downloaded with an area and, in the United States, the Census
 * Bureau's blocks ([OfflineRanges]).
 *
 * A port of the server's, which it must agree with or a house is found
 * online and not offline: [splitAddress] is `query_shapes.split_address`
 * (backend/app/routes/poi/query_shapes.py), and [find] is
 * `addresses.find_address` (backend/app/routes/poi/addresses.py). Each
 * reading of the street is answered from the mapped houses, an estimate
 * between neighbours on the same street (same side first), and the block
 * whose range holds the number; one answer per stretch of a street, the best
 * it has in that order ([best]). [street] is its `_the_street`, the street
 * itself when no house on it can be placed. Street words are
 * [OfflineCorners.words], as there, written one way.
 *
 * The server also holds a block's answer to the town a query names, when its
 * gazetteer knows the town, and to a postcode by the block's ZIP codes. The
 * phone carries neither towns nor ZIP codes, so a block's answer is never
 * the place named: it comes after those that are, nearest first.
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

    /**
     * The Census Bureau's blocks ([OfflineRanges]; a list in tests): those
     * of a street whose words include all of [words] (with [exactly], a
     * street of those words and no others), whose range holds [value] when
     * there is one; nearest [nearLat]/[nearLng] first, [limit] at most.
     */
    fun interface Blocks {
        fun of(
            words: Set<String>,
            exactly: Boolean,
            value: Int?,
            nearLat: Double?,
            nearLng: Double?,
            limit: Int,
        ): List<OfflineRange>
    }

    /** Ground with no blocks: outside the United States, or none downloaded. */
    val NO_BLOCKS = Blocks { _, _, _, _, _, _ -> emptyList() }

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
        val tokens: Set<String> = OfflineCorners.words(address.street)
        val value: Int? = numberValue(address.number)
    }

    /**
     * The house on each street of that name, mapped or placed, nearest
     * [nearLat]/[nearLng] after those in the town named; the first reading
     * of the street ([tries]) that places it anywhere.
     */
    fun find(
        houses: List<Tokenised>,
        blocks: Blocks,
        query: Query,
        nearLat: Double?,
        nearLng: Double?,
        limit: Int,
    ): List<Hit> {
        val kind = OfflineCorners.streetType(query.street)
        for ((tokens, place, undirected) in tries(query)) {
            val words = tokens.toSet()
            val onStreet = houses.filter { if (undirected) it.tokens == words else it.tokens.containsAll(words) }
            val answers = exact(onStreet, query.number, place, nearLat, nearLng, limit) +
                estimated(onStreet, query.number, place, kind, nearLat, nearLng, limit) +
                ranged(blocks, words, undirected, query.number, kind, nearLat, nearLng)
            if (answers.isNotEmpty()) return best(answers, nearLat, nearLng, limit)
        }
        return emptyList()
    }

    /**
     * The street itself, when [find] placed no house on it: the number is past
     * every one mapped, or the street has none. Where it runs nearest
     * [nearLat]/[nearLng], from its houses, the corners it makes and its
     * blocks' middles; once per stretch ([STREET_SPACING_M]), so Main Street
     * in two towns is two answers, and once however each source spells it
     * ("Alder Court" on the map is "Alder Ct" in the ranges).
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
        blocks: Blocks,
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
            // A corner holds the words of every street meeting there, so the
            // street of exactly these words is picked out of its names.
            corners.filter { it.tokens.containsAll(words) }.forEach { c ->
                c.corner.names.filter { OfflineCorners.words(it) == words }
                    .forEach { found += Triple(it, c.corner.lat, c.corner.lng) }
            }
            // Where few of a street's houses or corners are mapped, as in much
            // of the United States, its blocks still say where it runs.
            blocks.of(words, exactly = true, value = null, nearLat, nearLng, BLOCKS_READ)
                .forEach { found += Triple(it.street, it.lat, it.lng) }
            val ofKind = found.filter { (name, _, _) ->
                val type = OfflineCorners.streetType(name)
                kind == null || type == null || type == kind
            }.sortedBy { (_, lat, lng) -> distance2(lat, lng, nearLat, nearLng) }
            val keys = HashMap<String, StreetKey>()
            val picked = mutableListOf<Triple<String, Double, Double>>()
            for (f in ofKind) {
                val key = keys.getOrPut(f.first) { streetKey(f.first) }
                if (picked.any { keys.getValue(it.first) == key &&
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

    /** The server's `streets.street_key`: one street however it is written. */
    data class StreetKey(val words: List<String>, val type: String?)

    fun streetKey(name: String): StreetKey =
        StreetKey(OfflineCorners.streetTokens(name).map(OfflineCorners::matchWord).sorted(), OfflineCorners.streetType(name))

    /**
     * How far along its block number [value] falls (0 at the line's first
     * point, 1 at its last), or null when neither side's range holds it: the
     * server's `_on_block`. The first number is the one at the line's first
     * point, and may be the larger: 410 on a block numbered 418 down to 406
     * is two thirds along. A side numbered odd or even holds only numbers of
     * its parity: 150 on a block numbered 101–199 odd and 100–198 even is on
     * the even side.
     */
    fun onBlock(value: Int, block: OfflineRange): Double? {
        val sides = listOf(
            Triple(block.leftFrom, block.leftTo, block.leftParity),
            Triple(block.rightFrom, block.rightTo, block.rightParity),
        )
        for ((first, last, parity) in sides) {
            if (first == null || last == null || value < minOf(first, last) || value > maxOf(first, last)) continue
            if ((parity == "O" && value % 2 == 0) || (parity == "E" && value % 2 != 0)) continue
            return if (first == last) 0.5 else (value - first).toDouble() / (last - first)
        }
        return null
    }

    /**
     * An encoded polyline (Google's format, at five decimal places) as
     * (lng, lat) points, or null when it is not one: the server's
     * `address_ranges.decode_line`.
     */
    fun decodeLine(line: String): List<Pair<Double, Double>>? {
        val points = mutableListOf<Pair<Double, Double>>()
        var i = 0
        var lat = 0L
        var lng = 0L
        while (i < line.length) {
            for (which in 0..1) {
                var shift = 0
                var result = 0L
                while (true) {
                    if (i >= line.length || shift > 60) return null
                    val byte = line[i++].code - 63
                    if (byte !in 0..63) return null
                    result = result or ((byte and 0x1F).toLong() shl shift)
                    shift += 5
                    if (byte < 0x20) break
                }
                val delta = if (result and 1L != 0L) (result shr 1).inv() else result shr 1
                if (which == 0) lat += delta else lng += delta
            }
            points += (lng / 1e5) to (lat / 1e5)
        }
        return points.ifEmpty { null }
    }

    /**
     * The point [fraction] (0 to 1) of the way along a line of (lng, lat)
     * points, by length: the server's `address_ranges.along`.
     */
    fun along(points: List<Pair<Double, Double>>, fraction: Double): Pair<Double, Double> {
        val lengths = points.zipWithNext(::flatMetres)
        var goal = lengths.sum() * fraction.coerceIn(0.0, 1.0)
        for ((i, length) in lengths.withIndex()) {
            if (goal <= length && length > 0) {
                val a = points[i]
                val b = points[i + 1]
                val t = goal / length
                return (a.first + (b.first - a.first) * t) to (a.second + (b.second - a.second) * t)
            }
            goal -= length
        }
        return points.last()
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

    /** An answer, and what [best] weighs it by. */
    private class Answer(val hit: Hit, val quality: Int, val inPlace: Boolean, street: String, val city: String?) {
        // Worked out once: best() compares every pair, and a common street
        // name brings a block in every town.
        val key = streetKey(street)
    }

    /**
     * One answer per house: of those on one stretch of a street, the best (a
     * mapped house over an estimate beside it, an estimate between mapped
     * houses over the block's range: on real data the estimate landed nearer
     * the house, docs/search.md). Mapped houses are never dropped for each
     * other: [exact] has already made one of a block of flats, and two kept
     * are two houses. Then the town named first, and the nearest.
     */
    private fun best(answers: List<Answer>, nearLat: Double?, nearLng: Double?, limit: Int): List<Hit> {
        val kept = mutableListOf<Answer>()
        for (a in answers.sortedBy { it.quality }) {
            if (kept.any { k -> !(k.quality == EXACT && a.quality == EXACT) && sameStretch(k, a) }) continue
            kept += a
        }
        return kept.sortedWith(compareBy<Answer> { !it.inPlace }.thenBy { distance2(it.hit.lat, it.hit.lng, nearLat, nearLng) })
            .take(limit)
            .map { it.hit }
    }

    /** One house: the same street however each source spells it, not
     *  recorded in two towns, and within a stretch of each other. */
    private fun sameStretch(a: Answer, b: Answer): Boolean =
        a.key == b.key &&
            (a.city.isNullOrEmpty() || b.city.isNullOrEmpty() || a.city.equals(b.city, ignoreCase = true)) &&
            metres(a.hit.lat, a.hit.lng, b.hit.lat, b.hit.lng) < STREET_SPACING_M

    private fun exact(
        onStreet: List<Tokenised>, number: String, place: String?,
        nearLat: Double?, nearLng: Double?, limit: Int,
    ): List<Answer> {
        val found = onStreet.map { it.address }
            .filter { it.number.equals(number, ignoreCase = true) }
            .sortedWith(compareBy<OfflineAddress> { !matchesPlace(it.city, place) }
                .thenBy { distance2(it.lat, it.lng, nearLat, nearLng) })
        // A block of flats mapped as a point per entrance, or a building both
        // as its outline and as a point: one answer, not five of the same.
        val kept = mutableListOf<OfflineAddress>()
        for (a in found) {
            if (kept.none { it.street == a.street && it.city == a.city && metres(it.lat, it.lng, a.lat, a.lng) < SAME_HOUSE_M }) {
                kept += a
            }
        }
        return kept.take(limit).map { a ->
            Answer(Hit(label(a.number, a.street, a.city, false), a.lat, a.lng, false),
                EXACT, matchesPlace(a.city, place), a.street, a.city)
        }
    }

    private fun estimated(
        onStreet: List<Tokenised>, number: String, place: String?, kind: String?,
        nearLat: Double?, nearLng: Double?, limit: Int,
    ): List<Answer> {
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
                val (lat, lng) = between(value, houses) ?: return@mapNotNull null
                Answer(Hit(label(number, key.first, key.second, true), lat, lng, true),
                    ESTIMATED, houses.any { matchesPlace(it.address.city, place) }, key.first, key.second)
            }
            .sortedWith(compareBy<Answer> { !it.inPlace }.thenBy { distance2(it.hit.lat, it.hit.lng, nearLat, nearLng) })
            .take(limit)
    }

    /**
     * The number placed along the block whose range holds it ([onBlock]), as
     * the server's `_ranged`. A street of another type is another street, as
     * for an estimate. A block whose line will not decode is passed over.
     */
    private fun ranged(
        blocks: Blocks, words: Set<String>, exactly: Boolean, number: String, kind: String?,
        nearLat: Double?, nearLng: Double?,
    ): List<Answer> {
        val value = numberValue(number) ?: return emptyList()
        // The nearest: Main Street's 100 block is in every town of a state,
        // more than are read.
        return blocks.of(words, exactly, value, nearLat, nearLng, BLOCKS_READ).mapNotNull { b ->
            val fraction = onBlock(value, b) ?: return@mapNotNull null
            val type = OfflineCorners.streetType(b.street)
            if (kind != null && type != null && type != kind) return@mapNotNull null
            val line = decodeLine(b.line) ?: return@mapNotNull null
            val (lng, lat) = along(line, fraction)
            Answer(Hit(label(number, b.street, null, true), round6(lat), round6(lng), true),
                RANGED, false, b.street, null)
        }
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

    /** The server's `address_ranges._metres`, for a point along a block:
     *  flat earth, which a block a few hundred metres long allows. */
    private fun flatMetres(a: Pair<Double, Double>, b: Pair<Double, Double>): Double {
        val mid = Math.toRadians((a.second + b.second) / 2)
        return hypot((b.first - a.first) * cos(mid) * 111_320, (b.second - a.second) * 110_540)
    }

    private fun distance2(lat: Double, lng: Double, nearLat: Double?, nearLng: Double?): Double {
        if (nearLat == null || nearLng == null) return 0.0
        val dx = (lng - nearLng) * cos(Math.toRadians(nearLat))
        val dy = lat - nearLat
        return dx * dx + dy * dy
    }

    /** Six decimal places, as the server rounds a point placed along a block. */
    private fun round6(x: Double): Double = (x * 1e6).roundToLong() / 1e6

    private val HOUSE_NUMBER = Regex("^\\s*(\\d{1,7}[a-zA-Z]?(?:-\\d{1,7}[a-zA-Z]?)?)\\s+(.+)$")
    private val UNIT = Regex("\\s*(?:\\b(?:apt|apartment|unit|suite|ste|flat)\\.?\\s*|#\\s*)[0-9a-z-]+\\b\\.?", RegexOption.IGNORE_CASE)
    private val LEADING_NUMBER = Regex("^\\s*(\\d{1,9})")

    /** How good an answer is, best first: the server's `_EXACT`, `_ESTIMATED`, `_RANGED`. */
    private const val EXACT = 0
    private const val ESTIMATED = 1
    private const val RANGED = 2

    /** The server's `_MAX_SPAN_M` and `_NEAR_NUMBERS`. */
    private const val MAX_SPAN_M = 3000.0
    private const val NEAR_NUMBERS = 10

    /** The server's `_SAME_HOUSE_M`: one number on one street, this close, is one house. */
    private const val SAME_HOUSE_M = 150.0

    /** The server's `_STREET_SPACING_M`: one street's stretches this far apart are two answers. */
    private const val STREET_SPACING_M = 2000.0

    /** Blocks read for one reading of a street, as the server's LIMIT 200. */
    private const val BLOCKS_READ = 200
}
