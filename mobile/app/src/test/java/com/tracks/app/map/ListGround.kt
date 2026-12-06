// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.map

/**
 * Ground held in lists, read as a search pack is read: a street by its
 * words, as the server works them out when it builds one, and a block by
 * the range on either side. For the address and corner logic's tests;
 * [OfflineSearchTest] reads a pack the server built.
 */
internal class ListGround(
    private val houses: List<OfflineAddress> = emptyList(),
    private val corners: List<OfflineCorner> = emptyList(),
    private val blocks: List<OfflineRange> = emptyList(),
) : OfflineGround {

    private fun named(street: String, words: Set<String>, exactly: Boolean): Boolean {
        val own = OfflineCorners.words(street)
        return if (exactly) own == words else own.containsAll(words)
    }

    override fun houses(words: Set<String>, exactly: Boolean) = houses.filter { named(it.street, words, exactly) }

    override fun corners(words: Set<String>) =
        corners.filter { c -> c.names.flatMap(OfflineCorners::words).toSet().containsAll(words) }

    override fun blocks(words: Set<String>, exactly: Boolean, value: Int?, nearLat: Double?, nearLng: Double?, limit: Int) =
        blocks.filter { b -> named(b.street, words, exactly) && (value == null || holds(b, value)) }.take(limit)

    private fun holds(b: OfflineRange, value: Int) = listOf(b.leftFrom to b.leftTo, b.rightFrom to b.rightTo)
        .any { (first, last) -> first != null && last != null && value in minOf(first, last)..maxOf(first, last) }
}
