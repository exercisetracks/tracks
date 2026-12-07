// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.car

import androidx.car.app.CarContext
import androidx.car.app.navigation.NavigationManager
import androidx.car.app.navigation.NavigationManagerCallback
import androidx.lifecycle.DefaultLifecycleObserver
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.lifecycleScope
import com.tracks.app.nav.Navigator
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch

/**
 * Tells the car that Tracks is navigating, and where to.
 *
 * The host needs to know: it stops another app's guidance when this one
 * starts, it may show the next turn in an instrument cluster or a
 * notification, and it tells the app to stop when the driver starts guidance
 * elsewhere. That stop ends the trip on the phone too ([Navigator.end]), as
 * the phone's End button does: there is one trip, shown in two places.
 *
 * Arrival ends the host's navigation at once, as other navigation apps do.
 * The car screen still says "You have arrived" until Done, or until the trip
 * ends by itself a little later ([Navigator.ARRIVED_END_MS]).
 *
 * The car going away (this session ending: the engine off, the phone
 * unplugged) is how the phone learns that a drive may be over.
 * [Navigator.carLeft] ends a trip whose car went away near the destination,
 * so nobody has to end it on the phone; anywhere else the trip goes on, and
 * [onCreate] shows it again when the car comes back.
 */
internal class CarNavigation(
    carContext: CarContext,
    private val navigator: Navigator,
    private val guidance: CarGuidance,
    /** The host asked for its test drive ([CarAutoDrive]). */
    private val onAutoDrive: () -> Unit,
) : DefaultLifecycleObserver {

    private val manager = carContext.getCarService(NavigationManager::class.java)
    private var navigating = false
    private var shown: Any? = null
    private var job: Job? = null

    override fun onCreate(owner: LifecycleOwner) {
        manager.setNavigationManagerCallback(
            object : NavigationManagerCallback {
                override fun onStopNavigation() {
                    navigating = false
                    navigator.end()
                }

                override fun onAutoDriveEnabled() = onAutoDrive()
            },
        )
        job = owner.lifecycleScope.launch {
            navigator.state.collect { st ->
                if (st == null || st.arrived) {
                    if (navigating) {
                        navigating = false
                        manager.navigationEnded()
                    }
                    shown = null
                    return@collect
                }
                if (!navigating) {
                    manager.navigationStarted()
                    navigating = true
                }
                val now = guidance.shownOf(st)
                if (now != shown) {
                    shown = now
                    manager.updateTrip(guidance.trip(st))
                }
            }
        }
    }

    override fun onDestroy(owner: LifecycleOwner) {
        job?.cancel()
        if (navigating) manager.navigationEnded()
        navigating = false
        manager.clearNavigationManagerCallback()
        navigator.carLeft()
    }
}
