// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.map

import kotlin.math.ceil

/**
 * A box cut into equal pieces small enough for the server's offline exports.
 *
 * `/maps/poi/offline` and `/maps/route/offline/manifest` refuse a box over 3°
 * on a side, which bounds what one request holds in memory on the server. A
 * downloaded area can be a whole state, so the phone asks for it in pieces
 * rather than the server lifting the cap. A little under 3° so floating-point
 * error at a piece's edges can never tip one over. Pieces share their edges,
 * and a point on one comes back from both; callers merge by id or by file.
 *
 * West past east (across the antimeridian) is left whole: the server refuses
 * it, as it always has, and nothing downloaded today spans it.
 */
internal fun offlineChunks(
    west: Double,
    south: Double,
    east: Double,
    north: Double,
    maxDegrees: Double = OFFLINE_CHUNK_DEGREES,
): List<List<Double>> {
    if (east < west || north < south) return listOf(listOf(west, south, east, north))
    val cols = ceil((east - west) / maxDegrees).toInt().coerceAtLeast(1)
    val rows = ceil((north - south) / maxDegrees).toInt().coerceAtLeast(1)
    val dx = (east - west) / cols
    val dy = (north - south) / rows
    return (0 until rows).flatMap { r ->
        (0 until cols).map { c ->
            listOf(
                west + c * dx,
                south + r * dy,
                if (c == cols - 1) east else west + (c + 1) * dx,
                if (r == rows - 1) north else south + (r + 1) * dy,
            )
        }
    }
}

internal const val OFFLINE_CHUNK_DEGREES = 2.9
