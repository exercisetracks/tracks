// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.map

import android.content.Context
import android.database.Cursor
import android.database.sqlite.SQLiteDatabase
import android.util.Log
import com.tracks.core.api.PoiHit
import com.tracks.core.api.PoiSearch
import com.tracks.core.api.SEARCH_PACK_FORMAT
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File
import kotlin.math.PI
import kotlin.math.atan
import kotlin.math.cos
import kotlin.math.sinh

/**
 * Search with no signal, over the ground this phone holds.
 *
 * ## Why this exists
 *
 * `searchPoi` leans on the server's full-text and trigram indexes over
 * `poi_search`: real work Postgres does and a phone should not try to
 * reproduce. But someone standing at a trailhead with no signal still wants
 * to find "crescent lake", or the springs, in an area they downloaded, and
 * no search at all offline is a worse answer than a plainer one. This is
 * that plainer one: names scored with nothing cleverer than a substring
 * match, and categories, house numbers and corners read as the server reads
 * them, from rows the server picked out.
 *
 * ## Built by the server, only read here
 *
 * Each z8 cell's places, street corners, house numbers and, in the United
 * States, the Census Bureau's blocks come as one read-only SQLite file: a
 * map pack like the tiles, built by the server
 * (backend/app/services/search_packs.py), downloaded with the map and
 * deleted with it. The category table every cell shares is one pack more
 * (`shared/search`). Nothing is merged, indexed or worked out here except
 * the words of what was typed: each street's words were worked out by the
 * server, with the same tables (spec/street_words.yaml), and stored in the
 * pack.
 *
 * It used to be otherwise: exports in JSON, merged into files on the phone,
 * every street's words worked out again each time they loaded, and a
 * database of blocks the phone built and pruned for itself. That was the
 * server's work done a second time, on the device least able to do it.
 *
 * Each row is in exactly one cell's pack, so the packs are read side by side:
 * each gives its best few, and the best of those are the answer.
 *
 * ## Where it lives
 *
 * Beside the map's packs, not in the encrypted mirror
 * [com.tracks.core.sync.OfflineRepository] writes into: public cartography,
 * place names and positions off OpenStreetMap, GNIS and the Census Bureau,
 * with nothing about the user in it (the same reasoning as [MapStyleCache]).
 */
class OfflineSearch(private val held: () -> Held) {

    /** The search packs on the phone now: each cell's, and the shared one. */
    data class Held(val cells: List<Cell> = emptyList(), val shared: File? = null)

    /** One cell's pack: its z8 tile, and its file. */
    data class Cell(val x: Int, val y: Int, val file: File)

    /**
     * Open packs by path; null for one that cannot be read as this phone
     * reads them, so it is not tried again on every keystroke. A pack
     * replaced by a newer version, or taken off the phone, is closed on the
     * next search. Guarded by itself: one search reads at a time, and none
     * closes a pack another is reading.
     */
    private val open = HashMap<String, SQLiteDatabase?>()

    @Volatile
    private var vocabularyCache: Pair<String, OfflinePoiVocabulary>? = null

