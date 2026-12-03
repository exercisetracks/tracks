// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.car

import androidx.annotation.DrawableRes
import androidx.car.app.CarContext
import androidx.car.app.Screen
import androidx.car.app.model.Action
import androidx.car.app.model.ActionStrip
import androidx.car.app.model.CarColor
import androidx.car.app.model.CarIcon
import androidx.car.app.model.Template
import androidx.car.app.navigation.model.NavigationTemplate
import androidx.core.graphics.drawable.IconCompat
import androidx.lifecycle.lifecycleScope
import com.tracks.app.R
import com.tracks.app.nav.Navigator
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
 */
internal class CarMapScreen(
    carContext: CarContext,
    private val navigator: Navigator,
    private val renderer: CarMapRenderer,
    private val guidance: CarGuidance,
) : Screen(carContext) {

    private var shown: Any? = null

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
            .setActionStrip(actionStrip(st))
            .setMapActionStrip(mapActionStrip())
            // The host draws its own pan controls; the map hears the drags
            // through the renderer either way.
            .setPanModeListener { }
        if (st != null) {
            builder.setNavigationInfo(guidance.navigationInfo(st))
            if (!st.arrived) guidance.destinationEstimate(st)?.let(builder::setDestinationTravelEstimate)
        }
        return builder.build()
    }

    /** The view switch, and End while there is a trip ("Done" once arrived). */
    private fun actionStrip(st: Navigator.State?): ActionStrip = ActionStrip.Builder().apply {
        // The button shows what a tap turns to, as the phone's map button
        // does: the compass returns north up, the arrow turns heading up.
        addAction(
            if (renderer.view == CarMapRenderer.View.HeadingUp) iconAction(R.drawable.ic_car_north_up) { renderer.toggleView() }
            else iconAction(R.drawable.ic_car_heading_up) { renderer.toggleView() },
        )
        if (st != null) {
            addAction(
                Action.Builder()
                    .setTitle(if (st.arrived) "Done" else "End")
                    .setOnClickListener { navigator.end() }
                    .build(),
            )
        }
    }.build()

    /** Along the map's edge: recentre once panned away, the zoom pair, and the host's pan. */
    private fun mapActionStrip(): ActionStrip = ActionStrip.Builder().apply {
        if (!renderer.following) addAction(iconAction(R.drawable.ic_car_recenter) { renderer.recenter() })
        addAction(iconAction(R.drawable.ic_car_zoom_in) { renderer.zoomBy(1.0) })
        addAction(iconAction(R.drawable.ic_car_zoom_out) { renderer.zoomBy(-1.0) })
        addAction(Action.PAN)
    }.build()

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
}
