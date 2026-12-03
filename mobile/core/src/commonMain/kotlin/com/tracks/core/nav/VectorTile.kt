// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.core.nav

import kotlin.math.PI
import kotlin.math.atan
import kotlin.math.sinh

/**
 * A Mapbox Vector Tile reader: just enough of the format for directions to
 * read the phone's own packs. Street names come from the basemap's `roads`
 * and the overlay's `trails` lines ([StepNames]); land closed to mountain
 * bikes comes from the public lands' `landuse` polygons ([ClosedAreas]).
 *
 * Hand-rolled rather than a library: the format is four protobuf messages
 * and a geometry command stream, and shared code cannot use the JVM's
 * protobuf runtime. Only the layer asked for is decoded; a basemap tile
 * holds a dozen others. The bytes must already be inflated (packs store
 * tiles gzipped; that is the caller's, since inflating is platform code).
 *
 * Held to the server's decoder (mapbox_vector_tile, through
 * names._tile_lines) by the `tiles` section of spec/fixtures/navigation.json.
 */
object VectorTile {

    const val POINT = 1
    const val LINESTRING = 2
    const val POLYGON = 3

    class Layer(val name: String, val extent: Int, val features: List<Feature>)

    /**
     * One feature, in tile units (y down). [parts] is the geometry split at
     * each MoveTo: the lines of a (multi)linestring, or the rings of a
     * polygon, each ring closed (its first point repeated at the end).
     */
    class Feature(val type: Int, val properties: Map<String, Any?>, val parts: List<List<IntArray>>)

    /** The layer named [name], or null when the tile has none. */
    fun layer(bytes: ByteArray, name: String): Layer? {
        val r = Reader(bytes, 0, bytes.size)
        while (r.more()) {
            val (field, wire) = r.key()
            if (field == 3 && wire == LEN) {
                val (start, end) = r.span()
                if (layerName(bytes, start, end) == name) return readLayer(bytes, start, end)
            } else {
                r.skip(wire)
            }
        }
        return null
    }

    /**
     * Tile units → `[lng, lat]`, as the server converts them: a point
     * [extent] units across a z/x/y tile in web mercator.
     */
    fun lngLat(px: Double, py: Double, extent: Int, z: Int, x: Int, y: Int): List<Double> {
        val scale = (1 shl z).toDouble()
        val lng = (x + px / extent) / scale * 360.0 - 180.0
        val n = PI * (1 - 2 * (y + py / extent) / scale)
        return listOf(lng, Geo.degrees(atan(sinh(n))))
    }

    /**
     * The tile's road or trail lines, as [StepNames] matches them: every
     * linestring part with two or more points, railways left out (they share
     * the basemap's roads layer and are never driven). Each line comes with its
     * box `[west, south, east, north]`, for [StepNames.near].
     */
    fun lines(bytes: ByteArray, layer: String, z: Int, x: Int, y: Int): List<Pair<StepNames.Line, DoubleArray>> {
        val l = layer(bytes, layer) ?: return emptyList()
        val out = mutableListOf<Pair<StepNames.Line, DoubleArray>>()
        for (f in l.features) {
            if (f.type != LINESTRING) continue
            if (f.properties["kind"] == "rail") continue
            val name = (f.properties["name"] as? String)?.ifEmpty { null }
            val ref = (f.properties["ref"] as? String)?.ifEmpty { null }
            for (part in f.parts) {
                if (part.size < 2) continue
                val coords = part.map { lngLat(it[0].toDouble(), it[1].toDouble(), l.extent, z, x, y) }
                val box = doubleArrayOf(
                    coords.minOf { it[0] }, coords.minOf { it[1] }, coords.maxOf { it[0] }, coords.maxOf { it[1] },
                )
                out += StepNames.Line(name, ref, coords) to box
            }
        }
        return out
    }

    // ── protobuf ────────────────────────────────────────────────────────────

    private const val VARINT = 0
    private const val I64 = 1
    private const val LEN = 2
    private const val I32 = 5

    private class Reader(val b: ByteArray, var pos: Int, val end: Int) {
        fun more() = pos < end

        fun varint(): Long {
            var result = 0L
            var shift = 0
            while (true) {
                require(pos < end) { "truncated varint" }
                val byte = b[pos++].toInt() and 0xff
                result = result or ((byte and 0x7f).toLong() shl shift)
                if (byte and 0x80 == 0) return result
                shift += 7
                require(shift < 64) { "varint too long" }
            }
        }

        fun key(): Pair<Int, Int> {
            val k = varint()
            return (k ushr 3).toInt() to (k and 7).toInt()
        }

        fun span(): Pair<Int, Int> {
            val len = varint().toInt()
            require(len >= 0 && pos + len <= end) { "bad length" }
            val start = pos
            pos += len
            return start to pos
        }