    /**
     * The best matches for [query] on the ground held.
     *
     * An address ("123 Maple St") is answered with the house, an estimate
     * between its neighbours, or its place along its block, or else with the
     * street itself, from its houses, corners and blocks.
     * Two streets ("High St and Monroe Ave") are answered with the corners
     * where they meet, when there are any; otherwise, as on the server, the
     * query goes on to be read as a name ("bed and breakfast").
     * A category ("cafes", "nearest springs") is answered as the server
     * answers it, nearest to [nearLat]/[nearLng] first, and reported as one so
     * the map can mark them. Anything else is a name, ranked with none of the
     * server's machinery ([rankOfflinePoi]). Not a replacement for the real
     * thing when there is a server to ask, which is why
     * [com.tracks.app.ui.map.MapToolsViewModel] only reaches this when the
     * network attempt has already failed.
     */
    suspend fun search(query: String, nearLat: Double? = null, nearLng: Double? = null, limit: Int = 10): PoiSearch =
        withContext(Dispatchers.IO) {
            val vocabulary = vocabulary()
            reading { cells ->
                val ground = PackGround(cells.map { it.second })
                val address = OfflineAddresses.splitAddress(query)
                if (address != null) {
                    val found = OfflineAddresses.find(ground, address, nearLat, nearLng, limit)
                        .ifEmpty { OfflineAddresses.street(ground, address, nearLat, nearLng, limit) }
                    if (found.isNotEmpty()) return@reading PoiSearch(null, found.map { it.asHit() })
                }
                OfflineCorners.splitIntersection(query)?.let { (first, second) ->
                    val found = OfflineCorners.find(ground, first, second, nearLat, nearLng, limit)
                    if (found.isNotEmpty()) return@reading PoiSearch(null, found.map { it.asHit() })
                }
                val kinds = matchOfflineCategory(vocabulary, query)
                if (kinds != null) {
                    val found = ground.ofKinds(kinds, nearLat, nearLng, limit, box = null)
                    // None of that kind here: as on the server, the name gets
                    // its turn ("cafe" in "Cafe Meadow") rather than an empty list.
                    if (found.isNotEmpty()) return@reading PoiSearch(query.trim(), found.map { it.asHit() })
                }
                // No house and no street of those words here: the street's
                // words may still be a place's name.
                val named = ground.named(query, nearLat, nearLng, limit)
                    .ifEmpty { address?.let { ground.named(it.street, nearLat, nearLng, limit) }.orEmpty() }
                PoiSearch(null, named.map { it.asHit() })
            }
        }

    /**
     * Every match of a category inside the box, nearest its middle first and
     * capped as the server caps them: the map's marks, with no server to ask.
     * A query that names a place marks nothing. Only the packs of the cells
     * under the box are read.
     */
    suspend fun inView(query: String, west: Double, south: Double, east: Double, north: Double): PoiSearch =
        withContext(Dispatchers.IO) {
            val kinds = matchOfflineCategory(vocabulary(), query)
                ?: return@withContext PoiSearch(null, emptyList())
            reading { cells ->
                val under = cells.filter { (cell, _) -> overlaps(cell, west, south, east, north) }
                val hits = PackGround(under.map { it.second })
                    .ofKinds(kinds, (south + north) / 2, (west + east) / 2, IN_VIEW_CAP, listOf(west, south, east, north))
                PoiSearch(query.trim(), hits.map { it.asHit() })
            }
        }

    // ── The packs ────────────────────────────────────────────────────────────

    /** Run [block] over the cell packs held now, opening any not open yet. */
    private inline fun <T> reading(block: (List<Pair<Cell, SQLiteDatabase>>) -> T): T = synchronized(open) {
        val now = held()
        val paths = now.cells.mapTo(HashSet()) { it.file.path }
        open.keys.filter { it !in paths }.forEach { path -> open.remove(path)?.let { runCatching { it.close() } } }
        val cells = now.cells.mapNotNull { cell ->
            val db = if (cell.file.path in open) open[cell.file.path] else openPack(cell.file).also { open[cell.file.path] = it }
            db?.let { cell to it }
        }
        block(cells)
    }

    private fun openPack(file: File): SQLiteDatabase? {
        val db = runCatching {
            SQLiteDatabase.openDatabase(file.path, null,
                SQLiteDatabase.OPEN_READONLY or SQLiteDatabase.NO_LOCALIZED_COLLATORS)
        }.onFailure { Log.w(TAG, "A search pack could not be opened", it) }.getOrNull() ?: return null
        // A pack laid out as this phone does not read would be misread; the
        // server offers only this layout, so this is a file from elsewhere.
        val format = runCatching {
            db.rawQuery("SELECT value FROM meta WHERE key = 'format'", null).use { if (it.moveToFirst()) it.getString(0) else null }
        }.getOrNull()
        if (format != SEARCH_PACK_FORMAT.toString()) {
            Log.w(TAG, "A search pack is not in format $SEARCH_PACK_FORMAT")
            runCatching { db.close() }
            return null
        }
        return db
    }

