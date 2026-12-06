// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.map

import android.content.Context
import android.util.Log
import com.tracks.core.api.OfflineAddress
import com.tracks.core.api.OfflineCorner
import com.tracks.core.api.OfflinePoi
import com.tracks.core.api.OfflinePoiVocabulary
import com.tracks.core.api.PoiHit
import com.tracks.core.api.PoiSearch
import com.tracks.core.api.ServerErrorException
import com.tracks.core.api.TracksClient
import com.tracks.core.api.decodeOfflineAddresses
import com.tracks.core.api.decodeOfflineCorners
import com.tracks.core.api.decodeOfflinePoi
import com.tracks.core.api.decodeOfflinePoiVocabulary
import com.tracks.core.api.encodeOfflineAddresses
import com.tracks.core.api.encodeOfflineCorners
import com.tracks.core.api.encodeOfflinePoi
import com.tracks.core.api.encodeOfflinePoiVocabulary
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import java.io.File
import kotlin.coroutines.cancellation.CancellationException
import kotlin.math.cos

/**
 * The phone's own copy of the gazetteer, for the ground it has downloaded.
 *
 * ## Why this exists
 *
 * `searchPoi` leans on the server's full-text and trigram indexes over
 * `poi_search` — real work Postgres does and a phone should not try to
 * reproduce. But someone standing at a trailhead with no signal still wants
 * to find "crescent lake", or the springs, in an area they downloaded, and
 * no search at all offline is a worse answer than a plainer one. This is
 * that plainer one: everything named inside a downloaded area's bounds, kept
 * as a flat file, names scored with nothing cleverer than a substring match,
 * and categories read with the server's own table (sent with the export).
 *
 * ## Where it lives
 *
 * A plain file, not the encrypted mirror
 * [com.tracks.core.sync.OfflineRepository] writes into. Same reasoning as
 * [MapStyleCache]: this is public cartography — place names and positions off
 * OpenStreetMap and GNIS — with nothing about the user in it, and putting it
 * through SQLCipher would buy nothing.
 *
 * ## Merging across areas
 *
 * Two downloaded areas can overlap, so a download does not replace what is
 * already on disk — it merges by [OfflinePoi.id], the server's own primary
 * key and the one thing two independent exports of the same point are
 * guaranteed to agree on. The fresh copy wins a conflict, on the off chance
 * the gazetteer itself changed between two downloads. Taking an area off the
 * phone drops what no remaining area covers ([retainWithin]).
 *
 * ## Street corners
 *
 * Kept in a file of their own ([OfflineCorners]), merged the same way by OSM
 * node id, and read only when a query names two streets: a town has far more
 * corners than places, and every other search would carry them for nothing.
 *
 * ## House numbers
 *
 * The same again for addresses ([OfflineAddresses]): a file of their own,
 * merged by OSM element, read only when a query starts with a house number.
 *
 * ## Blocks
 *
 * In the United States, the Census Bureau's blocks too, which place a number
 * nobody mapped along its block. Not a file: an area can hold hundreds of
 * thousands, kept in a database of their own ([OfflineRanges]) that a search
 * reads a street at a time. Fetched a page at a time after each piece's export, from a
 * route an older server does not have; its 404 means no blocks, not a
 * failure.
 */
class OfflinePoiData(context: Context) {

    private val file = File(context.applicationContext.filesDir, "offline_poi.json")
    private val vocabularyFile = File(context.applicationContext.filesDir, "offline_poi_vocabulary.json")
    private val cornersFile = File(context.applicationContext.filesDir, "offline_corners.json")
    private val addressesFile = File(context.applicationContext.filesDir, "offline_addresses.json")

    @Volatile
    private var cache: List<OfflinePoi>? = null

    @Volatile
    private var vocabularyCache: OfflinePoiVocabulary? = null

    @Volatile
    private var cornersCache: List<OfflineCorners.Tokenised>? = null

    @Volatile
    private var addressesCache: List<OfflineAddresses.Tokenised>? = null

    private val ranges = OfflineRanges(context)

    /** [ranges], with blocks that cannot be read taken as none: houses and corners still answer. */
    private val blocks = OfflineAddresses.Blocks { words, exactly, value, lat, lng, limit ->
        runCatching { ranges.of(words, exactly, value, lat, lng, limit) }
            .onFailure { Log.w(TAG, "offline blocks unreadable", it) }
            .getOrDefault(emptyList())
    }

