// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.map.packs

import org.json.JSONArray
import org.json.JSONObject

/**
 * Which public-land regions the overlay may leave to the public-land packs,
 * on this phone rather than on the server.
 *
 * The server's style draws each public-land feature from one archive: its
 * overlay layers skip a feature whose `region` is in a list the server writes
 * (routes/map_style.py `_fit_public_lands`), and the `publiclands` source draws
 * those regions instead. The list is right for the server's tiles. The phone
 * draws from its packs, which lag the server: a cell saved before a region was
 * added holds an overlay that is tagged and a public-lands pack that is not,
 * or no public-lands pack at all. With the server's list, the overlay gives
 * way to a pack that has nothing to draw, and the land is missing (offline;
 * and online too, since a held pack answers before the network).
 *
 * So the phone writes its own list: the server's regions, less every region
 * some cell it holds cannot draw from a public-lands file it holds. Drawing a
 * region twice (both archives) is cosmetic; drawing it nowhere is not, so
 * every doubt keeps a region in the overlay:
 *
 * - only a file the interceptor would serve counts: a download still running
 *   or failed has no file, and an update in flight serves (and is judged by)
 *   the file it will replace;
 * - a pack's regions are read from its own metadata, which `pmtiles extract`
 *   carries over from the master's `tracks_publiclands` tag
 *   (services/publiclands_packs.py); a file without one holds none;
 * - every cell with an overlay or public-lands pack must have the region, and
 *   the low-zoom pair (overlay-low, publiclands-low) likewise, because one
 *   list serves every cell and zoom.
 *
 * A cell the phone holds neither of comes from the server, overlay and public
 * lands alike, which the server's own list already fits.
 */
object PublicLandsFit {

    /** The overlay's public-land layers: frontend/src/pages/maps/style/layers/publiclands.js. */
    const val OVERLAY_LAYER_PREFIX = "publiclands_overlay_"
    const val PACK_SOURCE = "publiclands"
    private const val META_KEY = "tracks_publiclands"
    private const val LOW_OVERLAY = "shared/overlay-low"
    private const val LOW_PUBLIC_LANDS = "shared/publiclands-low"

    /**
     * The regions a public-lands archive's metadata says it holds. The tag is
     * an object or, after tippecanoe's tools (which keep only strings), a JSON
     * string holding one; a single pack names one `region`, a joined master
     * its `regions`.
     */
    fun regionsIn(metadata: String): Set<String> = runCatching {
        val meta = JSONObject(metadata)
        val tag = meta.optJSONObject(META_KEY) ?: meta.optString(META_KEY).takeIf { it.isNotEmpty() }?.let(::JSONObject)
            ?: return emptySet()
        tag.optJSONArray("regions")?.let { a -> (0 until a.length()).mapNotNull { a.optString(it).ifEmpty { null } }.toSet() }
            ?: tag.optString("region").ifEmpty { null }?.let(::setOf)
            ?: emptySet()
    }.getOrDefault(emptySet())

    /** Whether a pack bears on [overlayMayHide], so a change to it can change the list. */
    fun decides(key: String): Boolean =
        key == LOW_OVERLAY || key == LOW_PUBLIC_LANDS ||
            (!key.startsWith("shared/") && (key.endsWith("/overlay") || key.endsWith("/$PACK_SOURCE")))

    /** Those of [serverRegions] that every public-land file this phone would draw from holds. */
    fun overlayMayHide(
        serverRegions: List<String>,
        packs: Map<String, PackStore.Pack>,
        regionsOf: (PackStore.Pack) -> Set<String>,
    ): List<String> {
        val cells = packs.keys.filter { decides(it) && !it.startsWith("shared/") }.map(PackStore::cellOf).toSet()
        val drawers = cells.map { "$it/$PACK_SOURCE" } +
            if (LOW_OVERLAY in packs || LOW_PUBLIC_LANDS in packs) listOf(LOW_PUBLIC_LANDS) else emptyList()
        val held = drawers.map { k -> packs[k]?.takeIf { it.file != null }?.let(regionsOf) ?: emptySet() }
        return serverRegions.filter { r -> held.all { r in it } }
    }

    /**
     * [styleJson] with the overlay's region list fitted to [packs]. Returned
     * unchanged (the same string) when the list already fits, or the style
     * has no public-lands source to give way to.
     */
    fun fit(styleJson: String, packs: Map<String, PackStore.Pack>, regionsOf: (PackStore.Pack) -> Set<String>): String {
        val style = runCatching { JSONObject(styleJson) }.getOrNull() ?: return styleJson
        if (style.optJSONObject("sources")?.has(PACK_SOURCE) != true) return styleJson
        val layers = style.optJSONArray("layers") ?: return styleJson
        val lists = (0 until layers.length()).mapNotNull { i ->
            layers.optJSONObject(i)?.takeIf { it.optString("id").startsWith(OVERLAY_LAYER_PREFIX) }?.let(::regionLiteral)
        }
        if (lists.isEmpty()) return styleJson
        var changed = false
        lists.forEach { literal ->
            val server = literal.getJSONArray(1).let { a -> (0 until a.length()).map(a::getString) }
            val mine = overlayMayHide(server, packs, regionsOf)
            if (mine != server) {
                literal.put(1, JSONArray(mine))
                changed = true
            }
        }
        return if (changed) style.toString() else styleJson
    }

    /**
     * The `["literal", [...]]` in a layer's region clause, `["in", ["get",
     * "region"], ["literal", [...]]]` inside the filter's last element — found
     * the way the server finds it (map_style.py `_region_list`).
     */
    internal fun regionLiteral(layer: JSONObject): JSONArray? {
        val filter = layer.optJSONArray("filter") ?: return null
        if (filter.length() < 2) return null
        val stack = ArrayDeque<Any?>(listOf(filter.opt(filter.length() - 1)))
        while (stack.isNotEmpty()) {
            val node = stack.removeLast() as? JSONArray ?: continue
            val get = node.optJSONArray(1)
            val literal = node.optJSONArray(2)
            if (node.length() == 3 && node.optString(0) == "in" &&
                get != null && get.length() == 2 && get.optString(0) == "get" && get.optString(1) == "region" &&
                literal != null && literal.length() == 2 && literal.optString(0) == "literal" && literal.optJSONArray(1) != null
            ) return literal
            for (i in 0 until node.length()) stack.addLast(node.opt(i))
        }
        return null
    }
}
