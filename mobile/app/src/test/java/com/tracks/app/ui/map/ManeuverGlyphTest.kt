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
import com.tracks.core.nav.Maneuver
import kotlin.math.abs
import kotlin.test.assertEquals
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

    private val glyphs: List<Maneuver> = listOf(
        "depart", "straight", "continue", "turn_left", "turn_right", "turn_slight_left", "turn_slight_right",
        "turn_sharp_left", "turn_sharp_right", "keep_left", "keep_right", "off_ramp_left", "off_ramp_right",
        "u_turn_left", "u_turn_right", "arrive",
    ).map { Maneuver(it) } + listOf(
        Maneuver("roundabout", clockwise = true), Maneuver("roundabout", clockwise = false),
        Maneuver("roundabout", exit = 1, angle = 85), Maneuver("roundabout", exit = 2, angle = 2),
        Maneuver("roundabout", exit = 3, angle = -88), Maneuver("roundabout", exit = 4, angle = -170),
        Maneuver("roundabout", exit = 2, angle = -5, clockwise = true), Maneuver("roundabout", exit = 5),
    )

    private val px = 128

    /** `[left, top, right, bottom]` of the pixels with any ink, inclusive. */
    private fun inked(m: Maneuver): IntArray {
        val bmp = ManeuverGlyph.bitmap(m, px, Color.WHITE)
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
        val off = glyphs.mapNotNull { m ->
            val (l, t, r, b) = inked(m)
            val dx = (l + r + 1) / 2.0 - px / 2.0
            val dy = (t + b + 1) / 2.0 - px / 2.0
            "$m is off the middle by ($dx, $dy) px".takeIf { abs(dx) > 2 || abs(dy) > 2 }
        }
        assertTrue(off.isEmpty(), off.joinToString("\n"))
    }

    /** A straight arrow's round tail ran past the bottom edge and was cut flat. */
    @Test
    fun no_arrow_is_cut_off_at_the_edge() {
        val cut = glyphs.mapNotNull { m ->
            val (l, t, r, b) = inked(m)
            "$m touches the edge: $l $t $r $b".takeIf { l == 0 || t == 0 || r == px - 1 || b == px - 1 }
        }
        assertTrue(cut.isEmpty(), cut.joinToString("\n"))
    }

    /** The measured ink and the drawn ink agree, or the centring would aim at the wrong place. */
    @Test
    fun the_ink_reckoned_from_the_strokes_is_the_ink_drawn() {
        val wrong = glyphs.mapNotNull { m ->
            val marks = ManeuverGlyph.marks(m.type, m.clockwise, m.exit, m.angle)
            val shift = ManeuverGlyph.centring(marks)
            val (l, t, r, b) = ManeuverGlyph.ink(marks)
            val reckoned = listOf(l + shift.x, t + shift.y, r + shift.x, b + shift.y).map { it * px }
            val drawn = inked(m).let { listOf(it[0], it[1], it[2] + 1, it[3] + 1) }
            val gap = reckoned.zip(drawn).maxOf { (a, d) -> abs(a - d) }
            "$m: reckoned $reckoned, drawn $drawn".takeIf { gap > 2 }
        }
        assertTrue(wrong.isEmpty(), wrong.joinToString("\n"))
    }

    /**
     * "Third exit" has to look like it: two exits passed, then the road out.
     * The icon was one ring and an arrow, the same for every exit.
     */
    @Test
    fun a_roundabout_shows_each_exit_passed_before_the_one_taken() {
        for (n in 1..5) {
            val stubs = ManeuverGlyph.marks("roundabout", false, n, null)
                .count { it is ManeuverGlyph.Line && it.faint }
            assertEquals(n - 1, stubs, "exit $n")
        }
    }

    /**
     * The exit taken leaves the ring the way the road does: a right turn on
     * the right, straight on at the top, a left on the left — and mirrored
     * where traffic keeps left, where the ring is driven the other way.
     */
    @Test
    fun the_exit_taken_points_the_way_the_road_leaves() {
        fun tip(exit: Int, angle: Int, cw: Boolean): ManeuverGlyph.Pt {
            val way = ManeuverGlyph.marks("roundabout", cw, exit, angle)
                .filterIsInstance<ManeuverGlyph.Line>().first { !it.faint && it.points.size > 3 }
            return way.points.last()
        }
        // Measured from the ring's centre, which sits a little below the
        // glyph's so a head pointing straight on stays inside the box.
        val c = ManeuverGlyph.Pt(0.5f, 0.56f)
        val right = tip(1, 90, false)
        assertTrue(right.x - c.x > 0.3f && abs(right.y - c.y) < 0.05f, "right: $right")
        val ahead = tip(2, 0, false)
        assertTrue(c.y - ahead.y > 0.3f && abs(ahead.x - c.x) < 0.05f, "ahead: $ahead")
        val left = tip(3, -90, false)
        assertTrue(c.x - left.x > 0.3f && abs(left.y - c.y) < 0.05f, "left: $left")
        // Keeping left, a left turn is the first exit and stays on the left.
        val leftCw = tip(1, -90, true)
        assertTrue(c.x - leftCw.x > 0.3f, "left, clockwise: $leftCw")
    }
}
