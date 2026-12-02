// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.core.crypto

import javax.crypto.SecretKeyFactory
import javax.crypto.spec.PBEKeySpec
import kotlin.test.Test
import kotlin.test.assertContentEquals
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith

/**
 * The key handed to SQLCipher has to be exactly the one SQLCipher would have
 * derived from the passphrase: one bit off and every existing database on
 * every phone reads as "file is not a database". The phone checks a derived
 * key against the file before using it, so an error here would only cost the
 * speed-up, but these tests check it here first.
 */
class SqlCipherKeyTest {

    private fun hex(s: String) = s.chunked(2).map { it.toInt(16).toByte() }.toByteArray()

    /** The published PBKDF2-HMAC-SHA512 vectors ("password", "salt"). */
    @Test
    fun `the derivation matches the published PBKDF2-HMAC-SHA512 vectors`() {
        val p = "password".toByteArray()
        val s = "salt".toByteArray()
        assertContentEquals(
            hex("867f70cf1ade02cff3752599a3a53dc4af34c7a669815ae5d513554e1c8cf252c02d470a285a0501bad999bfe943c08f050235d7d68b1da55e63f73b60a57fce"),
            SqlCipherKey.derive(p, s, iterations = 1, length = 64),
        )
        assertContentEquals(
            hex("e1d9c16aa681708a45f5c7c4e215ceb66e011a2e9f0040713f18aefdb866d53cf76cab2868a39b9f7840edce4fef5a82be67335c77a6068e04112754f27ccf4e"),
            SqlCipherKey.derive(p, s, iterations = 2, length = 64),
        )
    }

    /** And Java's own, for a password Java can take, across more than one block. */
    @Test
    fun `the derivation matches the JDK's for an ASCII passphrase`() {
        val password = "correct horse battery staple"
        val salt = ByteArray(16) { (it * 7 + 3).toByte() }
        val jdk = SecretKeyFactory.getInstance("PBKDF2WithHmacSHA512")
            .generateSecret(PBEKeySpec(password.toCharArray(), salt, 1000, 80 * 8)).encoded
        assertContentEquals(jdk, SqlCipherKey.derive(password.toByteArray(), salt, iterations = 1000, length = 80))
    }

    @Test
    fun `the raw key is the form SQLCipher reads as key and salt`() {
        val raw = SqlCipherKey.rawKey(ByteArray(32) { it.toByte() }, ByteArray(16) { 0xff.toByte() }).toString(Charsets.US_ASCII)
        // 2 + 64 + 32 + 1: the length SQLCipher checks to tell a raw key with salt from a passphrase.
        assertEquals(99, raw.length)
        assertEquals("x'000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f" + "ff".repeat(16) + "'", raw)
    }

    @Test
    fun `a raw key of the wrong size is refused`() {
        assertFailsWith<IllegalArgumentException> { SqlCipherKey.rawKey(ByteArray(16), ByteArray(16)) }
    }
}
