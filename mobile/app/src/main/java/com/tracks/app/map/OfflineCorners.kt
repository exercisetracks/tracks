// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.map

import com.tracks.core.api.OfflineCorner
import com.tracks.core.spec.STREET_ABBREVIATIONS
import com.tracks.core.spec.STREET_DIRECTIONS
import com.tracks.core.spec.STREET_TYPES
import kotlin.math.cos

/**
 * Street-corner search with no server: "Intersection of High St and Monroe
 * Ave" against the corners downloaded with an area.
 *
 * A port of the server's two halves, which must agree with it or a corner is
 * found online and not offline: [splitIntersection] is
 * `query_shapes.split_intersection` (backend/app/routes/poi/query_shapes.py)
 * and [streetTokens] is `streets.street_tokens` (backend/app/routes/poi/streets.py).
 * The server stores tokens; the phone is sent names and tokenises them here,
 * so the export stays the size of the names alone. The word tables are the
 * server's own, generated from spec/street_words.yaml, so both read a name
 * the same way.
 */
internal object OfflineCorners {

    /** "Maple and Broadway" → ("Maple", "Broadway"), or null when it is not two streets. */
    fun splitIntersection(query: String): Pair<String, String>? {
        val q = stripLeadIn(query)
        val lowered = q.lowercase()
        for (joiner in JOINERS) {
            val index = lowered.indexOf(joiner)
            if (index == -1) continue
            val left = q.substring(0, index).trim()
            val right = q.substring(index + joiner.length).trim()
            if (left.isNotEmpty() && right.isNotEmpty() && " and " !in right.lowercase()) return left to right
        }
        return null
    }

    /** "North Maple St." → ["north", "maple"]; "5th", "05" and "5" are all "5". */
    fun streetTokens(name: String): List<String> =
        name.lowercase().split(NOT_WORD).filter { it.isNotEmpty() && it !in STREET_TYPES }.map { word ->
            ORDINAL.matchEntire(word)?.groupValues?.get(1)
                ?: if (word.all(Char::isDigit)) word.trimStart('0').ifEmpty { "0" } else word
        }

    /**
     * The corners where a street matching [first] meets one matching
     * [second], nearest [nearLat]/[nearLng] first when there is a position.
     * Both sides must bring a real word, and not the same ones: "Main and
     * Main" is not a corner.
     */
    fun find(
        corners: List<Tokenised>,
        first: String,
        second: String,
        nearLat: Double?,
        nearLng: Double?,
        limit: Int,
    ): List<OfflineCorner> {
        val a = streetTokens(first).map(::matchWord)
        val b = streetTokens(second).map(::matchWord)
        if (a.isEmpty() || b.isEmpty() || a.toSet() == b.toSet()) return emptyList()
        val found = corners.filter { it.tokens.containsAll(a) && it.tokens.containsAll(b) }
        val ordered = if (nearLat != null && nearLng != null) {
            val k = cos(Math.toRadians(nearLat))
            found.sortedBy { val dx = (it.corner.lng - nearLng) * k; val dy = it.corner.lat - nearLat; dx * dx + dy * dy }
        } else found.sortedBy { it.corner.id }
        return ordered.take(limit).map { it.corner }
    }

    /** A street name's words as they are compared: "N Juniper Holw" → {north, juniper, hollow}. */
    fun words(name: String): Set<String> = streetTokens(name).map(::matchWord).toSet()

    /** A corner with its names' words worked out once, not on every search. */
    class Tokenised(val corner: OfflineCorner) {
        val tokens: Set<String> = corner.names.flatMap(::words).toSet()
    }

    /**
     * A street word as it is compared: a directional written out, so "N"
     * and "North" are one word ("1234 N Juniper St" is North Juniper
     * Street, as the map spells it), and a word the Census Bureau writes
     * short ("Juniper Holw", "Co Rd 30", "Mt Vernon Ave") written out too.
     * The server stores its words and so matches either spelling
     * (`streets.word_options`); the phone works out its words as it loads,
     * and writes both sides one way. North and South stay apart.
     */
    fun matchWord(word: String): String = STREET_DIRECTIONS[word] ?: STREET_ABBREVIATIONS[word] ?: word

    fun isDirectional(word: String): Boolean = word in STREET_DIRECTIONS || word in DIRECTION_WORDS

    /** The server's `streets.street_type`: the last type word, written out. */
    fun streetType(name: String): String? =
        name.lowercase().split(NOT_WORD).lastOrNull { it in STREET_TYPES }?.let { STREET_TYPES[it] }

    /** "Maple Street & North Broadway": the server's label for a corner. */
    fun label(corner: OfflineCorner): String = corner.names.take(3).joinToString(" & ")

    private fun stripLeadIn(q: String): String {
        val stripped = q.trim()
        val lowered = stripped.lowercase()
        for (lead in LEAD_INS) {
            if (lowered.startsWith("$lead ")) return stripped.substring(lead.length).trim()
        }
        return stripped
    }

    private val JOINERS = listOf(" and ", " & ", " at ", " / ", " x ", " cross ", " meets ", " meet ")

    private val LEAD_INS = listOf(
        "the intersection of", "intersection of", "intersection",
        "the corner of", "corner of", "the junction of", "junction of",
        "crossing of", "where",
    ).sortedByDescending { it.length }

    private val DIRECTION_WORDS = STREET_DIRECTIONS.values.toSet()

    private val NOT_WORD = Regex("[^a-z0-9]+")
    private val ORDINAL = Regex("(\\d+)(st|nd|rd|th)")
}
