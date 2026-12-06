// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.map

import android.content.Context
import android.database.Cursor
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteDoneException
import android.database.sqlite.SQLiteOpenHelper
import android.database.sqlite.SQLiteStatement
import com.tracks.core.api.OfflineRange
import com.tracks.core.spec.STREET_ABBREVIATIONS
import com.tracks.core.spec.STREET_DIRECTIONS
import com.tracks.core.spec.STREET_TYPES
import java.io.File
import kotlin.math.cos

/**
 * The Census Bureau's blocks for the ground the phone has downloaded: each
 * block of each street with the house numbers along either side, so a number
 * nobody mapped is still placed along its block with no server to ask
 * ([OfflineAddresses.find]), as the server places it.
 *
 * ## Why a database
 *
 * The houses and corners beside it are files read whole into memory
 * ([OfflinePoiData]). Blocks are too many for that: one install's two areas
 * held 733,000 of them on 123,000 streets, about 120 MB as the server
 * writes them. Here a search reads the blocks of the streets it names and no
 * others. A street's name is stored once, with its words as they are
 * compared ([OfflineCorners.words]), and each block points at its street.
 * Public cartography, like the rest of [OfflinePoiData]: plain SQLite, not
 * the encrypted mirror.
 *
 * ## Replacing what the server replaced
 *
 * The server's block ids are not stable: when an area's Census files are
 * fetched again, it rebuilds the area's blocks whole, under new ids. Merged
 * by id alone, as houses and corners are, every rebuild would leave the old
 * copy of each block beside the new. So a download is a generation
 * ([nextGeneration]): the blocks it sends are stored under it, and once the
 * whole of a box has arrived, the blocks in that box it did not send are
 * deleted ([purge]). A download that stops part way deletes nothing: until
 * one finishes, a block may be held twice, and search shows it once (one
 * answer per stretch of a street). Downloads run one at a time
 * ([OfflinePoiData.download]), so none deletes what another is still
 * sending.
 *
 * ## Words that change
 *
 * A street's stored words follow the word tables (spec/street_words.yaml),
 * which a later release may extend, as "Bnd" was. The tables' fingerprint is
 * kept beside the words; when it differs, every street's words are worked out
 * again from its name ([reword]), rather than the blocks fetched again.
 */
internal class OfflineRanges(context: Context) : OfflineAddresses.Blocks {

    private val path: File = context.applicationContext.getDatabasePath(NAME)

    private val helper = object : SQLiteOpenHelper(context.applicationContext, NAME, null, VERSION) {
        override fun onConfigure(db: SQLiteDatabase) {
            // A search reads while a download writes.
            db.enableWriteAheadLogging()
        }

        override fun onCreate(db: SQLiteDatabase) {
            SCHEMA.forEach(db::execSQL)
            db.execSQL("INSERT INTO meta (key, value) VALUES ('words', ?)", arrayOf(WORDS))
        }

        // A copy of the server's, so a change of shape starts it again; bump
        // PackStore.PLACES_VERSION with VERSION, so every area fetches its
        // blocks anew.
        override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) = recreate(db)

