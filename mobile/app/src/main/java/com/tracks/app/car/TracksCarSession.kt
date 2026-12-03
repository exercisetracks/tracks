// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.car

import android.content.Intent
import android.content.res.Configuration
import android.util.Log
import androidx.car.app.AppManager
import androidx.car.app.CarContext
import androidx.car.app.Screen
import androidx.car.app.ScreenManager
import androidx.car.app.Session
import androidx.lifecycle.DefaultLifecycleObserver
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.lifecycleScope
import com.tracks.app.TracksApplication
import com.tracks.app.nav.NavigationService
import com.tracks.core.format.Units
import com.tracks.core.nav.PhoneRouteStop
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.coroutines.withContext

/**
 * One connection to a car: its screen, its map and the trip it is told
 * about. Everything comes from the phone's own [com.tracks.app.AppContainer]
 * (the same [com.tracks.app.nav.Navigator] the phone guides with), so the
 * car is a second view of the phone's state and never a second copy of it.
 *
 * Besides the screen, the session takes what the host says about the whole
 * app: a destination from the assistant ([CarContext.ACTION_NAVIGATE], at
 * start or later), the switch between day and night, and the test drive.
 */
internal class TracksCarSession : Session() {

    private var renderer: CarMapRenderer? = null
    private var screen: CarMapScreen? = null
    private var destinations: CarDestinations? = null
    private var autoDrive: CarAutoDrive? = null

    override fun onCreateScreen(intent: Intent): Screen {
        val container = (carContext.applicationContext as TracksApplication).container
        val navigator = container.navigator
        val imperial = { Units.imperial }
        val guidance = CarGuidance(imperial)
        lateinit var screen: CarMapScreen
        val renderer = CarMapRenderer(
            carContext = carContext,
            navigator = navigator,
            styleJson = {
                // The phone's cached copy first: a car is often out of
                // signal, and the map should still be there. A phone that has
                // never opened its map has no copy, so ask the server once.
                val cache = container.mapStyleCache()
                withContext(Dispatchers.IO) { cache.read() }
                    ?: if (container.isLinked()) {
                        runCatching { container.client().mapStyleJson() }
                            .onSuccess { fresh -> withContext(Dispatchers.IO) { cache.write(fresh) } }
                            .onFailure { Log.w(TAG, "Could not fetch the map style for the car", it) }
                            .getOrNull()
                    } else {
                        null
                    }
            },
            scope = lifecycleScope,
            onCameraChanged = { screen.invalidate() },
        )
        this.renderer = renderer
        screen = CarMapScreen(carContext, navigator, renderer, guidance)
        this.screen = screen
        destinations = CarDestinations(
            scope = lifecycleScope,
            here = {
                // Asked by voice before the car's map has a fix (the app was
                // started by the request): wait a little for one.
                withTimeoutOrNull(FIX_WAIT_MS) {
                    while (renderer.lastFix == null) delay(FIX_POLL_MS)
                    renderer.lastFix
                }?.let { PhoneRouteStop(it.longitude, it.latitude, null) }
            },
            trip = { navigator.state.value?.let { it.mode to navigator.stopsAhead() } },
            search = { q, lat, lng ->
                // As the phone's map searches: the server's full search when
                // it answers, the downloaded gazetteer when it cannot.
                runCatching { container.client().searchPoiDetailed(q, lat, lng) }.getOrNull()
                    ?: container.offlinePoiData().search(q, lat, lng)
            },
            route = { stops, mode -> container.directions.route(stops.map { listOf(it.lng, it.lat) }, mode) },
            start = { answer, stops, mode ->
                navigator.start(answer, stops, mode, allow4x4 = false)
                // The guidance runs in the phone's navigation service, as a
                // trip started on the phone does. A system that refuses to
                // start it leaves no trip half begun.
                runCatching { NavigationService.start(carContext) }
                    .onFailure {
                        Log.w(TAG, "Could not start guidance from the car", it)
                        navigator.end()
                    }
                    .isSuccess
            },
            say = { text -> this.screen?.say(text) },
            choose = { title, places, pick ->
                val from = renderer.lastFix?.let { it.latitude to it.longitude }
                carContext.getCarService(ScreenManager::class.java)
                    .push(CarPlaceChoice(carContext, title, places, from, imperial, pick))
            },
        )
        autoDrive = CarAutoDrive(navigator, { this.renderer }, lifecycleScope)
        carContext.getCarService(AppManager::class.java).setSurfaceCallback(renderer)
        lifecycle.addObserver(CarNavigation(carContext, navigator, guidance) { autoDrive?.enable() })
        lifecycle.addObserver(
            object : DefaultLifecycleObserver {
                override fun onDestroy(owner: LifecycleOwner) {
                    autoDrive?.stop()
                    autoDrive = null
                    this@TracksCarSession.renderer?.release()
                    this@TracksCarSession.renderer = null
                    this@TracksCarSession.screen = null
                    destinations = null
                }
            },
        )
        navigate(intent)
        return screen
    }

    /** A destination while the app is already open. */
    override fun onNewIntent(intent: Intent) {
        // A destination is shown on the map screen, under any choice left open.
        carContext.getCarService(ScreenManager::class.java).popToRoot()
        navigate(intent)
    }

    override fun onCarConfigurationChanged(newConfiguration: Configuration) {
        renderer?.setNight(carContext.isDarkMode)
    }

    private fun navigate(intent: Intent) {
        if (intent.action != CarContext.ACTION_NAVIGATE) return
        val request = GeoRequest.parse(intent.dataString) ?: return
        destinations?.handle(request)
    }

    private companion object {
        const val TAG = "TracksCar"
        const val FIX_WAIT_MS = 15_000L
        const val FIX_POLL_MS = 250L
    }
}
