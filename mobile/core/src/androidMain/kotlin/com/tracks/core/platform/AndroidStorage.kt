// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.core.platform

import android.content.Context
import android.content.SharedPreferences
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey
import androidx.sqlite.db.SupportSQLiteDatabase
import app.cash.sqldelight.db.SqlDriver
import app.cash.sqldelight.driver.android.AndroidSqliteDriver
import com.tracks.core.api.DeviceKeyCredential
import com.tracks.core.api.StoredSession
import com.tracks.core.api.TokenStore
import com.tracks.core.replica.TracksSchema
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import net.zetetic.database.sqlcipher.SupportOpenHelperFactory
import java.security.SecureRandom
import com.tracks.core.crypto.SqlCipherKey
import android.util.Base64

/**
 * The Android side of storage: an encrypted database and a Keystore-backed
 * place to keep credentials.
 *
 * Both matter for the same reason. The offline mirror holds decrypted GPS that
 * the server deliberately never stores in the clear, and the device secret
 * decrypts a user's entire history. Left in plain files they would make the
 * phone the weakest link in a system built around per-user envelope encryption
 * — which would be a strange thing to do right after building that system.
 */

private const val PREFS_NAME = "tracks_session"
private const val KEY_ACCESS = "access_token"
private const val KEY_REFRESH = "refresh_token"
private const val KEY_DEVICE_ID = "device_key_id"
private const val KEY_DEVICE_SECRET = "device_key_secret"
private const val KEY_AGENT_TOKEN = "agent_token"
private const val KEY_DB_PASSPHRASE = "db_passphrase"
private const val KEY_DB_RAW_KEY = "db_raw_key"

/**
 * Credentials in `EncryptedSharedPreferences`, whose master key lives in the
 * Android Keystore.
 *
 * EncryptedSharedPreferences rather than raw Keystore calls because it is the
 * platform's own answer to this problem and gets the parts that are easy to get
 * wrong — key rotation, IV handling, AEAD — right by default. The master key is
 * hardware-backed where the device offers it.
 *
 * Not marked `setUserAuthenticationRequired`: that would make every background
 * sync fail while the phone is locked in a pocket, which is precisely when this
 * app needs to work. The trade is deliberate and is the one the user asked for
 * when they said a weekly password prompt was unacceptable; the mitigation is
 * that a lost device is revoked server-side, which a password cannot be.
 */
class AndroidTokenStore(context: Context) : TokenStore {

    private val prefs: SharedPreferences by lazy {
        val masterKey = MasterKey.Builder(context.applicationContext)
            .setKeyScheme(MasterKey.KeyScheme.AES256_GCM)
            .build()
        EncryptedSharedPreferences.create(
            context.applicationContext,
            PREFS_NAME,
            masterKey,
            EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
            EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM,
        )
    }

    override suspend fun load(): StoredSession = withContext(Dispatchers.IO) {
        val deviceId = prefs.getInt(KEY_DEVICE_ID, -1)
        val deviceSecret = prefs.getString(KEY_DEVICE_SECRET, null)
        StoredSession(
            accessToken = prefs.getString(KEY_ACCESS, null),
            refreshToken = prefs.getString(KEY_REFRESH, null),
            deviceKey = if (deviceId >= 0 && deviceSecret != null) {
                DeviceKeyCredential(deviceId, deviceSecret)
            } else null,
            agentToken = prefs.getString(KEY_AGENT_TOKEN, null),
        )
    }

    override suspend fun save(session: StoredSession) = withContext(Dispatchers.IO) {
        prefs.edit().apply {
            putStringOrRemove(KEY_ACCESS, session.accessToken)
            putStringOrRemove(KEY_REFRESH, session.refreshToken)
            putStringOrRemove(KEY_AGENT_TOKEN, session.agentToken)
            val key = session.deviceKey
            if (key != null) {
                putInt(KEY_DEVICE_ID, key.id)
                putString(KEY_DEVICE_SECRET, key.secret)
            } else {
                remove(KEY_DEVICE_ID)
                remove(KEY_DEVICE_SECRET)
            }
        }.apply()
    }