    /**
     * One download at a time: each merges into files another would be
     * rewriting, and each deletes the blocks of its boxes that it did not
     * send ([OfflineRanges.purge]), which, beside another download, would be
     * those the other had just sent.
     */
    private val downloading = Mutex()

    /**
     * Bring down everything named inside a box, in pieces the server accepts
     * ([offlineChunks]): an area can be a whole state, and the server's cap is
     * 3° a side.
     *
     * Non-fatal by design, like [com.tracks.app.map.OfflineRoutingData]'s own
     * download — an area's map is the thing the user asked for, and this is a
     * convenience on top. What did arrive is kept even when a piece failed;
     * false means the area is not wholly covered yet — a piece failed, or
     * the server said it is still indexing the ground — and the caller asks
     * again on its next run.
     */
    suspend fun download(client: TracksClient, west: Double, south: Double, east: Double, north: Double): Boolean =
        downloading.withLock { downloadAll(client, west, south, east, north) }

    private suspend fun downloadAll(client: TracksClient, west: Double, south: Double, east: Double, north: Double): Boolean {
        val gen = runCatching { withContext(Dispatchers.IO) { ranges.nextGeneration() } }
            .onFailure { if (it is CancellationException) throw it; Log.w(TAG, "offline blocks unwritable", it) }
            .getOrNull()
        val fresh = HashMap<Long, OfflinePoi>()
        val freshCorners = HashMap<Long, OfflineCorner>()
        val freshAddresses = HashMap<Long, OfflineAddress>()
        var vocabulary: OfflinePoiVocabulary? = null
        var complete = true
        for ((w, s, e, n) in offlineChunks(west, south, east, north)) {
            val export = runCatching { client.offlinePoi(w, s, e, n) }
                .onFailure { Log.w(TAG, "offline POI export failed", it) }
                .getOrNull()
            if (export == null) {
                complete = false
                continue
            }
            export.points.forEach { fresh[it.id] = it }
            export.corners.forEach { freshCorners[it.id] = it }
            export.addresses.forEach { freshAddresses[it.id] = it }
            if (export.pending) complete = false
            if (export.categories.isNotEmpty()) vocabulary = OfflinePoiVocabulary(export.categories, export.filler)
            if (gen == null || !downloadRanges(client, gen, w, s, e, n)) complete = false
        }
        if (fresh.isEmpty() && freshCorners.isEmpty() && freshAddresses.isEmpty() && vocabulary == null) return false

        withContext(Dispatchers.IO) {
            if (fresh.isNotEmpty()) {
                write(file, encodeOfflinePoi(fresh.values + loadFromDisk().filter { it.id !in fresh }))
            }
            vocabulary?.let { write(vocabularyFile, encodeOfflinePoiVocabulary(it)) }
            if (freshCorners.isNotEmpty()) {
                write(cornersFile, encodeOfflineCorners(freshCorners.values + loadCorners().filter { it.id !in freshCorners }))
            }
            if (freshAddresses.isNotEmpty()) {
                write(addressesFile, encodeOfflineAddresses(
                    freshAddresses.values + loadAddresses().filter { it.id !in freshAddresses }))
            }
        }
        cache = null
        vocabularyCache = null
        cornersCache = null
        addressesCache = null
        return complete
    }

    /**
     * The Census Bureau's blocks in one piece of an area, stored a page at a
     * time as each arrives; then, once all have, those in the piece the
     * server no longer sent are deleted ([OfflineRanges.purge]). False when a
     * page could not be had or kept: what arrived stays, and nothing is
     * deleted.
     */
    private suspend fun downloadRanges(
        client: TracksClient, gen: Long, w: Double, s: Double, e: Double, n: Double,
    ): Boolean {
        var after = 0L
        try {
            while (true) {
                val page = try {
                    client.offlineRanges(w, s, e, n, after)
                } catch (x: ServerErrorException) {
                    // A server from before the blocks has no such route:
                    // there are none to have.
                    if (x.status == 404) return true
                    throw x
                }
                withContext(Dispatchers.IO) { ranges.put(gen, page.ranges) }
                val next = page.next ?: break
                // A page that did not move on would be asked for forever.
                if (next <= after) return false
                after = next
            }
            withContext(Dispatchers.IO) { ranges.purge(gen, w, s, e, n) }
            return true
        } catch (x: CancellationException) {
            throw x
        } catch (x: Exception) {
            Log.w(TAG, "offline blocks export failed", x)
            return false
        }
    }

