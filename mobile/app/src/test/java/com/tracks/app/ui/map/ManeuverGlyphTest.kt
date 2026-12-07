// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.map

import android.app.Application
import android.graphics.Color
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import kotlin.math.abs
import kotlin.test.assertTrue

/**
 * Where each arrow's ink lands in its square, measured on the pixels the
 * car is sent. A host centres the bitmap, so ink off the middle shows up as
 * a turn card whose spacing changes from one turn to the next.
 */
@RunWith(RobolectricTestRunner::class)
@Config(application = Application::class, sdk = [34])
@GraphicsMode(GraphicsMode.Mode.NATIVE)
class ManeuverGlyphTest {

    private val glyphs: List<Pair<String, Boolean?>> = listOf(
        "depart", "straight", "continue", "turn_left", "turn_right", "turn_slight_left", "turn_slight_right",
        "turn_sharp_left", "turn_sharp_right", "keep_left", "keep_right", "off_ramp_left", "off_ramp_right",
        "u_turn_left", "u_turn_right", "arrive",
    ).map { it to null } + listOf("roundabout" to true, "roundabout" to false)

    private val px = 128

    /** `[left, top, right, bottom]` of the pixels with any ink, inclusive. */
    private fun inked(type: String, clockwise: Boolean?): IntArray {
        val bmp = ManeuverGlyph.bitmap(type, clockwise, px, Color.WHITE)
        var l = px; var t = px; var r = -1; var b = -1
        for (y in 0 until px) for (x in 0 until px) {
            if (Color.alpha(bmp.getPixel(x, y)) > 0) {
                l = minOf(l, x); t = minOf(t, y); r = maxOf(r, x); b = maxOf(b, y)
            }
        }
        return intArrayOf(l, t, r, b)
    }

    /**
     * Every arrow was drawn from the square's centre, so a left turn sat
     * against the left edge and a right turn against the right, and the
     * card's spacing changed with the turn.
     */
    @Test
    fun every_arrow_s_ink_sits_in_the_middle_of_its_square() {
        val off = glyphs.mapNotNull { (type, cw) ->
            val (l, t, r, b) = inked(type, cw)
            val dx = (l + r + 1) / 2.0 - px / 2.0
            val dy = (t + b + 1) / 2.0 - px / 2.0
            "$type/$cw is off the middle by ($dx, $dy) px".takeIf { abs(dx) > 2 || abs(dy) > 2 }
        }
        assertTrue(off.isEmpty(), off.joinToString("\n"))
    }

    /** A straight arrow's round tail ran past the bottom edge and was cut flat. */
    @Test
    fun no_arrow_is_cut_off_at_the_edge() {
        val cut = glyphs.mapNotNull { (type, cw) ->
            val (l, t, r, b) = inked(type, cw)
            "$type/$cw touches the edge: $l $t $r $b".takeIf { l == 0 || t == 0 || r == px - 1 || b == px - 1 }
        }
        assertTrue(cut.isEmpty(), cut.joinToString("\n"))
    }

    /** The measured ink and the drawn ink agree, or the centring would aim at the wrong place. */
    @Test
    fun the_ink_reckoned_from_the_strokes_is_the_ink_drawn() {
        val wrong = glyphs.mapNotNull { (type, cw) ->
            val marks = ManeuverGlyph.marks(type, cw)
            val shift = ManeuverGlyph.centring(marks)
            val (l, t, r, b) = ManeuverGlyph.ink(marks)
            val reckoned = listOf(l + shift.x, t + shift.y, r + shift.x, b + shift.y).map { it * px }
            val drawn = inked(type, cw).let { listOf(it[0], it[1], it[2] + 1, it[3] + 1) }
            val gap = reckoned.zip(drawn).maxOf { (a, d) -> abs(a - d) }
            "$type/$cw: reckoned $reckoned, drawn $drawn".takeIf { gap > 2 }
        }
        assertTrue(wrong.isEmpty(), wrong.joinToString("\n"))
    }
}
