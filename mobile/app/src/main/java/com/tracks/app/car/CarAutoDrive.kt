// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.car

import android.location.Location
import com.tracks.app.nav.Navigator
import com.tracks.core.nav.DirectionsDoc
import com.tracks.core.nav.Geo
import com.tracks.core.nav.NavigationSession
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

/**
 * The host's test drive (Google's NF-7): asked for by a reviewer, or with
 * `adb shell dumpsys activity service
 * com.exercisetracks.app/com.tracks.app.car.TracksCarAppService AUTO_DRIVE`,
 * the next trip is driven by invented fixes along its own line
 * at the speed its steps were priced at, so the guidance, the voice and the
 * map can be watched at a desk.
 *
 * While it drives, the [Navigator] takes only its fixes ([Navigator.simulated])
 * and the car map draws the invented car. Nothing it makes is recorded: the
 * navigator keeps no track, and these fixes never reach the phone's
 * location services or a run.
 *
 * A new route (a reroute, a stop added) starts again from its beginning,
 * which is where the car is. The drive stops at the destination, when the
 * trip ends, or when the car disconnects, and the phone's GPS takes over.
 */
internal class CarAutoDrive(
    private val navigator: Navigator,
    private val renderer: () -> CarMapRenderer?,
    private val scope: CoroutineScope,
) {
    private var enabled = false
    private var watch: Job? = null
    private var drive: Job? = null
    private var driving: DirectionsDoc? = null

    fun enable() {
        if (enabled) return
        enabled = true
        watch = scope.launch {
            navigator.state.collect { st ->
                when {
                    st == null || st.arrived -> stopDriving()
                    st.doc !== driving -> drive(st.doc)
                }
            }
        }
    }

    fun stop() {
        enabled = false
        watch?.cancel()
        watch = null
        stopDriving()
    }

    private fun stopDriving() {
        drive?.cancel()
        drive = null
        driving = null
        navigator.simulated = false
    }

    private fun drive(doc: DirectionsDoc) {
        drive?.cancel()
        driving = doc
        navigator.simulated = true
        val route = Route(doc)
        drive = scope.launch {
            var m = 0.0
            while (isActive) {
                val p = route.pointAt(m)
                val speed = route.speedAt(m)
                navigator.onFix(NavigationSession.Fix(p[0], p[1], ACCURACY_M, speed), fromSimulation = true)
                renderer()?.onSimulatedFix(
                    Location("tracks-auto-drive").apply {
                        longitude = p[0]
                        latitude = p[1]
                        this.speed = speed.toFloat()
                        accuracy = ACCURACY_M.toFloat()
                        time = System.currentTimeMillis()
                    },
                )
                // Past the end: arrival is the navigator's to call; keep
                // reporting the last point until it does.
                m = (m + speed * TICK_MS / 1000.0).coerceAtMost(route.length)
                delay(TICK_MS)
            }
        }
    }

    /** A route's line, measured, with the speed each stretch was priced at. */
    class Route(private val doc: DirectionsDoc) {
        private val coords = doc.geometry.coordinates
        private val along = Geo.along(coords)
        val length: Double = along.lastOrNull() ?: 0.0

        /** `[lng, lat]` [m] metres along the line. */
        fun pointAt(m: Double): List<Double> {
            if (coords.isEmpty()) return listOf(0.0, 0.0)
            if (coords.size == 1 || m <= 0) return coords.first().take(2)
            if (m >= length) return coords.last().take(2)
            var lo = 0
            var hi = along.lastIndex
            while (hi - lo > 1) {
                val mid = (lo + hi) ushr 1
                if (along[mid] <= m) lo = mid else hi = mid
            }
            val span = along[hi] - along[lo]
            val t = if (span <= 0) 0.0 else (m - along[lo]) / span
            val a = coords[lo]
            val b = coords[hi]
            return listOf(a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
        }

        /**
         * The speed of the step [m] metres in, from its priced time; the
         * route's average where a step has none. Held to what a car might do,
         * so a step priced oddly does not teleport the test car.
         */
        fun speedAt(m: Double): Double {
            val stepIndex = doc.steps.indexOfLast { it.at in along.indices && along[it.at] <= m }
            val step = doc.steps.getOrNull(stepIndex)
            val own = step?.let { s -> s.durationS?.takeIf { it > 0 && s.distanceM > 0 }?.let { s.distanceM / it } }
            val average = doc.summary.durationS?.takeIf { it > 0 && doc.summary.distanceM > 0 }?.let { doc.summary.distanceM / it }
            return (own ?: average ?: DEFAULT_MPS).coerceIn(MIN_MPS, MAX_MPS)
        }
    }

    companion object {
        private const val TICK_MS = 1000L
        private const val ACCURACY_M = 5.0
        const val DEFAULT_MPS = 13.9
        const val MIN_MPS = 3.0
        const val MAX_MPS = 35.0
    }
}
