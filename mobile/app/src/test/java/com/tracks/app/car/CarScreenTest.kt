// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.car

import androidx.car.app.model.Action
import androidx.car.app.navigation.model.MessageInfo
import androidx.car.app.navigation.model.NavigationTemplate
import androidx.car.app.navigation.model.RoutingInfo
import androidx.car.app.testing.TestCarContext
import androidx.car.app.testing.navigation.TestNavigationManager
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.LifecycleRegistry
import androidx.test.core.app.ApplicationProvider
import com.tracks.app.R
import com.tracks.app.car.CarMapRenderer.View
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

    private val app: android.app.Application = ApplicationProvider.getApplicationContext()
    private val carContext = TestCarContext.createCarContext(app).also {
        // A driver who has already allowed location; the prompt has its own test.
        shadowOf(app).grantPermissions(android.Manifest.permission.ACCESS_FINE_LOCATION)
        // The host's handshake sets this; TestCarContext has no setter. Gearslip
        // offers 8, so taps on the map arrive (SurfaceCallback.onClick, API 5).
        androidx.car.app.CarContext::class.java.getDeclaredField("mCarAppApiLevel")
            .apply { isAccessible = true }.setInt(it, 8)
    }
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
        // No End: the top strip holds the view switch alone, and no app icon.
        val top = t.actionStrip!!.actions
        assertEquals(listOf(R.drawable.ic_car_north_up), top.map { it.icon!!.icon!!.resId })
        assertTrue(top.none { it == Action.APP_ICON })
        // The map's edge: zoom in over zoom out.
        val icons = t.mapActionStrip!!.actions.map { it.icon!!.icon!!.resId }
        assertEquals(listOf(R.drawable.ic_car_zoom_in, R.drawable.ic_car_zoom_out), icons)
    }

    /**
     * On a short screen four buttons (with re-centre and the host's pan)
     * split into two columns, one a pan button that looked like a menu, and
     * three still made a grid. Two stand in one column under the top strip's
     * view button, however the map is moved.
     */
    @Test
    fun the_map_s_edge_keeps_two_buttons_and_no_pan_button_when_panned() {
        renderer.onPanMode(true)
        val map = template().mapActionStrip!!.actions
        assertEquals(2, map.size)
        assertTrue(map.none { it.type == Action.TYPE_PAN })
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

    private val viewIcons = setOf(R.drawable.ic_car_heading_up, R.drawable.ic_car_north_up, R.drawable.ic_car_overview)

    private fun viewButton() = template().actionStrip!!.actions.single { it.icon?.icon?.resId in viewIcons }

    private fun tapView() = viewButton().onClickDelegate!!.sendClick(TestCallback)

    private fun viewIcon(): Int = viewButton().icon!!.icon!!.resId

    @Test
    fun with_no_route_the_view_button_turns_heading_up_to_north_up_and_back() {
        assertEquals(View.HeadingUp, renderer.shownView)
        tapView()
        assertEquals(View.NorthUp, renderer.shownView)
        tapView()
        assertEquals(View.HeadingUp, renderer.shownView)
    }

    /** Google Maps' three: following in perspective, flat and north up, and the whole route. */
    @Test
    fun during_a_trip_the_view_button_also_shows_the_whole_route() {
        startTrip()
        tapView()
        assertEquals(View.NorthUp, renderer.shownView)
        tapView()
        assertEquals(View.Overview, renderer.shownView)
        tapView()
        assertEquals(View.HeadingUp, renderer.shownView)
    }

    @Test
    fun the_view_button_shows_the_view_a_tap_turns_to() {
        assertEquals(R.drawable.ic_car_north_up, viewIcon())
        tapView()
        assertEquals(R.drawable.ic_car_heading_up, viewIcon(), "no route: north up turns back to heading up")
        startTrip()
        assertEquals(R.drawable.ic_car_overview, viewIcon())
        tapView()
        assertEquals(R.drawable.ic_car_heading_up, viewIcon())
    }

    /**
     * The two-way switch only changed its icon once the map was panned, and
     * a drag on the map is all it takes to pan it: on a car the button
     * seemed not to work at times.
     */
    @Test
    fun choosing_a_view_on_a_panned_map_takes_the_camera_back_to_it() {
        renderer.onPanMode(true)
        assertFalse(renderer.following)
        tapView()
        assertTrue(renderer.following)
        assertEquals(2, template().mapActionStrip!!.actions.size, "the column is unchanged")
    }

    @Test
    fun an_overview_with_no_route_left_shows_north_up_until_the_next_trip() {
        startTrip()
        tapView()
        tapView()
        navigator.end()
        assertEquals(View.NorthUp, renderer.shownView)
        startTrip()
        assertEquals(View.Overview, renderer.shownView)
    }

    /**
     * Google Maps forgets a driver's zoom between drives. Here each view
     * keeps its own, so the perspective view, once set closer, stays closer.
     */
    @Test
    fun each_view_keeps_its_own_zoom_for_the_next_drive() {
        renderer.zoomBy(1.0)
        tapView()
        renderer.zoomBy(-1.0)
        renderer.zoomBy(-1.0)
        val next = CarMapRenderer(carContext, navigator, { null }, TestScope(), {})
        assertEquals(1.0, next.zoomShift(View.HeadingUp))
        assertEquals(-2.0, next.zoomShift(View.NorthUp))
        assertEquals(0.0, next.zoomShift(View.Overview))
    }

    /** Recentring used to throw the driver's zoom away. */
    @Test
    fun recentring_keeps_the_zoom_the_view_was_given() {
        renderer.zoomBy(1.0)
        renderer.onPanMode(true)
        // Zooming a panned map is the map's alone, not the view's.
        renderer.zoomBy(3.0)
        renderer.recenter()
        assertEquals(1.0, renderer.zoomShift(View.HeadingUp))
    }

    @Test
    fun the_host_is_told_navigation_started_and_given_the_trip_once_per_visible_change() {
        val owner = Owner()
        CarNavigation(carContext, navigator, guidance) {}.also { owner.lifecycle.addObserver(it) }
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
        CarNavigation(carContext, navigator, guidance) {}.also { owner.lifecycle.addObserver(it) }
        owner.registry.currentState = Lifecycle.State.CREATED
        startTrip()
        shadowOf(Looper.getMainLooper()).idle()
        carContext.getCarService(TestNavigationManager::class.java).navigationManagerCallback!!.onStopNavigation()
        assertNull(navigator.state.value)
    }

    @Test
    fun without_location_the_car_asks_for_it_and_says_to_look_at_the_phone_only_when_safe() {
        shadowOf(app).denyPermissions(android.Manifest.permission.ACCESS_FINE_LOCATION)
        val t = template()
        val info = assertIs<MessageInfo>(t.navigationInfo)
        assertTrue(info.text.toString().contains("when it is safe"), info.text.toString())
        assertTrue(t.actionStrip!!.actions.any { it.title?.toString() == "Allow" })
    }

    @Test
    fun a_line_for_the_driver_is_shown_where_the_turn_card_goes_and_cleared() {
        screen.say("No places found for unobtainium")
        assertEquals("No places found for unobtainium", assertIs<MessageInfo>(template().navigationInfo).title.toString())
        screen.say(null)
        assertNull(template().navigationInfo)
    }

    @Test
    fun the_chosen_view_is_kept_for_the_next_drive() {
        renderer.cycleView()
        val next = CarMapRenderer(carContext, navigator, { null }, TestScope(), {})
        assertEquals(View.NorthUp, next.view)
    }

    @Test
    fun entering_pan_mode_lets_go_of_the_car() {
        // No map is drawn here, so letting go is all that can be seen.
        assertTrue(renderer.following)
        renderer.onPanMode(true)
        assertFalse(renderer.following)
        // Re-centre is drawn on the map, not added to the column (tapsReachMap).
        assertTrue(renderer.tapsReachMap)
        assertEquals(2, template().mapActionStrip!!.actions.size, "the column is unchanged")
    }

    @Test
    fun the_hosts_test_drive_guides_the_trip_and_the_phones_gps_is_ignored_meanwhile() {
        val drive = CarAutoDrive(navigator, { null }, TestScope(UnconfinedTestDispatcher()))
        val owner = Owner()
        CarNavigation(carContext, navigator, guidance) { drive.enable() }.also { owner.lifecycle.addObserver(it) }
        owner.registry.currentState = Lifecycle.State.CREATED
        carContext.getCarService(TestNavigationManager::class.java).navigationManagerCallback!!.onAutoDriveEnabled()

        startTrip()
        assertTrue(navigator.simulated)
        val first = navigator.state.value!!.guidance!!
        assertEquals(0.0, first.alongM, 1.0)
        // The phone on the desk, a kilometre on: not where the test car is.
        fixAt(1000.0)
        assertEquals(first, navigator.state.value!!.guidance)

        navigator.end()
        assertFalse(navigator.simulated, "the phone's GPS takes over again")
        drive.stop()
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