    /**
     * The category table, read from the shared pack once per version of it:
     * a few hundred phrases, and read on every search.
     */
    private fun vocabulary(): OfflinePoiVocabulary {
        val file = held().shared ?: return OfflinePoiVocabulary()
        vocabularyCache?.let { (path, vocabulary) -> if (path == file.path) return vocabulary }
        val read = runCatching {
            SQLiteDatabase.openDatabase(file.path, null,
                SQLiteDatabase.OPEN_READONLY or SQLiteDatabase.NO_LOCALIZED_COLLATORS).use { db ->
                val categories = LinkedHashMap<String, MutableList<String>>()
                db.rawQuery("SELECT phrase, kind FROM categories ORDER BY phrase, kind", null).use { c ->
                    while (c.moveToNext()) categories.getOrPut(c.getString(0)) { mutableListOf() } += c.getString(1)
                }
                val filler = db.rawQuery("SELECT word FROM filler ORDER BY word", null).use { c ->
                    buildList { while (c.moveToNext()) add(c.getString(0)) }
                }
                OfflinePoiVocabulary(categories, filler)
            }
        }.onFailure { Log.w(TAG, "The shared search pack could not be read", it) }
            .getOrNull() ?: return OfflinePoiVocabulary()
        vocabularyCache = file.path to read
        return read
    }

    /**
     * The packs read as one: each query is asked of every pack, a pack that
     * fails to answer is passed over (the rest still do), and what each
     * found is put together.
     */
    private class PackGround(private val packs: List<SQLiteDatabase>) : OfflineGround {

        override fun houses(words: Set<String>, exactly: Boolean): List<OfflineAddress> {
            if (words.isEmpty()) return emptyList()
            return each { db ->
                val q = Sql("SELECT h.rowid, h.number, h.value, s.name, h.city, h.lat, h.lng " +
                    "FROM houses h JOIN streets s ON s.id = h.street WHERE ").streets("h.street", "s", words, exactly)
                q.rows(db) { c ->
                    OfflineAddress(c.getLong(0), c.getString(1), c.getString(3), c.stringOrNull(4),
                        c.getDouble(5), c.getDouble(6), c.intOrNull(2))
                }
            }
        }

        override fun corners(words: Set<String>): List<OfflineCorner> {
            if (words.isEmpty()) return emptyList()
            return each { db ->
                val q = Sql("SELECT c.id, c.lat, c.lng, s.name FROM corners c " +
                    "JOIN corner_names n ON n.corner = c.id JOIN streets s ON s.id = n.street WHERE c.id IN (")
                words.forEachIndexed { i, word ->
                    if (i > 0) q.add(" INTERSECT ")
                    q.add("SELECT corner FROM corner_words WHERE word = ").text(word)
                }
                q.add(") ORDER BY c.id, n.pos")
                val corners = LinkedHashMap<Long, OfflineCorner>()
                q.rows(db) { c -> Triple(c.getLong(0), c.getDouble(1) to c.getDouble(2), c.getString(3)) }
                    .forEach { (id, at, name) ->
                        val held = corners[id]
                        corners[id] = held?.copy(names = held.names + name) ?: OfflineCorner(id, at.first, at.second, listOf(name))
                    }
                corners.values.toList()
            }
        }

        override fun blocks(
            words: Set<String>, exactly: Boolean, value: Int?, nearLat: Double?, nearLng: Double?, limit: Int,
        ): List<OfflineRange> {
            if (words.isEmpty()) return emptyList()
            val found = each { db ->
                val q = Sql("SELECT b.id, s.name, b.line, b.lat, b.lng, b.lf, b.lt, b.lp, b.rf, b.rt, b.rp " +
                    "FROM blocks b JOIN streets s ON s.id = b.street WHERE ").streets("b.street", "s", words, exactly)
                if (value != null) {
                    // Either side's range, whichever way it is numbered.
                    q.add(" AND ((b.lf IS NOT NULL AND ").integer(value).add(" BETWEEN min(b.lf, b.lt) AND max(b.lf, b.lt))")
                        .add(" OR (b.rf IS NOT NULL AND ").integer(value).add(" BETWEEN min(b.rf, b.rt) AND max(b.rf, b.rt)))")
                }
                q.nearest("b.", nearLat, nearLng, "b.id").add(" LIMIT ").integer(limit)
                q.rows(db) { c ->
                    OfflineRange(
                        id = c.getLong(0), street = c.getString(1), line = c.getString(2),
                        lat = c.getDouble(3), lng = c.getDouble(4),
                        leftFrom = c.intOrNull(5), leftTo = c.intOrNull(6), leftParity = c.stringOrNull(7),
                        rightFrom = c.intOrNull(8), rightTo = c.intOrNull(9), rightParity = c.stringOrNull(10),
                    )
                }
            }
            return nearestFirst(found, nearLat, nearLng, { it.lat }, { it.lng }).take(limit)
        }