    /**
     * Keep only the points inside [boxes] (each west, south, east, north):
     * those of an area taken off the phone are otherwise searched forever.
     */
    suspend fun retainWithin(boxes: List<List<Double>>) = withContext(Dispatchers.IO) {
        fun inside(lat: Double, lng: Double) = boxes.any { b -> lng in b[0]..b[2] && lat in b[1]..b[3] }
        if (file.isFile) {
            val kept = loadFromDisk().filter { inside(it.lat, it.lng) }
            if (kept.isEmpty()) file.delete() else write(file, encodeOfflinePoi(kept))
        }
        if (cornersFile.isFile) {
            val kept = loadCorners().filter { inside(it.lat, it.lng) }
            if (kept.isEmpty()) cornersFile.delete() else write(cornersFile, encodeOfflineCorners(kept))
        }
        if (addressesFile.isFile) {
            val kept = loadAddresses().filter { inside(it.lat, it.lng) }
            if (kept.isEmpty()) addressesFile.delete() else write(addressesFile, encodeOfflineAddresses(kept))
        }
        runCatching { ranges.retainWithin(boxes) }.onFailure { Log.w(TAG, "offline blocks not pruned", it) }
        cache = null
        cornersCache = null
        addressesCache = null
    }

    /**
     * The best matches for [query] among whatever has been downloaded.
     *
     * An address ("123 Maple St") is answered with the house, an estimate
     * between its neighbours, or its place along its block, or else with the
     * street itself, from its houses, corners and blocks.
     * Two streets ("High St and Monroe Ave") are answered with the corners
     * where they meet, when there are any — otherwise, as on the server, the
     * query goes on to be read as a name ("bed and breakfast").
     * A category ("cafes", "nearest springs") is answered as the server
     * answers it, nearest to [nearLat]/[nearLng] first, and reported as one so
     * the map can mark them. Anything else is a name, ranked with none of the
     * server's machinery — see [rankOfflinePoi]. Not a replacement for the
     * real thing when there is a server to ask, which is why
     * [com.tracks.app.ui.map.MapToolsViewModel] only reaches this when the
     * network attempt has already failed.
     */
    suspend fun search(query: String, nearLat: Double? = null, nearLng: Double? = null, limit: Int = 10): PoiSearch =
        withContext(Dispatchers.Default) {
            val address = OfflineAddresses.splitAddress(query)
            address?.let { q ->
                // On IO: the blocks are read from their database.
                val found = withContext(Dispatchers.IO) {
                    OfflineAddresses.find(addresses(), blocks, q, nearLat, nearLng, limit)
                        .ifEmpty { OfflineAddresses.street(addresses(), corners(), blocks, q, nearLat, nearLng, limit) }
                }
                if (found.isNotEmpty()) return@withContext PoiSearch(null, found.map { it.asHit() })
            }
            OfflineCorners.splitIntersection(query)?.let { (first, second) ->
                val found = OfflineCorners.find(corners(), first, second, nearLat, nearLng, limit)
                if (found.isNotEmpty()) return@withContext PoiSearch(null, found.map { it.asHit() })
            }
            val points = points()
            val kinds = matchOfflineCategory(vocabulary(), query)
            if (kinds != null) {
                val found = points.filter { it.isOneOf(kinds) }
                val ranked = if (nearLat != null && nearLng != null) found.sortedBy { distance2(it, nearLat, nearLng) } else found
                // None of that kind here: as on the server, the name gets its
                // turn ("cafe" in "Cafe Meadow") rather than an empty list.
                if (ranked.isNotEmpty()) return@withContext PoiSearch(query.trim(), ranked.take(limit).map { it.asHit() })
            }
            // No house and no street of those words here: the street's words
            // may still be a place's name.
            val named = rankOfflinePoi(points, query, limit, nearLat, nearLng)
                .ifEmpty { address?.let { rankOfflinePoi(points, it.street, limit, nearLat, nearLng) }.orEmpty() }
            PoiSearch(null, named.map { it.asHit() })
        }

