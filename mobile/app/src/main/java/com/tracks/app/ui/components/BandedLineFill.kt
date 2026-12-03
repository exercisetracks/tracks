// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.components

import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.LinearGradientShader
import androidx.compose.ui.graphics.Paint
import com.patrykandpatrick.vico.compose.cartesian.CartesianDrawingContext
import com.patrykandpatrick.vico.compose.cartesian.axis.Axis
import com.patrykandpatrick.vico.compose.cartesian.layer.LineCartesianLayer

/**
 * A line coloured by its height: hard-edged bands of colour laid over the plot
 * from its top ([stops] 0) to its bottom (1), so each stretch of the line takes
 * the colour of the band it passes through. The form line's training zones and
 * a heart-rate stream's zones are drawn this way.
 *
 * Its own fill rather than Vico's `LineFill.single(Fill(brush))`, because that
 * one sizes the brush to the plot but leaves it anchored at the top of the
 * canvas, so every band would sit a top inset too high. Vico's colour scale
 * places colours by value, but blends between them, and a band edge here has
 * to be a hard change of state. Placing the gradient on the plot's own top and
 * bottom is what Vico 2's shader did.
 */
internal data class BandedLineFill(val colors: List<Color>, val stops: List<Float>) : LineCartesianLayer.LineFill {
    private val paint = Paint()

    override fun draw(
        context: CartesianDrawingContext,
        halfLineThickness: Float,
        verticalAxisPosition: Axis.Position.Vertical?,
    ) {
        with(context) {
            paint.shader = LinearGradientShader(
                from = Offset(0f, layerBounds.top),
                to = Offset(0f, layerBounds.bottom),
                colors = colors,
                colorStops = stops,
            )
            canvas.drawRect(
                layerBounds.left,
                layerBounds.top - halfLineThickness,
                layerBounds.right,
                layerBounds.bottom + halfLineThickness,
                paint,
            )
        }
    }
}
