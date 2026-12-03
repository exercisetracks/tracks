// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.car

import androidx.car.app.model.Action
import androidx.car.app.navigation.model.NavigationTemplate
import androidx.car.app.navigation.model.RoutingInfo
import androidx.car.app.testing.TestCarContext
import androidx.car.app.testing.navigation.TestNavigationManager
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.LifecycleRegistry
import androidx.test.core.app.ApplicationProvider
import com.tracks.app.map.PhoneDirections
import com.tracks.app.nav.Navigator
import com.tracks.app.ui.status.StatusBoard
import com.tracks.core.nav.DirectionsDoc
import com.tracks.core.nav.LineGeometry
import com.tracks.core.nav.Maneuver
import com.tracks.core.nav.NavigationSession
import com.tracks.core.nav.PhoneRouteStop
import com.tracks.core.nav.RouteStep
import com.tracks.core.nav.RouteSummary
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import android.os.Looper
import org.robolectric.annotation.Config

/**
 * The car's one screen and what the host is told, driven by the phone's
 * own [Navigator] as on the road: idle, a trip started on the phone, the
 * first fix, the end. The map itself needs a real surface and is not drawn
 * here; the renderer only answers which view and whether it follows.
 */
@OptIn(ExperimentalCoroutinesApi::class)
@RunWith(RobolectricTestRunner::class)
@Config(application = android.app.Application::class)
class CarScreenTest {

    private val carContext = TestCarContext.createCarContext(ApplicationProvider.getApplicationContext())
    private val dLat = 1.0 / 111_194.9
    private fun north(m: Double) = 46.0 + m * dLat

    private val doc = DirectionsDoc(
        "car",
        LineGeometry(coordinates = (0..20).map { listOf(11.0, north(it * 100.0)) }),
        RouteSummary(2000.0, 180.0, "brouter", 0, 0),
        listOf(
            RouteStep(Maneuver("depart"), 0, 2000.0, null, 180.0),
            RouteStep(Maneuver("arrive"), 20, 0.0),
        ),
    )
    private val stops = listOf(PhoneRouteStop(11.0, north(0.0), null), PhoneRouteStop(11.0, north(2000.0), "the depot"))

    private val navigator = Navigator(
        route = { _, _, _ -> PhoneDirections.Answer(doc, onPhone = true) },
        status = StatusBoard(),
        scope = TestScope(UnconfinedTestDispatcher()),
    )
    private val guidance = CarGuidance { false }
    private val renderer = CarMapRenderer(carContext, navigator, { null }, TestScope(), {})
    private val screen = CarMapScreen(carContext, navigator, renderer, guidance)

    private fun template(): NavigationTemplate = assertIs(screen.onGetTemplate())

    private fun startTrip() = navigator.start(PhoneDirections.Answer(doc, true), stops, "car", false)

    private fun fixAt(m: Double) {
        navigator.onFix(NavigationSession.Fix(11.0, north(m), accuracyM = 5.0, speedMps = 13.0))
        shadowOf(Looper.getMainLooper()).idle()
    }

    @Test
    fun with_no_trip_the_car_shows_the_map_and_its_buttons_only() {
        val t = template()
        assertNull(t.navigationInfo)
        assertNull(t.destinationTravelEstimate)
        assertEquals(1, t.actionStrip?.actions?.size, "the view switch, and no End")
        // Following: zoom in, zoom out and the host's pan, with no recentre.
        val map = t.mapActionStrip!!.actions
        assertEquals(3, map.size)
        assertEquals(Action.TYPE_PAN, map.last().type)
    }

    @Test
    fun a_trip_started_on_the_phone_appears_on_the_car_with_an_end_button() {
        startTrip()
        val t = template()
        assertIs<RoutingInfo>(t.navigationInfo)
        val titles = t.actionStrip!!.actions.mapNotNull { it.title?.toString() }
        assertEquals(listOf("End"), titles)
    }

    @Test
    fun the_cars_end_button_ends_the_trip_on_the_phone_too() {
        startTrip()
        val end = template().actionStrip!!.actions.single { it.title?.toString() == "End" }
        end.onClickDelegate!!.sendClick(TestCallback)
        assertNull(navigator.state.value)
    }

    @Test
    fun the_view_switch_turns_heading_up_to_north_up_and_back() {
        assertEquals(CarMapRenderer.View.HeadingUp, renderer.view)
        template().actionStrip!!.actions.first().onClickDelegate!!.sendClick(TestCallback)
        assertEquals(CarMapRenderer.View.NorthUp, renderer.view)
        template().actionStrip!!.actions.first().onClickDelegate!!.sendClick(TestCallback)
        assertEquals(CarMapRenderer.View.HeadingUp, renderer.view)
    }

    @Test
    fun the_host_is_told_navigation_started_and_given_the_trip_once_per_visible_change() {
        val owner = Owner()
        CarNavigation(carContext, navigator, guidance).also { owner.lifecycle.addObserver(it) }
        owner.registry.currentState = Lifecycle.State.CREATED
        val host = carContext.getCarService(TestNavigationManager::class.java)

        startTrip()
        fixAt(0.0)
        fixAt(3.0) // moves the distance within its rounding: no new trip
        shadowOf(Looper.getMainLooper()).idle()
        assertEquals(1, host.navigationStartedCount)
        val sent = host.tripsSent.size
        assertTrue(sent in 1..3, "a loading trip, then the first guided one; got $sent")
        assertFalse(host.tripsSent.last().isLoading)

        navigator.end()
        shadowOf(Looper.getMainLooper()).idle()
        assertEquals(1, host.navigationEndedCount)
    }

    @Test
    fun the_host_stopping_navigation_ends_the_trip_on_the_phone() {
        val owner = Owner()
        CarNavigation(carContext, navigator, guidance).also { owner.lifecycle.addObserver(it) }
        owner.registry.currentState = Lifecycle.State.CREATED
        startTrip()
        shadowOf(Looper.getMainLooper()).idle()
        carContext.getCarService(TestNavigationManager::class.java).navigationManagerCallback!!.onStopNavigation()
        assertNull(navigator.state.value)
    }

    private class Owner : LifecycleOwner {
        val registry = LifecycleRegistry(this)
        override val lifecycle: Lifecycle get() = registry
    }

    private object TestCallback : androidx.car.app.OnDoneCallback {
        override fun onSuccess(response: androidx.car.app.serialization.Bundleable?) = Unit
        override fun onFailure(response: androidx.car.app.serialization.Bundleable) = Unit
    }
}