        /** Places of [kinds], inside [box] when there is one, nearest first. */
        fun ofKinds(kinds: Set<String>, nearLat: Double?, nearLng: Double?, limit: Int, box: List<Double>?): List<OfflinePoi> {
            if (kinds.isEmpty()) return emptyList()
            val found = each { db ->
                val q = Sql("SELECT rowid, name, kind, detail, lat, lng FROM places WHERE (lower(kind) IN (")
                q.list(kinds).add(") OR lower(detail) IN (").list(kinds).add("))")
                if (box != null) {
                    q.add(" AND lng BETWEEN ").real(box[0]).add(" AND ").real(box[2])
                        .add(" AND lat BETWEEN ").real(box[1]).add(" AND ").real(box[3])
                }
                q.nearest("", nearLat, nearLng, "rowid").add(" LIMIT ").integer(limit)
                q.rows(db, ::place)
            }
            return nearestFirst(found, nearLat, nearLng, { it.lat }, { it.lng }).take(limit)
        }

        /**
         * Places whose names hold [query], each pack's best by
         * [rankOfflinePoi]'s order, then ranked together by it.
         */
        fun named(query: String, nearLat: Double?, nearLng: Double?, limit: Int): List<OfflinePoi> {
            val needle = query.trim().lowercase()
            if (needle.isEmpty()) return emptyList()
            val found = each { db ->
                // `search` is the name lower-cased by the server, as this
                // lower-cases the query: nothing worked out per row, and
                // nothing left to a SQLite's lower(), which knows only ASCII
                // unless it was built with ICU.
                val q = Sql("SELECT rowid, name, kind, detail, lat, lng FROM places WHERE instr(search, ").text(needle)
                    .add(") > 0 ORDER BY CASE WHEN search = ").text(needle)
                    .add(" THEN 3 WHEN substr(search, 1, length(").text(needle).add(")) = ").text(needle)
                    .add(" THEN 2 ELSE 1 END DESC, ")
                if (nearLat != null && nearLng != null) q.distance("", nearLat, nearLng) else q.add("length(name)")
                q.add(" LIMIT ").integer(limit)
                q.rows(db, ::place)
            }
            return rankOfflinePoi(found, query, limit, nearLat, nearLng)
        }

        private fun place(c: Cursor) =
            OfflinePoi(c.getLong(0), c.getString(1), c.stringOrNull(2), c.stringOrNull(3), c.getDouble(4), c.getDouble(5))

        private fun <T> each(query: (SQLiteDatabase) -> List<T>): List<T> = packs.flatMap { db ->
            runCatching { query(db) }
                .onFailure { Log.w(TAG, "A search pack could not be read", it) }
                .getOrDefault(emptyList())
        }

        private fun <T> nearestFirst(
            rows: List<T>, nearLat: Double?, nearLng: Double?, lat: (T) -> Double, lng: (T) -> Double,
        ): List<T> =
            if (nearLat == null || nearLng == null) rows
            else rows.sortedBy { distance2(lat(it), lng(it), nearLat, nearLng) }
    }

    /**
     * A query and its arguments. Every argument is bound as text, as
     * rawQuery binds, and a number is cast back: text compared with a
     * number is never between two of them, and sorts after every one.
     */
    private class Sql(start: String) {
        private val text = StringBuilder(start)
        private val args = ArrayList<String>()

