// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.device.garmin

import nodomain.freeyourgadget.gadgetbridge.util.GB
import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * `GB.hexdump` was rewritten for speed, and it is not only for logs:
 * `CheckSums` turns file digests into hex with it. Any difference from the
 * `String.format("%02x")` it replaced would change those.
 */
class HexdumpTest {

    private fun formatted(bytes: ByteArray) = bytes.joinToString("") { String.format("%02x", it) }

    @Test
    fun every_byte_comes_out_as_format_wrote_it() {
        val all = ByteArray(256) { it.toByte() }
        assertEquals(formatted(all), GB.hexdump(all))
    }

    @Test
    fun an_offset_and_length_dump_only_that_part() {
        val bytes = byteArrayOf(0x00, 0x7f, 0x80.toByte(), 0xff.toByte(), 0x10)
        assertEquals("7f80ff", GB.hexdump(bytes, 1, 3))
        assertEquals("ff10", GB.hexdump(bytes, 3, 99))
        assertEquals("", GB.hexdump(bytes, 5, 2))
    }

    @Test
    fun nothing_dumps_as_empty() {
        assertEquals("", GB.hexdump(null))
        assertEquals("", GB.hexdump(ByteArray(0)))
    }
}
