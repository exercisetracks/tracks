// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.core.nav

/**
 * Land closed to mountain bikes, for the phone's offline MTB routes: the
 * phone's half of app.services.navigation.closed_areas, whose docstring has
 * the reasons (wilderness closed by law; national parks closed whole, roads
 * included; a stop in wilderness refused, a stop in a park allowed).
 *
 * The server reads the parcel files; the phone has none, only the public
 * lands tiles of its packs (`master_publiclands`, layer `landuse`), which
 * carry the same classification (`cat`, `land_type`). So:
 *
 * - **Tiles at z12**, the source's deepest. Every part is in them however
 *   small (small parts start at z11), and tippecanoe's simplification there,
 *   10 of 4096 units, is about 17 m: the server's 20 m, near enough.
 * - **Each tile's piece is a polygon of its own.** Pieces overlap by the
 *   tile buffer, which as a no-go is harmless. But BRouter drops only the
 *   piece that holds a stop, and leaving a park from a visitor centre would
 *   then cross its neighbours; so a park holding a stop is dropped whole, by
 *   name, here, as the server's single polygon is dropped by BRouter.
 * - **The corridor is narrower than the server's** (0.1° against 0.3°):
 *   every z12 tile in it is read and decoded, about a hundred for a day's
 *   ride, and every piece is checked against every way BRouter looks at.
 *   A detour round a wilderness wider than that is a different ride.
 * - **`bicycle=yes` parcels are not exempt**, unlike the server's: the tiles
 *   do not carry the tag. Such a parcel is rare, and a route kept out of it
 *   is longer, never illegal.
 */
object ClosedAreas {

    const val ZOOM = 12
    const val LAYER = "landuse"
    const val CORRIDOR_DEG = 0.1

    /** One named area's pieces, as outer rings of `[lng, lat]` (unclosed). */
    class Area(val kind: String, val name: String?, val rings: List<List<DoubleArray>>)

    /** The z12 tiles (x, y) to read for a route between stops in this box. */
    fun tilesFor(west: Double, south: Double, east: Double, north: Double): List<Pair<Int, Int>> {
        val (x0, y0) = StepNames.tileOf(west - CORRIDOR_DEG, north + CORRIDOR_DEG, ZOOM)
        val (x1, y1) = StepNames.tileOf(east + CORRIDOR_DEG, south - CORRIDOR_DEG, ZOOM)
        val out = mutableListOf<Pair<Int, Int>>()
        for (x in x0..x1) for (y in y0..y1) out += x to y
        return out
    }

    /** Why a public-lands feature is closed to bikes, or null: the server's `closed_kind`. */
    fun kindOf(properties: Map<String, Any?>): String? = when {
        properties["cat"] == "wilderness" -> "wilderness"
        properties["cat"] == "park" && properties["land_type"] == "National Park" -> "national_park"
        else -> null
    }

    /**
     * The closed areas in some tiles' `landuse` layers. Pieces of one area (kind and name) across tiles are
     * gathered into one [Area].
     */
    fun fromLayers(tiles: List<TileLayer>): List<Area> {
        val byArea = LinkedHashMap<Pair<String, String?>, MutableList<List<DoubleArray>>>()
        for (t in tiles) {
            for (f in t.layer.features) {
                if (f.type != VectorTile.POLYGON) continue
                val kind = kindOf(f.properties) ?: continue
                val name = (f.properties["name"] as? String)?.ifEmpty { null }
                for (ring in f.parts) {
                    // Outer rings only, as the server sends: an inner ring is
                    // an inholding, private land, no loss to a route. In tile
                    // units (y down) an outer ring's surveyor's area is positive.
                    if (ring.size < 4 || signedArea(ring) <= 0) continue
                    val pts = ring.dropLast(1).map { p ->
                        val ll = VectorTile.lngLat(p[0].toDouble(), p[1].toDouble(), t.layer.extent, t.z, t.x, t.y)
                        doubleArrayOf(ll[0], ll[1])
                    }
                    byArea.getOrPut(kind to name) { mutableListOf() } += pts
                }
            }
        }
        return byArea.map { (k, rings) -> Area(k.first, k.second, rings) }
    }

    class TileLayer(val z: Int, val x: Int, val y: Int, val layer: VectorTile.Layer)

    /** The first wilderness any stop is inside: such a route is refused, by name. */
    fun wildernessHolding(stops: List<List<Double>>, areas: List<Area>): Area? =
        areas.firstOrNull { a -> a.kind == "wilderness" && stops.any { s -> a.holds(s[0], s[1]) } }

    /**
     * The rings to send BRouter as absolute no-go polygons: every area's,
     * less any national park holding a stop (see the class note).
     */
    fun noGoRings(stops: List<List<Double>>, areas: List<Area>): List<List<DoubleArray>> =
        areas.filterNot { a -> a.kind == "national_park" && stops.any { s -> a.holds(s[0], s[1]) } }
            .flatMap { it.rings }

    fun Area.holds(lng: Double, lat: Double): Boolean = rings.any { inside(it, lng, lat) }

    /** Even-odd ray cast; a point on an edge may land either side, as in BRouter. */
    internal fun inside(ring: List<DoubleArray>, lng: Double, lat: Double): Boolean {
        var hit = false
        var j = ring.lastIndex
        for (i in ring.indices) {
            val a = ring[i]
            val b = ring[j]
            if ((a[1] > lat) != (b[1] > lat) && lng < (b[0] - a[0]) * (lat - a[1]) / (b[1] - a[1]) + a[0]) hit = !hit
            j = i
        }
        return hit
    }

    private fun signedArea(ring: List<IntArray>): Long {
        var s = 0L
        for (i in 0 until ring.lastIndex) {
            s += ring[i][0].toLong() * ring[i + 1][1] - ring[i + 1][0].toLong() * ring[i][1]
        }
        return s
    }
}
