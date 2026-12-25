// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.map

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Path
import kotlin.math.cos
import kotlin.math.sin

/**
 * A maneuver as a drawn arrow: a stem that bends by the turn's angle, a hook
 * for a U-turn, a ring for a roundabout, a target for the arrival. Drawn
 * rather than taken from an icon set: the app carries the core icons only,
 * which have no turns.
 *
 * On a plain Android [Canvas], so one drawing serves the phone (the
 * directions card and the navigation banner, through Compose's native
 * canvas) and the car, which takes icons as bitmaps. Two copies of the same
 * arrows would drift, and a turn the phone and the car draw differently is
 * the kind of disagreement nobody can work out at a junction.
 */
object ManeuverGlyph {

    /**
     * Draw [type] into the square from (0, 0) to ([size], [size]), its ink
     * centred in the square ([centring]).
     */
    fun draw(
        canvas: Canvas, type: String, clockwise: Boolean?, size: Float, color: Int,
        exit: Int? = null, angle: Int? = null,
    ) {
        val marks = marks(type, clockwise, exit, angle)
        val shift = centring(marks)
        val stroke = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            this.color = color
            style = Paint.Style.STROKE
            strokeWidth = size * STROKE
            strokeCap = Paint.Cap.ROUND
            strokeJoin = Paint.Join.ROUND
        }
        val fill = Paint(stroke).apply { style = Paint.Style.FILL }
        // The roads not taken: the same colour, faded, and thinner, so the
        // way to drive stands out from them however the host tints the icon.
        val faint = Paint(stroke).apply {
            alpha = (android.graphics.Color.alpha(color) * FAINT_ALPHA).toInt()
            strokeWidth = size * FAINT_STROKE
        }
        fun x(p: Pt) = (p.x + shift.x) * size
        fun y(p: Pt) = (p.y + shift.y) * size
        // Faint first, so the way taken is drawn over the ring it crosses.
        for (m in marks.sortedBy { !it.faint }) when (m) {
            is Line -> canvas.drawPath(
                Path().apply {
                    moveTo(x(m.points[0]), y(m.points[0]))
                    for (p in m.points.drop(1)) lineTo(x(p), y(p))
                },
                if (m.faint) faint else stroke,
            )
            is Ring -> canvas.drawCircle(x(m.c), y(m.c), m.r * size, if (m.filled) fill else if (m.faint) faint else stroke)
        }
    }

    /** [type] on a transparent square bitmap [px] wide, for the car's turn card. */
    fun bitmap(type: String, clockwise: Boolean?, px: Int, color: Int, exit: Int? = null, angle: Int? = null): Bitmap =
        Bitmap.createBitmap(px, px, Bitmap.Config.ARGB_8888).also {
            draw(Canvas(it), type, clockwise, px.toFloat(), color, exit, angle)
        }

    /** [m] as [bitmap] draws it: what keys a cache of drawn arrows. */
    fun bitmap(m: com.tracks.core.nav.Maneuver, px: Int, color: Int): Bitmap =
        bitmap(m.type, m.clockwise, px, color, m.exit, m.angle)

    /** The stroke's width, as a share of the square. */
    internal const val STROKE = 0.12f

    /** The faded strokes' opacity and width, against the way taken. */
    private const val FAINT_ALPHA = 0.4f
    internal const val FAINT_STROKE = 0.07f

    internal data class Pt(val x: Float, val y: Float)

    /**
     * One stroke of a glyph, in the unit square: a line through its points,
     * or a circle. A [faint] one is a road not taken.
     */
    internal sealed interface Mark { val faint: Boolean }
    internal data class Line(val points: List<Pt>, override val faint: Boolean = false) : Mark
    internal data class Ring(val c: Pt, val r: Float, val filled: Boolean = false, override val faint: Boolean = false) : Mark

    /**
     * [type] as strokes in the unit square, before centring. Described
     * rather than drawn straight onto the canvas so that [ink] measures the
     * very strokes [draw] makes.
     */
    internal fun marks(type: String, clockwise: Boolean?, exit: Int? = null, angle: Int? = null): List<Mark> = when {
        type == "arrive" -> listOf(Ring(Pt(0.5f, 0.5f), 0.3f), Ring(Pt(0.5f, 0.5f), 0.1f, filled = true))
        type == "roundabout" -> roundabout(clockwise == true, exit, angle)
        type.startsWith("u_turn") -> {
            val left = type.endsWith("left")
            val x0 = if (left) 0.7f else 0.3f
            val x1 = if (left) 0.3f else 0.7f
            listOf(
                Line(
                    listOf(Pt(x0, 0.9f)) +
                        cubic(Pt(x0, 0.4f), Pt(x0, 0.05f), Pt(x1, 0.05f), Pt(x1, 0.4f)) +
                        Pt(x1, 0.65f),
                ),
                Line(
                    listOf(
                        Pt(if (left) 0.15f else 0.55f, 0.5f),
                        Pt(if (left) 0.3f else 0.7f, 0.7f),
                        Pt(if (left) 0.45f else 0.85f, 0.5f),
                    ),
                ),
            )
        }
        else -> arrow(angleOf(type))
    }

    /**
     * A roundabout as the car's own navigation draws one: the ring faint,
     * the way in from the bottom, round the ring the way traffic goes, and
     * out at the exit taken, in full; a faint stub for each exit passed on
     * the way, so "third exit" shows as two stubs and then the road out.
     *
     * The exit taken sits at its real angle (BRouter's turn angle, the way
     * out against the way in). BRouter says only which exit and that angle,
     * not where the exits passed leave the ring, so those are spaced evenly
     * between the way in and the way out; and it says nothing of the exits
     * after the one taken, so none are drawn rather than some invented.
     * Without an angle the exit is placed by its number, a quarter turn
     * each, as at a four-way roundabout.
     *
     * Positions are in degrees clockwise from the top of the square. Driving
     * on the right the ring is driven anticlockwise, so from the way in at
     * the bottom the first exits come on the right; on the left, mirrored.
     */
    private fun roundabout(clockwise: Boolean, exit: Int?, angle: Int?): List<Mark> {
        // Below centre, so an exit straight on keeps its head inside the box.
        val c = Pt(0.5f, 0.56f)
        val r = RING
        val n = (exit ?: 1).coerceIn(1, MAX_EXITS)
        // How far round the ring the exit is from the way in, 0..360. [angle]
        // is the road out against the road in, measured on the route
        // (DirectionSteps.roundaboutTurn): 0 straight on is half way round.
        // Without it, the exits are taken as a quarter apart.
        val turn = angle?.let { if (clockwise) 180f + it else 180f - it }
            ?: (90f * n).coerceAtMost(315f)
        // Never at the way in itself: a way back out beside the way in is
        // drawn at 315, far enough round that the two legs stay apart. And
        // far enough round for the exits passed to show as exits, on a ring
        // whose roads leave unevenly.
        val travel = turn.coerceIn(30f * n, 315f)
        fun pos(t: Float) = if (clockwise) t - 180f else 180f - t
        fun at(deg: Float, radius: Float) = Pt(
            (c.x + radius * sin(Math.toRadians(deg.toDouble()))).toFloat(),
            (c.y - radius * cos(Math.toRadians(deg.toDouble()))).toFloat(),
        )
        val marks = mutableListOf<Mark>(Ring(c, r, faint = true))
        for (k in 1 until n) {
            val d = pos(travel * k / n)
            marks += Line(listOf(at(d, r), at(d, r + STUB)), faint = true)
        }
        val out = pos(travel)
        val arc = (0..ARC_STEPS).map { i -> at(pos(travel * i / ARC_STEPS), r) }
        marks += Line(listOf(Pt(0.5f, 0.95f)) + arc + at(out, r + EXIT))
        // The head, turned to point out along the exit.
        val tip = at(out, r + EXIT + 0.02f)
        marks += Line(listOf(head(tip, out, -1f), tip, head(tip, out, 1f)))
        return marks
    }

    /** One side of an arrowhead at [tip], pointing [deg] clockwise from up. */
    private fun head(tip: Pt, deg: Float, side: Float): Pt {
        val a = Math.toRadians((deg + 180f + side * 40f).toDouble())
        return Pt((tip.x + HEAD * sin(a)).toFloat(), (tip.y - HEAD * cos(a)).toFloat())
    }

    private const val RING = 0.15f
    private const val STUB = 0.13f
    private const val EXIT = 0.21f
    private const val HEAD = 0.12f
    private const val ARC_STEPS = 24
    private const val MAX_EXITS = 8

    internal fun angleOf(type: String): Float = when (type) {
        "turn_left" -> -90f
        "turn_right" -> 90f
        "turn_slight_left", "keep_left", "off_ramp_left" -> -40f
        "turn_slight_right", "keep_right", "off_ramp_right" -> 40f
        "turn_sharp_left" -> -135f
        "turn_sharp_right" -> 135f
        else -> 0f
    }

    /** A stem up from the bottom to the centre, then a head turned by [angle] degrees, clockwise. */
    private fun arrow(angle: Float, stemFrom: Float = 0.95f): List<Mark> {
        val turn = { p: Pt -> rotated(p, angle) }
        return listOf(
            Line(listOf(Pt(0.5f, stemFrom), Pt(0.5f, 0.5f), turn(Pt(0.5f, 0.12f)))),
            Line(listOf(Pt(0.32f, 0.3f), Pt(0.5f, 0.1f), Pt(0.68f, 0.3f)).map(turn)),
        )
    }

    /** [p] turned [deg] degrees clockwise on screen (y down) about the centre, as `Canvas.rotate` turns. */
    private fun rotated(p: Pt, deg: Float): Pt {
        val a = Math.toRadians(deg.toDouble())
        val dx = p.x - 0.5
        val dy = p.y - 0.5
        return Pt((0.5 + dx * cos(a) - dy * sin(a)).toFloat(), (0.5 + dx * sin(a) + dy * cos(a)).toFloat())
    }

    /** A cubic Bézier as a run of points from [a] to [d], fine enough that no corner shows. */
    private fun cubic(a: Pt, b: Pt, c: Pt, d: Pt): List<Pt> = (0..CURVE_STEPS).map { i ->
        val t = i.toFloat() / CURVE_STEPS
        val u = 1 - t
        Pt(
            u * u * u * a.x + 3 * u * u * t * b.x + 3 * u * t * t * c.x + t * t * t * d.x,
            u * u * u * a.y + 3 * u * u * t * b.y + 3 * u * t * t * c.y + t * t * t * d.y,
        )
    }

    private const val CURVE_STEPS = 16

    /**
     * Where [marks]' ink falls, `[left, top, right, bottom]` in the unit
     * square. Joins and caps are round, so a line's ink is its points grown
     * by half the stroke.
     */
    internal fun ink(marks: List<Mark>): FloatArray {
        var l = Float.MAX_VALUE
        var t = Float.MAX_VALUE
        var r = -Float.MAX_VALUE
        var b = -Float.MAX_VALUE
        fun grow(x: Float, y: Float, by: Float) {
            l = minOf(l, x - by); t = minOf(t, y - by); r = maxOf(r, x + by); b = maxOf(b, y + by)
        }
        for (m in marks) when (m) {
            is Line -> m.points.forEach { grow(it.x, it.y, (if (m.faint) FAINT_STROKE else STROKE) / 2) }
            is Ring -> grow(m.c.x, m.c.y, m.r + if (m.filled) 0f else (if (m.faint) FAINT_STROKE else STROKE) / 2)
        }
        return floatArrayOf(l, t, r, b)
    }

    /**
     * How far to move [marks] so their ink sits in the middle of the square.
     *
     * Every arrow is drawn from the square's centre, so a turn's ink sat in
     * one corner of it: a left turn hard against the left edge and low, a
     * right turn against the right, and a straight arrow's tail cut off at
     * the bottom. A host centres the bitmap, not the ink, so the space
     * between the arrow, the card's edge and the distance beside it changed
     * from turn to turn. Moved, not scaled: scaling each to fill the square
     * would change the stroke's weight from one turn to the next instead.
     */
    internal fun centring(marks: List<Mark>): Pt {
        val (l, t, r, b) = ink(marks)
        return Pt(0.5f - (l + r) / 2, 0.5f - (t + b) / 2)
    }
}
