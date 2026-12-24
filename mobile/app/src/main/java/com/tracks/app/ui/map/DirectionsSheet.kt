// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.map

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.runtime.key
import androidx.compose.ui.semantics.CustomAccessibilityAction
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.customActions
import androidx.compose.ui.semantics.semantics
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
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material.icons.filled.LocationOn
import androidx.compose.material.icons.filled.Place
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.text.input.ImeAction
import com.tracks.core.api.PoiHit
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.drawIntoCanvas
import androidx.compose.ui.graphics.nativeCanvas
import androidx.compose.ui.graphics.toArgb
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
    /** Where to search near: the map's centre. */
    near: org.maplibre.android.geometry.LatLng?,
    /** The map's view, which the search is biased by. */
    view: org.maplibre.android.geometry.LatLngBounds?,
    /** "Your location" picked for a stop. */
    onHere: (Int) -> Unit,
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

            val editing = state.editing
            if (editing != null) {
                StopEditor(editing, vm, near, view, onHere)
                // The rest waits under the field: the keyboard and the
                // suggestions want the room, and the route is about to change.
                return@Column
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
    val drag = rememberStopDrag(onDrop = vm::moveStop)
    LaunchedEffect(state.stops) { drag.settled(state.stops) }
    val rowShape = RoundedCornerShape(Tokens.Radius.lg)
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        drag.shown(state.stops).forEachIndexed { place, i ->
            // Keyed by where the stop was when a drag began, so a row keeps
            // its identity, and its glide, while the drag reorders the list.
            key(i) {
            val stop = state.stops[i]
            Row(
                with(drag) { Modifier.stopRow(i, rowShape) }
                    .background(MaterialTheme.colorScheme.surface, rowShape),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                // The ⠿ grip on the left, as the workout builder's rows have,
                // with a full-size touch target: the one place a drag starts.
                Box(
                    with(drag) { Modifier.handle(i, state.stops) }
                        .size(width = 28.dp, height = 40.dp)
                        .semantics {
                            contentDescription = "Reorder stop ${letter(place)}"
                            customActions = listOfNotNull(
                                if (place > 0) CustomAccessibilityAction("Move up") { vm.moveStop(i, i - 1); true } else null,
                                if (place < state.stops.size - 1) CustomAccessibilityAction("Move down") { vm.moveStop(i, i + 1); true } else null,
                            )
                        },
                    contentAlignment = Alignment.Center,
                ) {
                    Text("⠿", color = MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.7f), style = MaterialTheme.typography.titleMedium)
                }
                StopLetter(place)
                val waiting = state.locating == i
                Text(
                    when {
                        waiting -> "Finding your location…"
                        stop != null -> stop.name
                        else -> "Search, or tap the map"
                    },
                    Modifier
                        .weight(1f)
                        .padding(start = 4.dp)
                        // A tap opens the stop's field: type a place or an
                        // address, take "Your location", or choose on the map.
                        .clickable(onClickLabel = "Change stop ${letter(i)}") { vm.edit(i) }
                        .padding(vertical = 4.dp),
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
        }
        if (state.noFix) {
            Text(
                "No location fix yet. Search for the place, or tap the map.",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.error,
            )
        }
        if (state.ready) {
            NeutralButton("Add stop", onClick = vm::addStop, icon = Icons.Filled.Add, small = true)
        }
    }
}

/**
 * One stop's field, as a map app's: type a place, an address or a category
 * and pick a suggestion, or take "Your location", or choose on the map.
 * What is typed is never a stop by itself — a half-typed name is not a
 * place — so the keyboard's search key takes the first suggestion, and
 * closing the field leaves the stop as it was.
 */
@Composable
private fun StopEditor(
    editing: DirectionsViewModel.Editing,
    vm: DirectionsViewModel,
    near: org.maplibre.android.geometry.LatLng?,
    view: org.maplibre.android.geometry.LatLngBounds?,
    onHere: (Int) -> Unit,
) {
    val i = editing.index
    val focus = remember { FocusRequester() }
    LaunchedEffect(i) { runCatching { focus.requestFocus() } }
    Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            StopLetter(i)
            OutlinedTextField(
                value = editing.query,
                onValueChange = { vm.type(it, near?.latitude, near?.longitude, view) },
                placeholder = { Text("Search for a place or address") },
                singleLine = true,
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
                keyboardActions = KeyboardActions(onSearch = {
                    editing.hits.firstOrNull()?.let { vm.pick(i, stopOf(it)) }
                }),
                modifier = Modifier.weight(1f).focusRequester(focus),
            )
            IconButton(onClick = vm::stopEditing, modifier = Modifier.size(32.dp)) {
                Icon(Icons.Filled.Close, contentDescription = "Close the search", modifier = Modifier.size(18.dp))
            }
        }
        EditorRow("Your location", icon = Icons.Filled.LocationOn) { onHere(i) }
        EditorRow("Choose on map", icon = Icons.Filled.Place) { vm.chooseOnMap(i) }
        when {
            editing.searching && editing.hits.isEmpty() -> Text(
                "Searching…",
                Modifier.padding(horizontal = 12.dp, vertical = 6.dp),
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            editing.query.isNotBlank() && editing.hits.isEmpty() -> Text(
                "Nothing found. Without a connection, only the areas saved on this phone are searched.",
                Modifier.padding(horizontal = 12.dp, vertical = 6.dp),
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        editing.hits.forEach { hit ->
            EditorRow(hit.name, detail = hit.description.takeIf { it.isNotBlank() && it != hit.name }) {
                vm.pick(i, stopOf(hit))
            }
        }
    }
}

/** A search hit as a stop. */
internal fun stopOf(hit: PoiHit) = DirectionsViewModel.Stop(hit.lng, hit.lat, hit.name)

/** A list row in the stop's field: tapping anywhere on it picks it. */
@Composable
private fun EditorRow(
    title: String,
    detail: String? = null,
    icon: androidx.compose.ui.graphics.vector.ImageVector? = null,
    onClick: () -> Unit,
) {
    Row(
        Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(Tokens.Radius.lg))
            .clickable(onClick = onClick)
            .padding(horizontal = 12.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        if (icon != null) {
            Icon(icon, contentDescription = null, modifier = Modifier.size(18.dp), tint = MaterialTheme.colorScheme.primary)
        }
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.bodyMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (detail != null) {
                Text(
                    detail,
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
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

/**
 * The route's turns, behind a toggle that starts closed: the summary, the
 * profile and Start are what the sheet is for, and a long list of turns
 * would push them out of a half-open sheet. The same as the web's card.
 */
@Composable
private fun Turns(doc: DirectionsDoc, arriveAt: String, focus: Int?, onFocus: (Int) -> Unit) {
    var open by rememberSaveable { mutableStateOf(false) }
    Row(
        Modifier
            .fillMaxWidth()
            .clickable(role = Role.Button, onClickLabel = if (open) "Hide turns" else "Show turns") { open = !open }
            .padding(vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Icon(
            Icons.Filled.KeyboardArrowDown,
            contentDescription = null,
            modifier = Modifier.size(20.dp).rotate(if (open) 0f else -90f),
            tint = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        Text("Turn-by-turn", style = MaterialTheme.typography.labelLarge)
        Text(
            "· ${doc.steps.size} steps",
            style = MaterialTheme.typography.labelMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
    if (!open) return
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

/** A maneuver's arrow ([ManeuverGlyph]), the same drawing the car shows. */
@Composable
fun ManeuverIcon(step: RouteStep, size: Dp, color: Color, modifier: Modifier = Modifier) {
    val argb = color.toArgb()
    Canvas(modifier.size(size)) {
        drawIntoCanvas {
            step.maneuver.let { m -> ManeuverGlyph.draw(it.nativeCanvas, m.type, m.clockwise, this.size.width, argb, m.exit, m.angle) }
        }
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
