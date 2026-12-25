// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.car

import android.Manifest
import androidx.annotation.DrawableRes
import androidx.car.app.CarContext
import androidx.car.app.Screen
import androidx.car.app.model.Action
import androidx.car.app.model.ActionStrip
import androidx.car.app.model.CarColor
import androidx.car.app.model.CarIcon
import androidx.car.app.model.Template
import androidx.car.app.navigation.model.MessageInfo
import androidx.car.app.navigation.model.NavigationTemplate
import androidx.core.graphics.drawable.IconCompat
import androidx.lifecycle.lifecycleScope
import com.tracks.app.R
import com.tracks.app.nav.Navigator
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/**
 * The car's one screen: the map, with the trip over it when there is one
 * (docs/android-auto-plan.md, "The car screen").
 *
 * A [NavigationTemplate] whatever the state, so the map never leaves the
 * screen: with no trip it carries only the buttons, and with one the host
 * adds its turn card and arrival estimate, laid out as in every navigation
 * app on that car. There is deliberately nothing else: no search, no
 * places, no settings. A trip is started on the phone.
 *
 * The template is rebuilt only when something it shows changes
 * ([CarGuidance.shownOf]), not on every fix: hosts limit how often a
 * template may change, and the map moves by itself between rebuilds.
 *
 * With no trip, the space the turn card would take holds one line when
 * there is something to say: that location is needed, or what became of a
 * destination asked for by voice ([say]). Location is asked for from the
 * car with the host's own flow, which opens the request on the phone; the
 * line says to look at the phone only when it is safe, as Google's review
 * requires (VI-1).
 */
internal class CarMapScreen(
    carContext: CarContext,
    private val navigator: Navigator,
    private val renderer: CarMapRenderer,
    private val guidance: CarGuidance,
) : Screen(carContext) {

    private var shown: Any? = null
    private var message: String? = null
    private var clearing: Job? = null

    init {
        lifecycleScope.launch {
            navigator.state.collect { st ->
                val now = guidance.shownOf(st)
                if (now != shown) {
                    shown = now
                    invalidate()
                }
            }
        }
    }

    override fun onGetTemplate(): Template {
        val st = navigator.state.value
        val builder = NavigationTemplate.Builder()
            .setMapActionStrip(mapActionStrip())
            // A host that enters its own pan mode (by a gesture, without a
            // pan button) says so: the driver wants to look around, so the
            // map stops following at once.
            .setPanModeListener { on -> renderer.onPanMode(on) }
        builder.setActionStrip(actionStrip(st))
        if (st != null) {
            builder.setNavigationInfo(guidance.navigationInfo(st))
            if (!st.arrived) guidance.destinationEstimate(st)?.let(builder::setDestinationTravelEstimate)
        } else if (!renderer.permitted()) {
            builder.setNavigationInfo(MessageInfo.Builder(NEED_LOCATION).setText(LOOK_WHEN_SAFE).build())
        } else {
            message?.let { builder.setNavigationInfo(MessageInfo.Builder(it).build()) }
        }
        return builder.build()
    }

    /**
     * A line for the driver, or null to clear it. Over a trip the turn card
     * has the space, so the trip's voice says it instead: the request was
     * spoken, and an answer heard keeps the driver's eyes on the road. (Not
     * the host's toast: the app has one way of reporting, docs/mobile-status-ui.md,
     * and a toast over the turn card would be a second.)
     */
    fun say(text: String?) {
        clearing?.cancel()
        if (text != null && navigator.state.value != null) {
            navigator.voice?.say(text, false)
            return
        }
        if (message == text) return
        message = text
        invalidate()
        // A result stays a while and then goes; the map is the point.
        if (text != null) clearing = lifecycleScope.launch {
            delay(MESSAGE_MS)
            message = null
            invalidate()
        }
    }

    private fun askForLocation() {
        carContext.requestPermissions(listOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION)) { granted, _ ->
            if (Manifest.permission.ACCESS_FINE_LOCATION in granted) renderer.onPermissionGranted()
            invalidate()
        }
    }

    /**
     * The strip at the top right: the view, then End while there is a trip
     * ("Done" once arrived), or Allow while location is not.
     *
     * The view button is here rather than with the zoom buttons. A short
     * car screen (seen on a wide, low display, 2026-12-24) has room for two
     * map buttons one above the other, and the host laid three out as a grid
     * of two columns; with zoom in and zoom out alone at the map's edge,
     * this strip's view button sits above them, and the three read as the
     * one column wanted. It also fills the strip the template requires,
     * which otherwise held only the app's icon, a button that did nothing.
     *
     * The view button shows the view a tap turns to, as the phone's map
     * button does: heading up, north up, the whole route while there is one,
     * and round again (CarMapRenderer.cycleView). A host too old to pass taps
     * on to the map (CarMapRenderer.tapsReachMap) gets re-centring here, first,
     * while the map is panned; everywhere else it is drawn on the map.
     */
    private fun actionStrip(st: Navigator.State?): ActionStrip = ActionStrip.Builder().apply {
        if (!renderer.following && !renderer.tapsReachMap) addAction(iconAction(R.drawable.ic_car_recenter) { renderer.recenter() })
        val next = CarMapRenderer.next(renderer.shownView, route = st != null)
        addAction(iconAction(viewIcon(next)) { renderer.cycleView() })
        if (st == null && !renderer.permitted()) {
            addAction(Action.Builder().setTitle("Allow").setOnClickListener { askForLocation() }.build())
        }
        if (st != null) {
            addAction(
                Action.Builder()
                    .setTitle(if (st.arrived) "Done" else "End")
                    .setOnClickListener { navigator.end() }
                    .build(),
            )
        }
    }.build()

    /**
     * The map's edge: zoom in and zoom out, one above the other. Two, so they
     * stand as one column on the shortest screen; see [actionStrip] for the
     * view button. There is no pan button: on a touch screen the map is
     * dragged, and the drags arrive by themselves (CarMapRenderer.onScroll).
     * A car worked only by a rotary knob cannot pan, and so never needs
     * re-centring.
     */
    private fun mapActionStrip(): ActionStrip = ActionStrip.Builder()
        .addAction(iconAction(R.drawable.ic_car_zoom_in) { renderer.zoomBy(1.0) })
        .addAction(iconAction(R.drawable.ic_car_zoom_out) { renderer.zoomBy(-1.0) })
        .build()

    @DrawableRes
    private fun viewIcon(view: CarMapRenderer.View): Int = when (view) {
        CarMapRenderer.View.HeadingUp -> R.drawable.ic_car_heading_up
        CarMapRenderer.View.NorthUp -> R.drawable.ic_car_north_up
        CarMapRenderer.View.Overview -> R.drawable.ic_car_overview
    }

    private fun iconAction(@DrawableRes icon: Int, onClick: () -> Unit): Action =
        Action.Builder()
            .setIcon(
                CarIcon.Builder(IconCompat.createWithResource(carContext, icon))
                    // The host's own colour for its buttons, day or night.
                    .setTint(CarColor.DEFAULT)
                    .build(),
            )
            .setOnClickListener(onClick)
            .build()

    private companion object {
        const val MESSAGE_MS = 8_000L
        const val NEED_LOCATION = "Tracks needs your location"
        const val LOOK_WHEN_SAFE = "Allow it on your phone, when it is safe to look"
    }
}