        fun add(s: String) = apply { text.append(s) }
        fun text(v: String) = apply { text.append('?'); args += v }
        fun integer(v: Int) = apply { text.append("CAST(? AS INTEGER)"); args += v.toString() }
        fun real(v: Double) = apply { text.append("CAST(? AS REAL)"); args += v.toString() }
        fun list(vs: Collection<String>) = apply { vs.forEachIndexed { i, v -> if (i > 0) add(", "); text(v) } }

        /**
         * The streets whose words include all of [words] (with [exactly],
         * a street of those words and no others: all of them and that many),
         * as the server worked each street's words out when it built the pack.
         */
        fun streets(column: String, streets: String, words: Set<String>, exactly: Boolean) = apply {
            add("$column IN (")
            words.forEachIndexed { i, word ->
                if (i > 0) add(" INTERSECT ")
                add("SELECT street FROM street_words WHERE word = ").text(word)
            }
            add(")")
            if (exactly) add(" AND $streets.words = ").integer(words.size)
        }

        /** Squared degrees, longitude scaled to the latitude: an order, not a length. */
        fun distance(prefix: String, lat: Double, lng: Double) = apply {
            val k = cos(Math.toRadians(lat))
            add("(${prefix}lat - ").real(lat).add(") * (${prefix}lat - ").real(lat)
                .add(") + (${prefix}lng - ").real(lng).add(") * (${prefix}lng - ").real(lng).add(") * ").real(k * k)
        }

        fun nearest(prefix: String, lat: Double?, lng: Double?, otherwise: String) = apply {
            add(" ORDER BY ")
            if (lat != null && lng != null) distance(prefix, lat, lng) else add(otherwise)
        }

        fun <T> rows(db: SQLiteDatabase, row: (Cursor) -> T): List<T> =
            db.rawQuery(text.toString(), args.toTypedArray()).use { c -> buildList { while (c.moveToNext()) add(row(c)) } }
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

    private fun OfflinePoi.asHit() = PoiHit(
        name = name,
        description = (detail ?: kind)?.replace('_', ' ')?.replaceFirstChar { it.uppercase() }.orEmpty(),
        lat = lat,
        lng = lng,
    )

    companion object {
        private const val TAG = "TracksOfflineSearch"

        /** The server's `_IN_VIEW_CAP`, so a capped view reads the same offline. */
        private const val IN_VIEW_CAP = 300

        /** Whether z8 tile [cell] overlaps the box. */
        internal fun overlaps(cell: Cell, west: Double, south: Double, east: Double, north: Double): Boolean {
            val n = 256.0
            val cellWest = cell.x / n * 360 - 180
            val cellEast = (cell.x + 1) / n * 360 - 180
            fun lat(y: Int) = Math.toDegrees(atan(sinh(PI * (1 - 2 * y / n))))
            return cellWest <= east && cellEast >= west && lat(cell.y + 1) <= north && lat(cell.y) >= south
        }

        /**
         * Delete what the phone kept for offline search before search packs
         * (1.10.0 and earlier): JSON files of places, corners and houses it
         * merged itself, and the database of blocks it built. Its areas take
         * in their packs on the next run of the map downloads job
         * (PackStore.PLACES_VERSION); until then search goes through the
         * server, as it does for ground the phone holds no packs for.
         */
        fun forgetOldIndex(context: Context) {
            val files = context.applicationContext.filesDir
            listOf("offline_poi.json", "offline_poi_vocabulary.json", "offline_corners.json", "offline_addresses.json")
                .flatMap { listOf(File(files, it), File(files, "$it.part")) }
                .forEach { if (it.exists()) it.delete() }
            context.applicationContext.getDatabasePath("offline_ranges.db").let { db ->
                listOf("", "-wal", "-shm", "-journal").map { File(db.path + it) }.forEach { if (it.exists()) it.delete() }
            }
        }
    }
}

/**
 * What an offline search reads: the search packs held ([OfflineSearch]), or
 * lists in tests. A street is found by its words ([OfflineCorners.words]):
 * with `exactly`, a street of those words and no others; otherwise one whose
 * words include them all.
 */
internal interface OfflineGround {
    /** The houses on the streets of [words]. */
    fun houses(words: Set<String>, exactly: Boolean): List<OfflineAddress>

