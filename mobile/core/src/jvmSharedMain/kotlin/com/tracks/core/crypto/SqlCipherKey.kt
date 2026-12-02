// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.core.crypto

import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

/**
 * The key SQLCipher derives from a passphrase, worked out once here, so it can
 * be handed to SQLCipher ready-made.
 *
 * ## Why
 *
 * Given a passphrase, SQLCipher 4 runs PBKDF2-HMAC-SHA512 over it, 256,000
 * rounds, with the 16-byte salt stored at the start of the database file. It
 * does that **for every connection it opens**, and in write-ahead mode the
 * pool opens up to ten. Profiling a cold start on a Pixel 6 Pro found about
 * five seconds of CPU across the background threads in that derivation alone,
 * as each screen's first query opened a connection of its own. That was slow
 * to start and a drain on the battery every time Android restarted the
 * process.
 *
 * SQLCipher also takes a raw key: `x'<64 hex key><32 hex salt>'`. It then
 * skips the derivation and uses the key as is. Given the key it would have
 * derived and the file's own salt, it opens the same database the passphrase
 * did, byte for byte. Nothing is re-encrypted and nothing needs migrating.
 *
 * ## Why this is no weaker
 *
 * The derivation exists to slow down guessing a *human* passphrase. This one
 * is 32 random bytes from `SecureRandom` that no person chose, and the derived
 * key is kept beside it, in the same Keystore-encrypted preferences. Anyone
 * who can read one can read the other. The passphrase stays the root secret:
 * the derived key is a cache of it, and can always be derived again from the
 * passphrase and the salt in the file.
 */
object SqlCipherKey {

    /** SQLCipher 4's defaults: PBKDF2-HMAC-SHA512, 256,000 rounds, a 32-byte key and a 16-byte salt. */
    const val ITERATIONS = 256_000
    const val KEY_BYTES = 32
    const val SALT_BYTES = 16

    /**
     * PBKDF2-HMAC-SHA512 of [passphrase] and [salt]: the key SQLCipher derives
     * itself.
     *
     * Written out rather than taken from `SecretKeyFactory`: Java's PBKDF2
     * takes the password as `char[]` and encodes it as UTF-8, and this
     * passphrase is random bytes, which are not valid UTF-8. SQLCipher uses the
     * bytes as they are, so this does too.
     */
    fun derive(passphrase: ByteArray, salt: ByteArray, iterations: Int = ITERATIONS, length: Int = KEY_BYTES): ByteArray {
        require(passphrase.isNotEmpty()) { "empty passphrase" }
        val mac = Mac.getInstance("HmacSHA512").apply { init(SecretKeySpec(passphrase, "HmacSHA512")) }
        val out = ByteArray(length)
        var block = 1
        var filled = 0
        while (filled < length) {
            mac.update(salt)
            mac.update(byteArrayOf((block ushr 24).toByte(), (block ushr 16).toByte(), (block ushr 8).toByte(), block.toByte()))
            var u = mac.doFinal()
            val t = u.copyOf()
            repeat(iterations - 1) {
                u = mac.doFinal(u)
                for (i in t.indices) t[i] = (t[i].toInt() xor u[i].toInt()).toByte()
            }
            val n = minOf(t.size, length - filled)
            t.copyInto(out, filled, 0, n)
            filled += n
            block++
        }
        return out
    }

    /** The raw-key form SQLCipher reads as a key and salt to use as they are: `x'<key hex><salt hex>'`. */
    fun rawKey(key: ByteArray, salt: ByteArray): ByteArray {
        require(key.size == KEY_BYTES && salt.size == SALT_BYTES) { "a raw key is $KEY_BYTES bytes of key and $SALT_BYTES of salt" }
        return ("x'" + hex(key) + hex(salt) + "'").toByteArray(Charsets.US_ASCII)
    }

    private fun hex(bytes: ByteArray): String = bytes.joinToString("") { "%02x".format(it) }
}
