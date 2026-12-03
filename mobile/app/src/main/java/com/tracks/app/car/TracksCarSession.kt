// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.car

import android.content.Intent
import android.util.Log
import androidx.car.app.AppManager
import androidx.car.app.Screen
import androidx.car.app.Session
import androidx.lifecycle.DefaultLifecycleObserver
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.lifecycleScope
import com.tracks.app.TracksApplication
import com.tracks.core.format.Units
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * One connection to a car: its screen, its map and the trip it is told
 * about. Everything comes from the phone's own [com.tracks.app.AppContainer]
 * (the same [com.tracks.app.nav.Navigator] the phone guides with), so the
 * car is a second view of the phone's state and never a second copy of it.
 */
internal class TracksCarSession : Session() {

    private var renderer: CarMapRenderer? = null

    override fun onCreateScreen(intent: Intent): Screen {
        val container = (carContext.applicationContext as TracksApplication).container
        val navigator = container.navigator
        val guidance = CarGuidance { Units.imperial }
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
        carContext.getCarService(AppManager::class.java).setSurfaceCallback(renderer)
        lifecycle.addObserver(CarNavigation(carContext, navigator, guidance))
        lifecycle.addObserver(
            object : DefaultLifecycleObserver {
                override fun onDestroy(owner: LifecycleOwner) {
                    this@TracksCarSession.renderer?.release()
                    this@TracksCarSession.renderer = null
                }
            },
        )
        return screen
    }

    private companion object {
        const val TAG = "TracksCar"
    }
}