    override suspend fun clear() = withContext(Dispatchers.IO) {
        // Deliberately not clearing the database passphrase: it lives here too,
        // and wiping it on logout would strand an encrypted database nobody can
        // open. The caller deletes the database itself if it wants that.
        //
        // The agent token IS cleared, and has to be: it uploads on behalf of the
        // account that just signed out, and it needs no session to keep doing so.
        prefs.edit()
            .remove(KEY_ACCESS)
            .remove(KEY_REFRESH)
            .remove(KEY_DEVICE_ID)
            .remove(KEY_DEVICE_SECRET)
            .remove(KEY_AGENT_TOKEN)
            .apply()
    }

    private fun SharedPreferences.Editor.putStringOrRemove(key: String, value: String?) {
        if (value == null) remove(key) else putString(key, value)
    }
}

/**
 * Opens the offline mirror through SQLCipher.
 *
 * The passphrase is 32 random bytes generated on first run and kept in the same
 * Keystore-backed preferences as the credentials — so the database is readable
 * only by this app on this device, and an extracted database file is inert.
 *
 * SQLCipher is handed the key it would derive from that passphrase rather than
 * the passphrase itself, so that each connection it opens skips the slow
 * derivation; see [SqlCipherKey] for why, and [key] for how.
 */
object EncryptedDatabase {

    private const val DB_NAME = "tracks.db"
    private const val TAG = "EncryptedDatabase"

    fun driver(context: Context): SqlDriver {
        System.loadLibrary("sqlcipher")
        val factory = SupportOpenHelperFactory(key(context))
        return AndroidSqliteDriver(
            // Not TracksDb.Schema: the version and the migrations are kept by
            // hand, starting from the 1.0.0 baseline. See TracksSchema.
            schema = TracksSchema,
            context = context.applicationContext,
            name = DB_NAME,
            factory = factory,
            // Write-ahead logging, so readers are not locked out while a
            // writer works. Without it SQLite hands out one connection: a
            // first sync's history import then blocks every screen's reads,
            // and a read on the main thread becomes "app not responding".
            callback = object : AndroidSqliteDriver.Callback(TracksSchema) {
                override fun onConfigure(db: SupportSQLiteDatabase) {
                    db.enableWriteAheadLogging()
                }
            },
        )
    }

    /**
     * Deletes the whole database: the mirror, which re-syncs, but also the
     * outbox and the replica's synced rows (Replica.sq), which may hold edits
     * the server has not seen — and, for a phone with no server, the only
     * copy. Callers must mean that.
     */
    fun delete(context: Context) {
        context.applicationContext.deleteDatabase(DB_NAME)
        // Its salt went with it; the next database gets a salt, and so a
        // key, of its own.
        prefs(context).edit().remove(KEY_DB_RAW_KEY).commit()
    }

    /**
     * What to open the database with: the raw key when it is known to open
     * this file, the passphrase otherwise.
     *
     * - **Remembered:** the raw key worked out on an earlier start.
     * - **A new database** (no file and no write-ahead log): a fresh salt, and
     *   the key derived from the passphrase with it. SQLCipher writes that salt into the new file, so
     *   the key can be derived again from the file if it is ever lost.
     * - **An existing database without one** (an install from before this):
     *   the key derived from the passphrase and the salt at the head of the
     *   file. It is used only after it has opened the file read-only and read
     *   from it. Otherwise the passphrase is used, as before: slower, never
     *   wrong.
     *
     * Deriving takes as long as one connection used to, on the first start
     * after an update; every connection after that opens without it.
     */
    private fun key(context: Context): ByteArray {
        val prefs = prefs(context)
        prefs.getString(KEY_DB_RAW_KEY, null)?.let { return it.toByteArray(Charsets.US_ASCII) }
        val passphrase = passphrase(prefs)
        val file = context.applicationContext.getDatabasePath(DB_NAME)
        val wal = java.io.File(file.path + "-wal")
        if (!file.exists() && !wal.exists()) {
            val salt = ByteArray(SqlCipherKey.SALT_BYTES).also { SecureRandom().nextBytes(it) }
            val raw = SqlCipherKey.rawKey(SqlCipherKey.derive(passphrase, salt), salt)
            // commit(), not apply(): this has to be on disk before the file it
            // opens is, or a crash in between leaves a database whose key is
            // only in memory. (It could still be derived again from the
            // passphrase and the file's salt, but nothing has to.)
            prefs.edit().putString(KEY_DB_RAW_KEY, raw.toString(Charsets.US_ASCII)).commit()
            return raw
        }
        // The salt is the head of page one. A database too new to have been
        // checkpointed can have page one only in its write-ahead log; that
        // one keeps the passphrase rather than guess.
        if (file.length() < SqlCipherKey.SALT_BYTES) return passphrase
        val salt = file.inputStream().use { input -> ByteArray(SqlCipherKey.SALT_BYTES).also { input.read(it) } }
        val raw = SqlCipherKey.rawKey(SqlCipherKey.derive(passphrase, salt), salt)
        if (!opens(file, raw)) {
            android.util.Log.w(TAG, "the derived key does not open the database; using the passphrase")
            return passphrase
        }
        prefs.edit().putString(KEY_DB_RAW_KEY, raw.toString(Charsets.US_ASCII)).apply()
        return raw
    }

