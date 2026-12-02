// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.map

import android.graphics.PointF
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.dp
import org.maplibre.android.maps.MapLibreMap
import kotlin.math.floor
import kotlin.math.log10
import kotlin.math.pow

/**
 * The map's distance scale: a bar the length of a round distance, relabelled
 * as the camera moves. The browser's map has one (MapLibre GL's ScaleControl,
 * useMapInit.js), and this follows it: at most [MAX_WIDTH_DP] wide, a round
 * 1, 2, 3 or 5 of a unit, feet turning to miles (metres to kilometres) once the
 * bar would pass one. Unlike the browser's, it follows the app's unit setting.
 *
 * Hidden while the map is tilted, as the browser's is: one bar cannot measure
 * a view whose near edge is a different scale from its far one.
 */
@Composable
internal fun MapScaleBar(map: MapLibreMap, imperial: Boolean, modifier: Modifier = Modifier) {
    val maxWidthPx = with(LocalDensity.current) { MAX_WIDTH_DP.dp.toPx() }
    var scale by remember { mutableStateOf<MapScale.Scale?>(null) }
    DisposableEffect(map, imperial, maxWidthPx) {
        val update = {
            scale = if (map.cameraPosition.tilt > MAX_TILT) null
            else metresPerPx(map)?.let { MapScale.pick(it, maxWidthPx.toDouble(), imperial) }
        }
        update()
        // Every frame of a move, not only when it stops: a scale that lags
        // the zoom it describes is wrong exactly while someone is looking at
        // it. A projection and a few multiplications; the state is unchanged
        // (no recomposition) while only panning.
        val move = MapLibreMap.OnCameraMoveListener { update() }
        val idle = MapLibreMap.OnCameraIdleListener { update() }
        map.addOnCameraMoveListener(move)
        map.addOnCameraIdleListener(idle)
        onDispose {
            map.removeOnCameraMoveListener(move)
            map.removeOnCameraIdleListener(idle)
        }
    }
    val shown = scale ?: return
    val width = with(LocalDensity.current) { shown.widthPx.toFloat().toDp() }
    // The browser's colours (MapLibre GL's scale control), not the app
    // theme's: the basemap has no dark palette, and a dark plate on a light
    // map is the heaviest thing on it.
    val ink = Color(0xFF333333)
    Column(
        modifier
            .background(Color.White.copy(alpha = 0.75f), RoundedCornerShape(4.dp))
            .padding(horizontal = 6.dp, vertical = 3.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Text(shown.label, style = MaterialTheme.typography.labelSmall, color = ink)
        Box(Modifier.width(width).height(4.dp)) {
            // A bracket: the bar and its two end ticks, so the eye reads where
            // the distance starts and stops.
            Box(Modifier.align(Alignment.BottomCenter).fillMaxWidth().height(1.5.dp).background(ink))
            Box(Modifier.align(Alignment.BottomStart).width(1.5.dp).height(4.dp).background(ink))
            Box(Modifier.align(Alignment.BottomEnd).width(1.5.dp).height(4.dp).background(ink))
        }
    }
}

/**
 * Metres per screen pixel across the middle of the view, measured on the
 * ground rather than taken from the zoom: it is the same answer flat, and
 * the right one where the camera's projection is not the textbook one.
 */
private fun metresPerPx(map: MapLibreMap): Double? {
    if (map.width <= 0f || map.height <= 0f) return null
    val y = map.height / 2
    val x0 = map.width / 2 - PROBE_PX / 2
    val a = map.projection.fromScreenLocation(PointF(x0, y))
    val b = map.projection.fromScreenLocation(PointF(x0 + PROBE_PX, y))
    return (TerrainTap.distanceM(a, b) / PROBE_PX).takeIf { it > 0.0 && it.isFinite() }
}

internal object MapScale {

    data class Scale(val label: String, val widthPx: Int)

    /**
     * The longest round distance that fits in [maxWidthPx], and how wide it
     * draws. Round is MapLibre GL's: 1, 2, 3 or 5 times a power of ten.
     */
    fun pick(metresPerPx: Double, maxWidthPx: Double, imperial: Boolean): Scale {
        val maxM = metresPerPx * maxWidthPx
        val (unitM, name) = when {
            imperial && maxM >= MILE_M -> MILE_M to "mi"
            imperial -> FOOT_M to "ft"
            maxM >= 1000.0 -> 1000.0 to "km"
            else -> 1.0 to "m"
        }
        val round = roundDown(maxM / unitM)
        val label = (if (round >= 1.0) round.toLong().toString() else round.toString()) + " " + name
        return Scale(label, (round * unitM / metresPerPx).toInt())
    }

    private fun roundDown(x: Double): Double {
        val power = 10.0.pow(floor(log10(x)))
        val d = x / power
        val digit = when {
            d >= 5 -> 5
            d >= 3 -> 3
            d >= 2 -> 2
            else -> 1
        }
        return digit * power
    }

    private const val FOOT_M = 0.3048
    private const val MILE_M = 1609.344
}

/** The browser's maxWidth (useMapInit.js), in dp. */
private const val MAX_WIDTH_DP = 110

/** Past this, the browser hides its scale too. */
private const val MAX_TILT = 5.0

private const val PROBE_PX = 100f