        override fun onDowngrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) = recreate(db)

        private fun recreate(db: SQLiteDatabase) {
            for (table in listOf("blocks", "street_words", "streets", "meta")) db.execSQL("DROP TABLE IF EXISTS $table")
            onCreate(db)
        }
    }

    @Volatile
    private var worded = false

    /**
     * The blocks of a street whose words include all of [words] (with
     * [exactly], a street of those words and no others), and whose range on
     * either side holds [value] when there is one, nearest [nearLat]/[nearLng]
     * first. Nothing, and no database made, before any block was downloaded.
     */
    override fun of(
        words: Set<String>,
        exactly: Boolean,
        value: Int?,
        nearLat: Double?,
        nearLng: Double?,
        limit: Int,
    ): List<OfflineRange> {
        if (words.isEmpty() || !path.exists()) return emptyList()
        // Every number is bound as text, as rawQuery binds, and cast: text
        // compared with a number is never between two of them.
        val args = ArrayList<String>()
        val sql = StringBuilder(
            "SELECT b.id, s.name, b.line, b.lat, b.lng, b.lf, b.lt, b.lp, b.rf, b.rt, b.rp " +
                "FROM blocks b JOIN streets s ON s.id = b.street WHERE b.street IN (",
        )
        words.forEachIndexed { i, word ->
            if (i > 0) sql.append(" INTERSECT ")
            sql.append("SELECT street FROM street_words WHERE word = ?")
            args += word
        }
        sql.append(")")
        if (exactly) {
            sql.append(" AND s.words = CAST(? AS INTEGER)")
            args += words.size.toString()
        }
        if (value != null) {
            // Either side's range, whichever way it is numbered.
            sql.append(
                " AND ((b.lf IS NOT NULL AND CAST(? AS INTEGER) BETWEEN min(b.lf, b.lt) AND max(b.lf, b.lt))" +
                    " OR (b.rf IS NOT NULL AND CAST(? AS INTEGER) BETWEEN min(b.rf, b.rt) AND max(b.rf, b.rt)))",
            )
            args += value.toString()
            args += value.toString()
        }
        if (nearLat != null && nearLng != null) {
            // Squared degrees, longitude scaled to the latitude: an order, not a length.
            val k = cos(Math.toRadians(nearLat))
            sql.append(
                " ORDER BY (b.lat - CAST(? AS REAL)) * (b.lat - CAST(? AS REAL))" +
                    " + (b.lng - CAST(? AS REAL)) * (b.lng - CAST(? AS REAL)) * CAST(? AS REAL)",
            )
            args += listOf(nearLat, nearLat, nearLng, nearLng, k * k).map(Double::toString)
        } else {
            sql.append(" ORDER BY b.id")
        }
        sql.append(" LIMIT CAST(? AS INTEGER)")
        args += limit.toString()
        return db().rawQuery(sql.toString(), args.toTypedArray()).use { c ->
            buildList {
                while (c.moveToNext()) {
                    add(OfflineRange(
                        id = c.getLong(0), street = c.getString(1), line = c.getString(2),
                        lat = c.getDouble(3), lng = c.getDouble(4),
                        leftFrom = c.intOrNull(5), leftTo = c.intOrNull(6), leftParity = c.stringOrNull(7),
                        rightFrom = c.intOrNull(8), rightTo = c.intOrNull(9), rightParity = c.stringOrNull(10),
                    ))
                }
            }
        }
    }

    /** A new download's generation: one more than the last ([purge]). */
    fun nextGeneration(): Long = db().inTransaction {
        val last = rawQuery("SELECT value FROM meta WHERE key = 'gen'", null).use {
            if (it.moveToFirst()) it.getString(0).toLong() else 0L
        }
        (last + 1).also { execSQL("INSERT OR REPLACE INTO meta (key, value) VALUES ('gen', ?)", arrayOf(it.toString())) }
    }

    /** Store a page of blocks sent by download [gen], each replacing any held under its id. */
    fun put(gen: Long, blocks: List<OfflineRange>) {
        if (blocks.isEmpty()) return
        db().inTransaction {
            val statements = mutableListOf<SQLiteStatement>()
            fun compile(sql: String) = compileStatement(sql).also { statements += it }
            try {
                val findStreet = compile("SELECT id FROM streets WHERE name = ?")
                val addStreet = compile("INSERT INTO streets (name, words) VALUES (?, ?)")
                val addWord = compile("INSERT OR IGNORE INTO street_words (word, street) VALUES (?, ?)")
                val addBlock = compile(
                    "INSERT OR REPLACE INTO blocks (id, gen, street, line, lat, lng, lf, lt, lp, rf, rt, rp) " +
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                )
                val streets = HashMap<String, Long>()
                for (b in blocks) {
                    val street = streets.getOrPut(b.street) {
                        findStreet.bindString(1, b.street)
                        try {
                            findStreet.simpleQueryForLong()
                        } catch (_: SQLiteDoneException) {
                            val words = OfflineCorners.words(b.street)
                            addStreet.bindString(1, b.street)
                            addStreet.bindLong(2, words.size.toLong())
                            addStreet.executeInsert().also { id ->
                                for (word in words) {
                                    addWord.bindString(1, word)
                                    addWord.bindLong(2, id)
                                    addWord.executeInsert()
                                }
                            }
                        }
                    }
                    addBlock.clearBindings()
                    addBlock.bindLong(1, b.id)
                    addBlock.bindLong(2, gen)
                    addBlock.bindLong(3, street)
                    addBlock.bindString(4, b.line)
                    addBlock.bindDouble(5, b.lat)
                    addBlock.bindDouble(6, b.lng)
                    b.leftFrom?.let { addBlock.bindLong(7, it.toLong()) }
                    b.leftTo?.let { addBlock.bindLong(8, it.toLong()) }
                    b.leftParity?.let { addBlock.bindString(9, it) }
                    b.rightFrom?.let { addBlock.bindLong(10, it.toLong()) }
                    b.rightTo?.let { addBlock.bindLong(11, it.toLong()) }
                    b.rightParity?.let { addBlock.bindString(12, it) }
                    addBlock.executeInsert()
                }
            } finally {
                statements.forEach(SQLiteStatement::close)
            }
        }
    }

    /**
     * Delete the blocks inside the box that download [gen] did not send: the
     * server no longer has them under those ids. Only once the whole box has
     * arrived; blocks outside it are left to the boxes they are in.
     */
    fun purge(gen: Long, west: Double, south: Double, east: Double, north: Double) {
        if (!path.exists()) return
        db().inTransaction {
            compileStatement("DELETE FROM blocks WHERE gen <> ? AND lng BETWEEN ? AND ? AND lat BETWEEN ? AND ?").use {
                it.bindLong(1, gen)
                it.bindDouble(2, west)
                it.bindDouble(3, east)
                it.bindDouble(4, south)
                it.bindDouble(5, north)
                it.executeUpdateDelete()
            }
            dropUnused()
        }
    }

    /**
     * Keep only the blocks inside [boxes] (each west, south, east, north):
     * those of an area taken off the phone go, with the space they took.
     */
    fun retainWithin(boxes: List<List<Double>>) {
        if (!path.exists()) return
        val db = db()
        val gone = db.inTransaction {
            val sql = if (boxes.isEmpty()) "DELETE FROM blocks"
            else "DELETE FROM blocks WHERE NOT (" +
                boxes.joinToString(" OR ") { "(lng BETWEEN ? AND ? AND lat BETWEEN ? AND ?)" } + ")"
            compileStatement(sql).use { st ->
                boxes.forEachIndexed { i, b ->
                    st.bindDouble(i * 4 + 1, b[0])
                    st.bindDouble(i * 4 + 2, b[2])
                    st.bindDouble(i * 4 + 3, b[1])
                    st.bindDouble(i * 4 + 4, b[3])
                }
                st.executeUpdateDelete()
            }.also { if (it > 0) dropUnused() }
        }
        if (gone > 0) shrink(db)
    }

    /** Forget every block. Blocking: call it off the main thread. */
    fun clear() {
        if (!path.exists()) return
        val db = db()
        db.inTransaction {
            execSQL("DELETE FROM blocks")
            execSQL("DELETE FROM street_words")
            execSQL("DELETE FROM streets")
        }
        shrink(db)
    }

    /** Bytes on disk, the write-ahead log included. */
    fun storedBytes(): Long = listOf("", "-wal", "-shm").sumOf { File(path.path + it).length() }

    private fun db(): SQLiteDatabase {
        val db = helper.writableDatabase
        if (!worded) {
            synchronized(this) {
                if (!worded) {
                    reword(db)
                    worded = true
                }
            }
        }
        return db
    }

    /** Every street's words worked out again, when the word tables have
     *  changed since they were stored. */
    private fun reword(db: SQLiteDatabase) {
        val stored = db.rawQuery("SELECT value FROM meta WHERE key = 'words'", null).use {
            if (it.moveToFirst()) it.getString(0) else null
        }
        if (stored == WORDS) return
        // Read whole before writing: a cursor over a table being rewritten
        // can skip rows or meet them twice.
        val streets = db.rawQuery("SELECT id, name FROM streets", null).use { c ->
            buildList { while (c.moveToNext()) add(c.getLong(0) to c.getString(1)) }
        }
        db.inTransaction {
            execSQL("DELETE FROM street_words")
            compileStatement("UPDATE streets SET words = ? WHERE id = ?").use { count ->
                compileStatement("INSERT OR IGNORE INTO street_words (word, street) VALUES (?, ?)").use { add ->
                    for ((id, name) in streets) {
                        val words = OfflineCorners.words(name)
                        count.bindLong(1, words.size.toLong())
                        count.bindLong(2, id)
                        count.executeUpdateDelete()
                        for (word in words) {
                            add.bindString(1, word)
                            add.bindLong(2, id)
                            add.executeInsert()
                        }
                    }
                }
            }
            execSQL("INSERT OR REPLACE INTO meta (key, value) VALUES ('words', ?)", arrayOf(WORDS))
        }
    }

    /** Streets no block is on any more, and their words. */
    private fun SQLiteDatabase.dropUnused() {
        execSQL("DELETE FROM streets WHERE NOT EXISTS (SELECT 1 FROM blocks WHERE blocks.street = streets.id)")
        execSQL("DELETE FROM street_words WHERE NOT EXISTS (SELECT 1 FROM streets WHERE streets.id = street_words.street)")
    }

    /**
     * Give back the space deleted rows held. SQLite keeps it for rows to
     * come otherwise, and an area taken off the phone would go on costing
     * what it did.
     */
    private fun shrink(db: SQLiteDatabase) {
        db.execSQL("VACUUM")
        db.rawQuery("PRAGMA wal_checkpoint(TRUNCATE)", null).use { it.moveToFirst() }
    }

    private inline fun <T> SQLiteDatabase.inTransaction(block: SQLiteDatabase.() -> T): T {
        beginTransaction()
        try {
            return block().also { setTransactionSuccessful() }
        } finally {
            endTransaction()
        }
    }

    private fun Cursor.intOrNull(i: Int): Int? = if (isNull(i)) null else getInt(i)

    private fun Cursor.stringOrNull(i: Int): String? = if (isNull(i)) null else getString(i)

    companion object {
        const val NAME = "offline_ranges.db"

        /** The tables' shape. A change starts the database again: bump PackStore.PLACES_VERSION with it. */
        private const val VERSION = 1

        /**
         * How a name becomes its words ([OfflineCorners.words]): bump when that
         * code changes. A change to the word tables is seen without it, by
         * their fingerprint.
         */
        private const val WORD_RULES = 1
        private val WORDS = "$WORD_RULES:" + listOf(STREET_TYPES, STREET_DIRECTIONS, STREET_ABBREVIATIONS).toString().hashCode()

        private val SCHEMA = listOf(
            "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
            // `words`: how many words the street has, so "a street of these
            // words and no others" is all of them and that many.
            "CREATE TABLE streets (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, words INTEGER NOT NULL)",
            "CREATE TABLE street_words (word TEXT NOT NULL, street INTEGER NOT NULL, PRIMARY KEY (word, street)) WITHOUT ROWID",
            // `id` is the server's; `gen` the download that last sent it.
            "CREATE TABLE blocks (id INTEGER PRIMARY KEY, gen INTEGER NOT NULL, street INTEGER NOT NULL, " +
                "line TEXT NOT NULL, lat REAL NOT NULL, lng REAL NOT NULL, " +
                "lf INTEGER, lt INTEGER, lp TEXT, rf INTEGER, rt INTEGER, rp TEXT)",
            "CREATE INDEX blocks_street ON blocks (street)",
        )
    }
}
