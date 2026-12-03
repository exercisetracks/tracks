// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.map

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.tracks.app.nav.Navigator
import com.tracks.app.ui.components.DangerButton
import com.tracks.app.ui.components.PrimaryButton
import com.tracks.app.ui.theme.Tokens
import com.tracks.core.nav.DirectionsWords
import com.tracks.core.nav.NavigationSession

/**
 * The Map tab while a trip is guided (docs/navigation-plan.md: "The Map tab
 * in a navigation state, not a new screen"): the next turn in a banner at the
 * top, the time and distance left and End at the bottom. Both draw
 * [Navigator.State] and nothing else, so the notification and a future car
 * screen say the same.
 */
@Composable
fun NavigationBanner(state: Navigator.State, modifier: Modifier = Modifier) {
    val g = state.guidance
    val step = g?.let { state.doc.steps.getOrNull(it.step) } ?: state.doc.steps.firstOrNull()
    Surface(
        shape = RoundedCornerShape(Tokens.Radius.xl),
        color = MaterialTheme.colorScheme.primary,
        contentColor = MaterialTheme.colorScheme.onPrimary,
        shadowElevation = 4.dp,
        modifier = modifier.fillMaxWidth(),
    ) {
        Row(
            Modifier.padding(horizontal = 16.dp, vertical = 12.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(14.dp),
        ) {
            when {
                state.arrived -> Column {
                    Text("You have arrived", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
                    if (state.destination.isNotEmpty()) {
                        Text(state.destination, style = MaterialTheme.typography.bodyMedium, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    }
                }
                g?.offRoute == true -> {
                    val back = g.wayBack
                    // No arrow for the way back: the map turns with the
                    // user's heading, so an arrow drawn to the compass would
                    // point the wrong way as often as not. The words say it.
                    if (state.rerouting) {
                        CircularProgressIndicator(
                            Modifier.size(28.dp), strokeWidth = 3.dp, color = MaterialTheme.colorScheme.onPrimary,
                        )
                    }
                    Column {
                        Text("Off the route", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
                        Text(
                            when {
                                state.rerouting -> "Finding a new route…"
                                back != null -> wayBackText(back)
                                else -> "Head back to the line"
                            },
                            style = MaterialTheme.typography.bodyMedium,
                        )
                    }
                }
                step != null -> {
                    ManeuverIcon(step, 40.dp, MaterialTheme.colorScheme.onPrimary)
                    Column(Modifier.weight(1f)) {
                        Text(
                            DirectionsWords.leg(g?.toStepM ?: 0.0),
                            style = MaterialTheme.typography.headlineSmall,
                            fontWeight = FontWeight.SemiBold,
                        )
                        Text(
                            DirectionsWords.stepText(step, state.destination),
                            style = MaterialTheme.typography.bodyLarge,
                            maxLines = 2,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                }
            }
        }
    }
}

@Composable
fun NavigationFooter(state: Navigator.State, onEnd: () -> Unit, modifier: Modifier = Modifier) {
    val g = state.guidance
    Surface(
        shape = RoundedCornerShape(Tokens.Radius.xl),
        color = MaterialTheme.colorScheme.surface,
        tonalElevation = 3.dp,
        shadowElevation = 4.dp,
        modifier = modifier.fillMaxWidth(),
    ) {
        Row(
            Modifier.padding(horizontal = 16.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            if (state.arrived) {
                Text(
                    DirectionsWords.MODE_LABELS[state.mode].orEmpty(),
                    Modifier.weight(1f),
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                PrimaryButton("Done", onClick = onEnd)
            } else {
                val left = g?.remainingS ?: state.doc.summary.durationS
                val metres = g?.remainingM ?: state.doc.summary.distanceM
                Column(Modifier.weight(1f)) {
                    Text(
                        DirectionsWords.travel(left),
                        style = MaterialTheme.typography.titleLarge,
                        fontWeight = FontWeight.SemiBold,
                    )
                    Text(
                        listOfNotNull(DirectionsWords.leg(metres), left?.let { arrivalText(it) }).joinToString(" · "),
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                DangerButton("End", onClick = onEnd)
            }
        }
    }
}

/** "The route is 120 m northwest". */
internal fun wayBackText(back: NavigationSession.WayBack): String =
    "The route is ${DirectionsWords.leg(back.metres)} ${compassWord(back.bearingDeg)}"

/** One of eight compass words for a bearing. */
internal fun compassWord(bearing: Double): String {
    val words = listOf("north", "northeast", "east", "southeast", "south", "southwest", "west", "northwest")
    return words[Math.floorMod(Math.round(bearing / 45.0).toInt(), 8)]
}
