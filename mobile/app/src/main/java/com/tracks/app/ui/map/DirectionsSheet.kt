// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.map

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.rotate
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import com.tracks.app.ui.components.NeutralButton
import com.tracks.app.ui.components.PrimaryButton
import com.tracks.app.ui.components.TracksSwitch
import com.tracks.app.ui.theme.Tokens
import com.tracks.core.format.elevation
import com.tracks.core.nav.DirectionsDoc
import com.tracks.core.nav.DirectionsWords
import com.tracks.core.nav.Geo
import com.tracks.core.nav.PhoneRoute
import com.tracks.core.nav.RouteStep
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle

/**
 * The directions card: stops, the modes with their times, the chosen
 * route's summary, height and turns. The web's card (DirectionsPanel.jsx)
 * in the phone's own pieces, worded by [DirectionsWords].
 */
@Composable
fun DirectionsSheet(
    state: DirectionsViewModel.State,
    vm: DirectionsViewModel,
    onStart: (() -> Unit)?,
    onFocusStep: (Int) -> Unit,
) {
    ContentSheet(onDismiss = vm::close) {
        Column(
            Modifier
                .fillMaxWidth()
                .heightIn(max = 600.dp)
                .verticalScroll(rememberScrollState())
                .padding(horizontal = SHEET_PAD)
                .padding(bottom = 14.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("Directions", Modifier.weight(1f), style = MaterialTheme.typography.titleSmall)
                IconButton(onClick = vm::reverse, modifier = Modifier.size(32.dp)) {
                    // Core icons have no swap; a turn of the arrows reads as "the other way".
                    Icon(Icons.Filled.Refresh, contentDescription = "Reverse the stops", modifier = Modifier.size(18.dp))
                }
                IconButton(onClick = vm::close, modifier = Modifier.size(32.dp)) {
                    Icon(Icons.Filled.Close, contentDescription = "Close directions", modifier = Modifier.size(18.dp))
                }
            }

            Stops(state, vm)

            Modes(state, vm::setMode)
            if (state.mode == "overland") {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("4x4 tracks", Modifier.weight(1f), style = MaterialTheme.typography.bodySmall)
                    TracksSwitch(checked = state.allow4x4, onCheckedChange = vm::setAllow4x4)
                }
            }

            when (val chosen = state.chosen) {
                null -> if (!state.ready) {
                    Text(
                        if (state.stops.firstOrNull() == null) "Tap the map to choose where to start"
                        else "Tap the map to choose the next stop",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                DirectionsViewModel.ModeResult.Loading -> Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp)
                    Text("Finding a route…", style = MaterialTheme.typography.bodySmall)
                }
                is DirectionsViewModel.ModeResult.Failed -> Text(
                    chosen.message,
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.error,
                )
                is DirectionsViewModel.ModeResult.Done -> {
                    val doc = chosen.answer.doc
                    Summary(doc, chosen.answer.onPhone)
                    val profile = remember(doc) { profileOf(doc) }
                    if (profile.size > 1) {
                        ElevationProfile(points = profile, modifier = Modifier.fillMaxWidth(), onScrub = { m ->
                            vm.scrub(m?.let { pointAlong(doc, it) })
                        })
                    }
                    if (onStart != null) PrimaryButton("Start", onClick = onStart)
                    Turns(doc, state.stops.lastOrNull()?.name.orEmpty(), state.focus, onFocusStep)
                }
            }
        }
    }
}

@Composable
private fun Stops(state: DirectionsViewModel.State, vm: DirectionsViewModel) {
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        state.stops.forEachIndexed { i, stop ->
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                StopLetter(i)
                Text(
                    stop?.name ?: "Tap the map",
                    Modifier
                        .weight(1f)
                        // A filled stop is emptied by a tap, for the map to fill again.
                        .clickable(enabled = stop != null) { vm.clearStop(i) },
                    style = MaterialTheme.typography.bodyMedium,
                    color = if (stop == null) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.onSurface,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
                if (state.stops.size > 2) {
                    IconButton(onClick = { vm.removeStop(i) }, modifier = Modifier.size(28.dp)) {
                        Icon(Icons.Filled.Close, contentDescription = "Remove stop ${letter(i)}", modifier = Modifier.size(16.dp))
                    }
                }
            }
        }
        if (state.ready) {
            NeutralButton("Add stop", onClick = vm::addStop, icon = Icons.Filled.Add, small = true)
        }
    }
}

@Composable
private fun StopLetter(index: Int) {
    Surface(shape = CircleShape, color = MaterialTheme.colorScheme.primary, modifier = Modifier.size(20.dp)) {
        Box(contentAlignment = Alignment.Center) {
            Text(
                letter(index),
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onPrimary,
                fontWeight = FontWeight.Bold,
            )
        }
    }
}

