// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.map

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.BatteryManager
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.State
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.core.content.ContextCompat
import org.maplibre.android.maps.MapView

/**
 * How fast the phone's maps may draw: 60 frames a second on battery, and as
 * fast as the screen refreshes while plugged in (the car's own map has its
 * cap, car/CarMapRenderer).
 *
 * A 90 or 120 Hz screen makes a pan smoother, but MapLibre draws a frame for
 * every one it can while anything moves, and a map is the heaviest thing the
 * app draws: on battery, past 60 the smoothness is bought with heat and
 * charge. Plugged in, neither matters.
 *
 * MapLibre caps by sleeping after each frame and has no way to lift a cap
 * once set ([MapView.setMaximumFps] ignores 0). "Uncapped" is therefore a cap
 * no screen reaches, which leaves the screen's vsync as the limit. A cap at
 * exactly the refresh rate would not do: a frame plus its sleep would land
 * just past a vsync and wait for the next, halving the rate.
 */
object MapFrameRate {
    const val ON_BATTERY = 60
    const val PLUGGED_IN = 1000

    fun forPower(pluggedIn: Boolean): Int = if (pluggedIn) PLUGGED_IN else ON_BATTERY

    /** Plugged into anything (a charger, a computer, a car), from a battery broadcast. */
    fun pluggedIn(battery: Intent?): Boolean =
        (battery?.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) ?: 0) != 0

    fun apply(map: MapView, pluggedIn: Boolean) = map.setMaximumFps(forPower(pluggedIn))
}

/**
 * Whether the phone is plugged in, kept current while the caller is on
 * screen. The connect and disconnect broadcasts only, not every battery
 * change: those come every percent and would mean nothing here.
 */
@Composable
fun rememberPluggedIn(context: Context): State<Boolean> {
    val plugged = remember {
        // The sticky battery broadcast: the state right now, with no receiver kept.
        val now = ContextCompat.registerReceiver(context, null, IntentFilter(Intent.ACTION_BATTERY_CHANGED), ContextCompat.RECEIVER_NOT_EXPORTED)
        mutableStateOf(MapFrameRate.pluggedIn(now))
    }
    DisposableEffect(context) {
        val receiver = object : BroadcastReceiver() {
            override fun onReceive(c: Context, intent: Intent) {
                plugged.value = intent.action == Intent.ACTION_POWER_CONNECTED
            }
        }
        val filter = IntentFilter().apply {
            addAction(Intent.ACTION_POWER_CONNECTED)
            addAction(Intent.ACTION_POWER_DISCONNECTED)
        }
        // Not exported: these come from the system, which reaches a receiver
        // either way, and no other app should be able to flip the map's rate.
        ContextCompat.registerReceiver(context, receiver, filter, ContextCompat.RECEIVER_NOT_EXPORTED)
        onDispose { context.unregisterReceiver(receiver) }
    }
    return plugged
}