    /** The corners whose streets' words, together, include all of [words]. */
    fun corners(words: Set<String>): List<OfflineCorner>

    /**
     * The Census Bureau's blocks of the streets of [words] whose range holds
     * [value] when there is one; nearest [nearLat]/[nearLng] first (else in
     * the server's order), [limit] at most.
     */
    fun blocks(words: Set<String>, exactly: Boolean, value: Int?, nearLat: Double?, nearLng: Double?, limit: Int): List<OfflineRange>
}

/** A named place. [id] is its row in its pack: an identity within one search, not across packs. */
internal data class OfflinePoi(
    val id: Long,
    val name: String,
    val kind: String? = null,
    val detail: String? = null,
    val lat: Double,
    val lng: Double,
)

/** Where two or more streets meet; [id] is the OSM node, [names] in the server's order. */
internal data class OfflineCorner(val id: Long, val lat: Double, val lng: Double, val names: List<String>)

/** A mapped house number; [value] its leading whole number ("123A" is 123), as the server worked it out. */
internal data class OfflineAddress(
    val id: Long,
    val number: String,
    val street: String,
    val city: String?,
    val lat: Double,
    val lng: Double,
    val value: Int? = OfflineAddresses.numberValue(number),
)

/**
 * One block of one street, from the Census Bureau: the numbers on either side
 * (the first at the line's first point; parity O, E or B; null for a side
 * with none), the block as an encoded polyline, and its middle.
 */
internal data class OfflineRange(
    val id: Long,
    val street: String,
    val line: String,
    val lat: Double,
    val lng: Double,
    val leftFrom: Int? = null,
    val leftTo: Int? = null,
    val leftParity: String? = null,
    val rightFrom: Int? = null,
    val rightTo: Int? = null,
    val rightParity: String? = null,
)

/** The server's category table: phrase → the kinds it means, and the words dropped around one. */
internal data class OfflinePoiVocabulary(
    val categories: Map<String, List<String>> = emptyMap(),
    val filler: List<String> = emptyList(),
)

private fun Cursor.intOrNull(i: Int): Int? = if (isNull(i)) null else getInt(i)
private fun Cursor.stringOrNull(i: Int): String? = if (isNull(i)) null else getString(i)

/** Squared distance in degrees, longitude scaled to the latitude: an ordering, not a length. */
private fun distance2(lat: Double, lng: Double, nearLat: Double, nearLng: Double): Double {
    val dx = (lng - nearLng) * cos(Math.toRadians(nearLat))
    val dy = lat - nearLat
    return dx * dx + dy * dy
}

/**
 * Rank [candidates] against [query], best match first.
 *
 * A name that is the query wins over one that starts with it, which wins
 * over one that merely contains it. Among equals, the nearer to
 * [nearLat]/[nearLng] wins when there is a position (an index of a whole
 * state holds a thousand names starting "Lake"), and otherwise the shorter,
 * which is most of what makes "glen" find "Glen Mountain" before "Glen Pass
 * Winter Recreation Area".
 *
 * A free function, so the order is tested without a pack; each pack's query
 * sorts the same way, so the best of each pack's best are the best of all.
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
        if (nearLat != null && nearLng != null) { p -> distance2(p.lat, p.lng, nearLat, nearLng) }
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

/** The phrase, and the phrase with its last word made singular: the server's `_forms`. */
private fun phraseForms(words: List<String>): List<String> {
    val last = words.last()
    val singular = buildList {
        if (last.endsWith("ies") && last.length > 4) add(last.dropLast(3) + "y")
        if (last.endsWith("es") && last.length > 4) add(last.dropLast(2))
        if (last.endsWith("s") && !last.endsWith("ss") && last.length > 3) add(last.dropLast(1))
    }
    return listOf(words.joinToString(" ")) + singular.map { (words.dropLast(1) + it).joinToString(" ") }
}