    /**
     * Every match of a category inside the box, nearest its middle first and
     * capped as the server caps them: the map's marks, with no server to ask.
     * A null category is a query that names a place, which marks nothing.
     */
    suspend fun inView(query: String, west: Double, south: Double, east: Double, north: Double): PoiSearch =
        withContext(Dispatchers.Default) {
            val kinds = matchOfflineCategory(vocabulary(), query)
                ?: return@withContext PoiSearch(null, emptyList())
            val midLat = (south + north) / 2
            val midLng = (west + east) / 2
            val hits = points()
                .filter { it.lng in west..east && it.lat in south..north && it.isOneOf(kinds) }
                .sortedBy { distance2(it, midLat, midLng) }
                .take(IN_VIEW_CAP)
                .map { it.asHit() }
            PoiSearch(query.trim(), hits)
        }

    /** Bytes on disk, for a downloads sheet that wants to say what this cost. */
    fun storedBytes(): Long =
        file.length() + vocabularyFile.length() + cornersFile.length() + addressesFile.length() + ranges.storedBytes()

    /**
     * Forget every downloaded point, corner, house and block. Shared across
     * areas, like the routing data. Blocking: call it off the main thread.
     */
    fun clear(): Boolean {
        cache = null
        cornersCache = null
        addressesCache = null
        val corners = !cornersFile.exists() || cornersFile.delete()
        val addresses = !addressesFile.exists() || addressesFile.delete()
        val blocks = runCatching { ranges.clear() }.isSuccess
        return (!file.exists() || file.delete()) && corners && addresses && blocks
    }

    private suspend fun points(): List<OfflinePoi> {
        cache?.let { return it }
        val loaded = withContext(Dispatchers.IO) { loadFromDisk() }
        cache = loaded
        return loaded
    }

    private suspend fun vocabulary(): OfflinePoiVocabulary {
        vocabularyCache?.let { return it }
        val loaded = withContext(Dispatchers.IO) {
            runCatching {
                if (!vocabularyFile.isFile) OfflinePoiVocabulary() else decodeOfflinePoiVocabulary(vocabularyFile.readText())
            }.getOrDefault(OfflinePoiVocabulary())
        }
        vocabularyCache = loaded
        return loaded
    }

    private suspend fun corners(): List<OfflineCorners.Tokenised> {
        cornersCache?.let { return it }
        val loaded = withContext(Dispatchers.IO) { loadCorners() }.map(OfflineCorners::Tokenised)
        cornersCache = loaded
        return loaded
    }

    private suspend fun addresses(): List<OfflineAddresses.Tokenised> {
        addressesCache?.let { return it }
        val loaded = withContext(Dispatchers.IO) { loadAddresses() }.map(OfflineAddresses::Tokenised)
        addressesCache = loaded
        return loaded
    }

    private fun loadAddresses(): List<OfflineAddress> = runCatching {
        if (!addressesFile.isFile) emptyList() else decodeOfflineAddresses(addressesFile.readText())
    }.getOrDefault(emptyList())

    private fun loadCorners(): List<OfflineCorner> = runCatching {
        if (!cornersFile.isFile) emptyList() else decodeOfflineCorners(cornersFile.readText())
    }.getOrDefault(emptyList())

    private fun loadFromDisk(): List<OfflinePoi> = runCatching {
        if (!file.isFile) emptyList() else decodeOfflinePoi(file.readText())
    }.getOrDefault(emptyList())

    // Written to a scratch name and moved into place, so a process killed
    // mid-write cannot leave a truncated file that fails to decode on the
    // next search.
    private fun write(target: File, text: String) {
        val part = File(target.parentFile, target.name + ".part")
        part.writeText(text)
        part.renameTo(target)
    }

    private fun OfflineCorner.asHit() = PoiHit(
        name = OfflineCorners.label(this),
        description = "Intersection",
        lat = lat,
        lng = lng,
    )

    private fun OfflineAddresses.Hit.asHit() = PoiHit(
        name = label,
        // As the server labels them: the street, saying which number was not
        // found on it, so nobody takes the point for the house.
        description = when {
            missing != null -> "Street · $missing not found"
            approximate -> "Address (estimated)"
            else -> "Address"
        },
        lat = lat,
        lng = lng,
    )

