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
     * End while there is a trip ("Done" once arrived), and Allow while
     * location is not. Often neither: the view button that used to fill
     * the strip now stands with the zoom buttons. NavigationTemplate will
     * not build without a strip, and the library refuses an empty one, so
     * then it holds only the app's icon, which does nothing when tapped.
     */
    private fun actionStrip(st: Navigator.State?): ActionStrip {
        val actions = buildList {
            if (st == null && !renderer.permitted()) {
                add(Action.Builder().setTitle("Allow").setOnClickListener { askForLocation() }.build())
            }
            if (st != null) {
                add(
                    Action.Builder()
                        .setTitle(if (st.arrived) "Done" else "End")
                        .setOnClickListener { navigator.end() }
                        .build(),
                )
            }
        }
        if (actions.isEmpty()) return ActionStrip.Builder().addAction(Action.APP_ICON).build()
        return ActionStrip.Builder().apply { actions.forEach(::addAction) }.build()
    }

    /**
     * The column at the map's edge: zoom in, zoom out, and the view. Three,
     * so it stands as one column on a short screen too: with four (re-centre
     * and the host's pan button as well) a short screen split it into two
     * columns, one of them the pan button, which looks like a menu.
     *
     * There is no pan button: on a touch screen the map is dragged, and the
     * drags arrive by themselves (CarMapRenderer.onScroll). A car worked
     * only by a rotary knob cannot pan, and so never needs re-centring.
     * Re-centring is a button at the foot of the map while it is panned
     * (CarMapRenderer.tapsReachMap); a host too old to pass taps on keeps it
     * here instead, first, where the eye finds it.
     *
     * The view button shows the view a tap turns to, as the phone's map
     * button does: heading up, north up, the whole route while there is one,
     * and round again (CarMapRenderer.cycleView).
     */
    private fun mapActionStrip(): ActionStrip = ActionStrip.Builder().apply {
        if (!renderer.following && !renderer.tapsReachMap) addAction(iconAction(R.drawable.ic_car_recenter) { renderer.recenter() })
        addAction(iconAction(R.drawable.ic_car_zoom_in) { renderer.zoomBy(1.0) })
        addAction(iconAction(R.drawable.ic_car_zoom_out) { renderer.zoomBy(-1.0) })
        val next = CarMapRenderer.next(renderer.shownView, route = navigator.state.value != null)
        addAction(iconAction(viewIcon(next)) { renderer.cycleView() })
    }.build()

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