/**
 * The five modes, each with its time once it is known. In BarPill's
 * colours, two lines tall: a time under each mode is what the row is for.
 */
@Composable
private fun Modes(state: DirectionsViewModel.State, onMode: (String) -> Unit) {
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
        DirectionsWords.MODE_LABELS.forEach { (mode, label) ->
            val selected = mode == state.mode
            val time = when (val r = state.results[mode]) {
                is DirectionsViewModel.ModeResult.Done -> DirectionsWords.travelShort(r.answer.doc.summary.durationS)
                DirectionsViewModel.ModeResult.Loading -> "…"
                is DirectionsViewModel.ModeResult.Failed -> "—"
                null -> ""
            }
            Surface(
                onClick = { onMode(mode) },
                modifier = Modifier.weight(1f),
                shape = RoundedCornerShape(Tokens.Radius.lg),
                color = if (selected) MaterialTheme.colorScheme.primaryContainer
                else MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.5f),
                contentColor = if (selected) MaterialTheme.colorScheme.onPrimaryContainer
                else MaterialTheme.colorScheme.onSurfaceVariant,
            ) {
                Column(Modifier.padding(vertical = 4.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                    Text(label, style = MaterialTheme.typography.labelMedium, maxLines = 1)
                    Text(time, style = MaterialTheme.typography.labelSmall, maxLines = 1)
                }
            }
        }
    }
}