        fun fixed(bytes: Int): Long {
            require(pos + bytes <= end) { "truncated fixed" }
            var v = 0L
            for (i in 0 until bytes) v = v or ((b[pos + i].toLong() and 0xff) shl (8 * i))
            pos += bytes
            return v
        }

        fun skip(wire: Int) {
            when (wire) {
                VARINT -> varint()
                I64 -> pos += 8
                LEN -> span()
                I32 -> pos += 4
                else -> error("wire type $wire")
            }
        }

        /** A packed run of varints, or a single unpacked one. */
        fun packed(wire: Int, into: MutableList<Long>) {
            if (wire == LEN) {
                val (s, e) = span()
                val sub = Reader(b, s, e)
                while (sub.more()) into += sub.varint()
            } else {
                into += varint()
            }
        }
    }

    private fun layerName(b: ByteArray, start: Int, end: Int): String? {
        val r = Reader(b, start, end)
        while (r.more()) {
            val (field, wire) = r.key()
            if (field == 1 && wire == LEN) {
                val (s, e) = r.span()
                return b.decodeToString(s, e)
            }
            r.skip(wire)
        }
        return null
    }

    private fun readLayer(b: ByteArray, start: Int, end: Int): Layer {
        val r = Reader(b, start, end)
        var name = ""
        var extent = 4096
        val keys = mutableListOf<String>()
        val values = mutableListOf<Any?>()
        val raw = mutableListOf<Pair<Int, Int>>()
        while (r.more()) {
            val (field, wire) = r.key()
            when {
                field == 1 && wire == LEN -> r.span().let { (s, e) -> name = b.decodeToString(s, e) }
                field == 2 && wire == LEN -> raw += r.span()
                field == 3 && wire == LEN -> r.span().let { (s, e) -> keys += b.decodeToString(s, e) }
                field == 4 && wire == LEN -> r.span().let { (s, e) -> values += value(b, s, e) }
                field == 5 && wire == VARINT -> extent = r.varint().toInt()
                else -> r.skip(wire)
            }
        }
        // Features last: their tags index keys and values, which a writer may
        // put after them.
        val features = raw.map { (s, e) -> feature(b, s, e, keys, values) }
        return Layer(name, extent, features)
    }

    private fun value(b: ByteArray, start: Int, end: Int): Any? {
        val r = Reader(b, start, end)
        var v: Any? = null
        while (r.more()) {
            val (field, wire) = r.key()
            v = when (field) {
                1 -> r.span().let { (s, e) -> b.decodeToString(s, e) }
                2 -> Float.fromBits(r.fixed(4).toInt()).toDouble()
                3 -> Double.fromBits(r.fixed(8))
                4 -> r.varint()
                5 -> r.varint()
                6 -> r.varint().let { (it ushr 1) xor -(it and 1) }
                7 -> r.varint() != 0L
                else -> { r.skip(wire); v }
            }
        }
        return v
    }

    private fun feature(b: ByteArray, start: Int, end: Int, keys: List<String>, values: List<Any?>): Feature {
        val r = Reader(b, start, end)
        val tags = mutableListOf<Long>()
        val geometry = mutableListOf<Long>()
        var type = 0
        while (r.more()) {
            val (field, wire) = r.key()
            when (field) {
                2 -> r.packed(wire, tags)
                3 -> type = r.varint().toInt()
                4 -> r.packed(wire, geometry)
                else -> r.skip(wire)
            }
        }
        val props = LinkedHashMap<String, Any?>()
        for (i in 0 until tags.size - 1 step 2) {
            val k = keys.getOrNull(tags[i].toInt()) ?: continue
            props[k] = values.getOrNull(tags[i + 1].toInt())
        }
        return Feature(type, props, parts(geometry))
    }

    /** The command stream (MoveTo 1, LineTo 2, ClosePath 7) as parts. */
    private fun parts(cmds: List<Long>): List<List<IntArray>> {
        val out = mutableListOf<MutableList<IntArray>>()
        var x = 0
        var y = 0
        var i = 0
        while (i < cmds.size) {
            val c = cmds[i++].toInt()
            val id = c and 7
            val count = c ushr 3
            when (id) {
                1, 2 -> repeat(count) {
                    // A truncated stream ends the geometry rather than the read.
                    if (i + 1 >= cmds.size) return out
                    val dx = zigzag(cmds[i++])
                    val dy = zigzag(cmds[i++])
                    x += dx
                    y += dy
                    if (id == 1) out += mutableListOf(intArrayOf(x, y)) else out.lastOrNull()?.add(intArrayOf(x, y))
                }
                7 -> out.lastOrNull()?.let { ring -> if (ring.isNotEmpty()) ring += ring[0].copyOf() }
                else -> return out
            }
        }
        return out
    }

    private fun zigzag(v: Long): Int = ((v ushr 1) xor -(v and 1)).toInt()
}
