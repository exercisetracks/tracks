// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.map

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Path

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

    /** Draw [type] into the square from (0, 0) to ([size], [size]). */
    fun draw(canvas: Canvas, type: String, clockwise: Boolean?, size: Float, color: Int) {
        val w = size
        val stroke = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            this.color = color
            style = Paint.Style.STROKE
            strokeWidth = w * 0.12f
            strokeCap = Paint.Cap.ROUND
            strokeJoin = Paint.Join.ROUND
        }
        when {
            type == "arrive" -> {
                canvas.drawCircle(w * 0.5f, w * 0.5f, w * 0.3f, stroke)
                canvas.drawCircle(w * 0.5f, w * 0.5f, w * 0.1f, Paint(stroke).apply { style = Paint.Style.FILL })
            }
            type == "roundabout" -> {
                canvas.drawCircle(w * 0.5f, w * 0.55f, w * 0.2f, stroke)
                arrow(canvas, stroke, w, if (clockwise == true) -40f else 40f, stemFrom = 0.75f)
            }
            type.startsWith("u_turn") -> {
                val left = type.endsWith("left")
                val x0 = if (left) w * 0.7f else w * 0.3f
                val x1 = if (left) w * 0.3f else w * 0.7f
                canvas.drawPath(
                    Path().apply {
                        moveTo(x0, w * 0.9f)
                        lineTo(x0, w * 0.4f)
                        cubicTo(x0, w * 0.05f, x1, w * 0.05f, x1, w * 0.4f)
                        lineTo(x1, w * 0.65f)
                    },
                    stroke,
                )
                canvas.drawPath(
                    Path().apply {
                        moveTo(w * (if (left) 0.15f else 0.55f), w * 0.5f)
                        lineTo(w * (if (left) 0.3f else 0.7f), w * 0.7f)
                        lineTo(w * (if (left) 0.45f else 0.85f), w * 0.5f)
                    },
                    stroke,
                )
            }
            else -> arrow(canvas, stroke, w, angleOf(type))
        }
    }

    /** [type] on a transparent square bitmap [px] wide, for the car's turn card. */
    fun bitmap(type: String, clockwise: Boolean?, px: Int, color: Int): Bitmap =
        Bitmap.createBitmap(px, px, Bitmap.Config.ARGB_8888).also {
            draw(Canvas(it), type, clockwise, px.toFloat(), color)
        }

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
    private fun arrow(canvas: Canvas, stroke: Paint, w: Float, angle: Float, stemFrom: Float = 0.95f) {
        val c = w * 0.5f
        canvas.drawLine(c, w * stemFrom, c, c, stroke)
        canvas.save()
        canvas.rotate(angle, c, c)
        canvas.drawLine(c, c, c, w * 0.12f, stroke)
        canvas.drawPath(
            Path().apply {
                moveTo(w * 0.32f, w * 0.3f)
                lineTo(w * 0.5f, w * 0.1f)
                lineTo(w * 0.68f, w * 0.3f)
            },
            stroke,
        )
        canvas.restore()
    }
}