@Composable
private fun Summary(doc: DirectionsDoc, onPhone: Boolean) {
    val s = doc.summary
    Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
        Row(verticalAlignment = Alignment.Bottom, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(DirectionsWords.travel(s.durationS), style = MaterialTheme.typography.titleLarge)
            Text(
                "${DirectionsWords.leg(s.distanceM)} · ↑ ${elevation(s.ascentM.toDouble())} · ↓ ${elevation(s.descentM.toDouble())}",
                Modifier.padding(bottom = 3.dp),
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Box(Modifier.weight(1f))
            s.durationS?.let { secs ->
                Text(arrivalText(secs), Modifier.padding(bottom = 3.dp), style = MaterialTheme.typography.labelMedium)
            }
        }
        Text(
            DirectionsWords.timeSource(s.durationSource, doc.mode) + if (onPhone) " · made on this phone" else "",
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

@Composable
private fun Turns(doc: DirectionsDoc, arriveAt: String, focus: Int?, onFocus: (Int) -> Unit) {
    Column {
        doc.steps.forEachIndexed { k, step ->
            Row(
                Modifier
                    .fillMaxWidth()
                    .clickable { onFocus(k) }
                    .padding(vertical = 6.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                ManeuverIcon(
                    step,
                    size = 20.dp,
                    color = if (k == focus) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Text(
                    DirectionsWords.stepText(step, arriveAt),
                    Modifier.weight(1f),
                    style = MaterialTheme.typography.bodySmall,
                    fontWeight = if (k == focus) FontWeight.SemiBold else null,
                )
                if (step.maneuver.type != "arrive") {
                    Text(
                        DirectionsWords.leg(step.distanceM),
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
        }
    }
}

/**
 * The web's "Open on phone" arriving: offered once, in the corner of the
 * map, until it is shown or put away.
 */
@Composable
fun PhoneRouteOffer(offer: PhoneRoute, onShow: () -> Unit, onDismiss: () -> Unit, modifier: Modifier = Modifier) {
    Surface(
        modifier = modifier,
        shape = RoundedCornerShape(Tokens.Radius.xl),
        color = MaterialTheme.colorScheme.surface,
        tonalElevation = 3.dp,
        shadowElevation = 2.dp,
    ) {
        Row(
            Modifier.padding(start = 12.dp, end = 4.dp, top = 4.dp, bottom = 4.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            val to = offer.stops.last().name?.takeIf { it.isNotBlank() }
            Text(
                "Route from the web" + (to?.let { " to $it" } ?: ""),
                Modifier.weight(1f, fill = false),
                style = MaterialTheme.typography.labelMedium,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
            PrimaryButton("Show", onClick = onShow, small = true)
            IconButton(onClick = onDismiss, modifier = Modifier.size(32.dp)) {
                Icon(Icons.Filled.Close, contentDescription = "Dismiss the route", modifier = Modifier.size(16.dp))
            }
        }
    }
}

/**
 * A maneuver as a drawn arrow: a stem that bends by the turn's angle, a
 * hook for a U-turn, a ring for a roundabout. Drawn rather than taken from
 * an icon set: the app carries the core icons only, which have no turns.
 */
@Composable
fun ManeuverIcon(step: RouteStep, size: Dp, color: Color, modifier: Modifier = Modifier) {
    val type = step.maneuver.type
    Canvas(modifier.size(size)) {
        val w = this.size.width
        val stroke = Stroke(width = w * 0.12f, cap = StrokeCap.Round, join = StrokeJoin.Round)
        when {
            type == "arrive" -> {
                drawCircle(color, radius = w * 0.3f, style = stroke)
                drawCircle(color, radius = w * 0.1f)
            }
            type == "roundabout" -> {
                drawCircle(color, radius = w * 0.2f, center = Offset(w * 0.5f, w * 0.55f), style = stroke)
                arrow(color, stroke, if (step.maneuver.clockwise == true) -40f else 40f, stemFrom = 0.75f)
            }
            type.startsWith("u_turn") -> {
                val left = type.endsWith("left")
                val path = Path().apply {
                    val x0 = if (left) w * 0.7f else w * 0.3f
                    val x1 = if (left) w * 0.3f else w * 0.7f
                    moveTo(x0, w * 0.9f)
                    lineTo(x0, w * 0.4f)
                    cubicTo(x0, w * 0.05f, x1, w * 0.05f, x1, w * 0.4f)
                    lineTo(x1, w * 0.65f)
                }
                drawPath(path, color, style = stroke)
                drawPath(Path().apply {
                    moveTo(x(if (left) 0.15f else 0.55f, w), w * 0.5f)
                    lineTo(x(if (left) 0.3f else 0.7f, w), w * 0.7f)
                    lineTo(x(if (left) 0.45f else 0.85f, w), w * 0.5f)
                }, color, style = stroke)
            }
            else -> arrow(color, stroke, angleOf(type))
        }
    }
}

private fun x(f: Float, w: Float) = f * w

private fun angleOf(type: String): Float = when (type) {
    "turn_left" -> -90f
    "turn_right" -> 90f
    "turn_slight_left", "keep_left", "off_ramp_left" -> -40f
    "turn_slight_right", "keep_right", "off_ramp_right" -> 40f
    "turn_sharp_left" -> -135f
    "turn_sharp_right" -> 135f
    else -> 0f
}

/** A stem up from the bottom to the centre, then a head turned by [angle] degrees. */
private fun DrawScope.arrow(color: Color, stroke: Stroke, angle: Float, stemFrom: Float = 0.95f) {
    val w = size.width
    val c = Offset(w * 0.5f, w * 0.5f)
    drawLine(color, Offset(w * 0.5f, w * stemFrom), c, strokeWidth = stroke.width, cap = StrokeCap.Round)
    rotate(angle, pivot = c) {
        drawLine(color, c, Offset(w * 0.5f, w * 0.12f), strokeWidth = stroke.width, cap = StrokeCap.Round)
        drawPath(Path().apply {
            moveTo(w * 0.32f, w * 0.3f)
            lineTo(w * 0.5f, w * 0.1f)
            lineTo(w * 0.68f, w * 0.3f)
        }, color, style = stroke)
    }
}

/** "Arrive 2:35 PM", with the weekday once it is not today. */
internal fun arrivalText(seconds: Double, now: ZonedDateTime = ZonedDateTime.now()): String {
    val at = now.plusSeconds(seconds.toLong())
    val clock = at.format(DateTimeFormatter.ofLocalizedTime(FormatStyle.SHORT))
    return if (at.toLocalDate() == now.toLocalDate()) "Arrive $clock"
    else "Arrive ${at.dayOfWeek.getDisplayName(java.time.format.TextStyle.SHORT, java.util.Locale.getDefault())} $clock"
}

/** The route's height along its length, for [ElevationProfile]. */
internal fun profileOf(doc: DirectionsDoc): List<RoutePoint> {
    val coords = doc.geometry.coordinates
    if (coords.any { it.size < 3 }) return emptyList()
    val along = Geo.along(coords)
    return coords.indices.map { RoutePoint(along[it], coords[it][2]) }
}

/** `[lng, lat]` [metres] along the route. */
internal fun pointAlong(doc: DirectionsDoc, metres: Double): List<Double> {
    val coords = doc.geometry.coordinates
    val along = Geo.along(coords)
    val i = along.indexOfFirst { it >= metres }
    if (i <= 0) return coords.first().take(2)
    val span = along[i] - along[i - 1]
    val t = if (span <= 0) 0.0 else (metres - along[i - 1]) / span
    val a = coords[i - 1]
    val b = coords[i]
    return listOf(a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
}