    private fun OfflinePoi.isOneOf(kinds: Set<String>) =
        kind?.lowercase() in kinds || detail?.lowercase() in kinds

    private fun OfflinePoi.asHit() = PoiHit(
        name = name,
        description = (detail ?: kind)?.replace('_', ' ')?.replaceFirstChar { it.uppercase() }.orEmpty(),
        lat = lat,
        lng = lng,
    )

    private companion object {
        const val TAG = "TracksOfflinePoi"

        /** The server's `_IN_VIEW_CAP`, so a capped view reads the same offline. */
        const val IN_VIEW_CAP = 300
    }
}

/** Squared distance in degrees, longitude scaled to the latitude: an ordering, not a length. */
private fun distance2(p: OfflinePoi, lat: Double, lng: Double): Double {
    val dx = (p.lng - lng) * cos(Math.toRadians(lat))
    val dy = p.lat - lat
    return dx * dx + dy * dy
}

/**
 * Rank [candidates] against [query], best match first.
 *
 * A name that is the query wins over one that starts with it, which wins
 * over one that merely contains it. Among equals, the nearer to
 * [nearLat]/[nearLng] wins when there is a position — an index of a whole
 * state holds a thousand names starting "Lake" — and otherwise the shorter,
 * which is most of what makes "glen" find "Glen Mountain" before "Glen Pass
 * Winter Recreation Area".
 *
 * A free function rather than a private method, so [OfflinePoiData.search]'s
 * only untested part is the file I/O around it.
 */
internal fun rankOfflinePoi(
    candidates: List<OfflinePoi>,
    query: String,
    limit: Int = 10,
    nearLat: Double? = null,
    nearLng: Double? = null,
): List<OfflinePoi> {
    val needle = query.trim().lowercase()
    if (needle.isEmpty()) return emptyList()
    val tiebreak: (OfflinePoi) -> Double =
        if (nearLat != null && nearLng != null) { p -> distance2(p, nearLat, nearLng) }
        else { p -> p.name.length.toDouble() }
    return candidates.asSequence()
        .mapNotNull { point ->
            val name = point.name.lowercase()
            val score = when {
                name == needle -> 3
                name.startsWith(needle) -> 2
                name.contains(needle) -> 1
                else -> return@mapNotNull null
            }
            point to score
        }
        .sortedWith(compareByDescending<Pair<OfflinePoi, Int>> { it.second }.thenBy { tiebreak(it.first) })
        .take(limit)
        .map { it.first }
        .toList()
}

/**
 * The kinds [query] asks for, lower-cased, or null when it names a place.
 *
 * The server's `match_category` (backend/app/routes/poi/categories.py), on
 * its own table: the whole query, once filler words are dropped, must be a
 * phrase in it, as typed or with its last word made singular ("gas
 * stations"). The server's near-miss pass for typos is not repeated here;
 * offline, "campgound" is a name search that finds nothing.
 */
internal fun matchOfflineCategory(vocabulary: OfflinePoiVocabulary, query: String): Set<String>? {
    if (vocabulary.categories.isEmpty()) return null
    val filler = vocabulary.filler.toSet()
    val stripped = query.lowercase().replace(NOT_WORD, " ")
        .split(' ').filter { it.isNotEmpty() && it !in filler }
    if (stripped.isEmpty()) return null
    for (candidate in phraseForms(stripped)) {
        vocabulary.categories[candidate]?.let { kinds -> return kinds.map { it.lowercase() }.toSet() }
    }
    return null
}

private val NOT_WORD = Regex("[^a-z0-9 ]+")

/** The phrase, and the phrase with its last word made singular — the server's `_forms`. */
private fun phraseForms(words: List<String>): List<String> {
    val last = words.last()
    val singular = buildList {
        if (last.endsWith("ies") && last.length > 4) add(last.dropLast(3) + "y")
        if (last.endsWith("es") && last.length > 4) add(last.dropLast(2))
        if (last.endsWith("s") && !last.endsWith("ss") && last.length > 3) add(last.dropLast(1))
    }
    return listOf(words.joinToString(" ")) + singular.map { (words.dropLast(1) + it).joinToString(" ") }
}