    /** Whether [key] opens [file] and reads from it. Read-only, so a wrong key can change nothing. */
    private fun opens(file: java.io.File, key: ByteArray): Boolean = try {
        net.zetetic.database.sqlcipher.SQLiteDatabase.openDatabase(
            file.path, key, null, net.zetetic.database.sqlcipher.SQLiteDatabase.OPEN_READONLY, null, null,
        ).use { db -> db.rawQuery("SELECT count(*) FROM sqlite_master", emptyArray<String>()).use { it.moveToFirst() } }
    } catch (e: Exception) {
        android.util.Log.w(TAG, "checking the derived key", e)
        false
    }

    private fun prefs(context: Context): SharedPreferences {
        val masterKey = MasterKey.Builder(context.applicationContext)
            .setKeyScheme(MasterKey.KeyScheme.AES256_GCM)
            .build()
        return EncryptedSharedPreferences.create(
            context.applicationContext,
            PREFS_NAME,
            masterKey,
            EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
            EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM,
        )
    }

    private fun passphrase(prefs: SharedPreferences): ByteArray {
        prefs.getString(KEY_DB_PASSPHRASE, null)?.let {
            return Base64.decode(it, Base64.NO_WRAP)
        }
        val fresh = ByteArray(32).also { SecureRandom().nextBytes(it) }
        prefs.edit()
            .putString(KEY_DB_PASSPHRASE, Base64.encodeToString(fresh, Base64.NO_WRAP))
            .commit()
        return fresh
    }
}

/**
 * The music server login, kept on the phone.
 *
 * The phone talks to the music server itself (see `SubsonicClient`), so the
 * login lives here rather than on the Tracks server, and works with no Tracks
 * server at all. The password has to be recoverable — Subsonic's token is
 * derived from it per request, and the watch app is handed it to log in by
 * itself — so it is encrypted, not hashed: the same Keystore-backed
 * preferences as [AndroidTokenStore], in a file of its own so signing out of
 * Tracks does not also sign out of music.
 */
class MusicLoginStore(context: Context) {

    data class Login(val url: String, val username: String, val password: String)

    private val prefs: SharedPreferences by lazy {
        val masterKey = MasterKey.Builder(context.applicationContext)
            .setKeyScheme(MasterKey.KeyScheme.AES256_GCM)
            .build()
        EncryptedSharedPreferences.create(
            context.applicationContext,
            "tracks_music_login",
            masterKey,
            EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
            EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM,
        )
    }

    suspend fun load(): Login? = withContext(Dispatchers.IO) {
        val url = prefs.getString("url", null)
        val username = prefs.getString("username", null)
        val password = prefs.getString("password", null)
        if (url != null && username != null && password != null) Login(url, username, password) else null
    }

    suspend fun save(login: Login) = withContext(Dispatchers.IO) {
        prefs.edit()
            .putString("url", login.url)
            .putString("username", login.username)
            .putString("password", login.password)
            .commit()
        Unit
    }

    suspend fun clear() = withContext(Dispatchers.IO) {
        prefs.edit().clear().commit()
        Unit
    }
}
