// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.map

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.util.Log
import com.tracks.core.api.DEM_TILE_PX
import com.tracks.core.api.TracksClient
import com.tracks.core.api.bilinearElevation
import com.tracks.core.api.terrariumElevation
import com.tracks.core.api.webMercatorTile
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File
import kotlin.math.floor

/**
 * Point elevation on the phone — the same DEM the server itself samples
 * from, one 512×512 Terrarium tile at a time.
 *
 * ## Where the tiles come from
 *
 * A saved area's terrain is already on the phone: the `dem` layer of its map
 * packs, the very tiles MapLibre drapes in 3D. Those are read first, and they
 * are what makes elevation work with no signal. Ground outside every saved
 * area is asked of the server, tile by tile, and kept in memory only.
 *
 * This once kept every tile it fetched in a folder of its own (`files/dem`),
 * from before packs, when a region's terrain sat in MapLibre's offline
 * database where nothing could read a height back out. With packs that copy
 * only duplicated them, grew without bound, and was counted nowhere, so it
 * went: the phone holds the server's map data as packs and nothing else.
 * [forgetOldCache] removes what earlier versions left.
 *
 * ## Zoom
 *
 * Tries z12 down to z8 for a point, coarsening exactly the way the server's
 * own `elevation_sampler.py` does when a finer tile is not held — the DEM
 * archive's regional detail runs z8-z12; nothing here promises worldwide z12.
 */
class OfflineDem(
    /** Saved map packs, read first: a saved area's terrain is already in them. */
    private val packs: () -> com.tracks.app.map.packs.PackStore? = { null },
) {

    /**
     * Elevation in metres at one point, or null if no held or fetchable tile
     * covers it at any zoom this sampler tries.
     */
    suspend fun elevation(client: TracksClient, lat: Double, lng: Double): Double? {
        for (zoom in MAX_ZOOM downTo MIN_ZOOM) {
            val (fx, fy) = webMercatorTile(lng, lat, zoom)
            val tx = floor(fx).toInt()
            val ty = floor(fy).toInt()
            val bitmap = tile(client, zoom, tx, ty) ?: continue
            val value = bilinearElevation(
                at = { x, y -> elevationAt(bitmap, x, y) },
                px = (fx - tx) * DEM_TILE_PX,
                py = (fy - ty) * DEM_TILE_PX,
                size = DEM_TILE_PX,
            )
            if (value != null) return value
        }
        return null
    }

    /** As [elevation], for every `(lat, lng)` along a route — for its profile. */
    suspend fun elevations(client: TracksClient, points: List<Pair<Double, Double>>): List<Double?> =
        points.map { (lat, lng) -> elevation(client, lat, lng) }

    /** The decoded tile at `zoom/x/y`: decoded already, in a saved pack, or fetched now. */
    private suspend fun tile(client: TracksClient, zoom: Int, x: Int, y: Int): Bitmap? {
        val key = "$zoom/$x/$y"
        synchronized(decoded) { decoded[key] }?.let { return it }
        return loadTile(client, zoom, x, y)?.also { synchronized(decoded) { decoded[key] = it } }
    }

    /**
     * Tiles already decoded, newest last. A track's profile samples hundreds of
     * points that mostly share a handful of tiles; decoding the same tile from
     * disk for every one of them is what made a profile slow to build.
     */
    private val decoded = object : LinkedHashMap<String, Bitmap>(16, 0.75f, true) {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, Bitmap>) = size > DECODED_TILES
    }

    private suspend fun loadTile(client: TracksClient, zoom: Int, x: Int, y: Int): Bitmap? {
        val bytes = withContext(Dispatchers.IO) { runCatching { packs()?.tile("master_dem", zoom, x, y) }.getOrNull() }
            ?: runCatching { client.demTile(zoom, x, y) }
                .onFailure { Log.w(TAG, "DEM tile $zoom fetch failed", it) }
                .getOrNull()
            ?: return null

        return withContext(Dispatchers.Default) {
            runCatching { BitmapFactory.decodeByteArray(bytes, 0, bytes.size) }.getOrNull()
        }
    }

    /** One pixel's elevation, or null for the DEM's own "no data" sentinel — see [terrariumElevation]. */
    private fun elevationAt(bitmap: Bitmap, x: Int, y: Int): Double? {
        val pixel = bitmap.getPixel(x, y)
        val r = (pixel shr 16) and 0xFF
        val g = (pixel shr 8) and 0xFF
        val b = pixel and 0xFF
        return terrariumElevation(r, g, b).takeIf { it >= NO_DATA_FLOOR }
    }

    companion object {
        private const val TAG = "TracksOfflineDem"
        private const val MAX_ZOOM = 12
        /** About 1 MB each decoded; a dozen covers any one track. */
        private const val DECODED_TILES = 12
        private const val MIN_ZOOM = 8

        /** Same floor `elevation_sampler.py` applies: below this is void, not ground. */
        private const val NO_DATA_FLOOR = -500.0

        /** The tile folder earlier versions kept (see the class doc); gone once deleted. */
        fun forgetOldCache(context: Context) {
            File(context.applicationContext.filesDir, "dem").deleteRecursively()
        }
    }
}
