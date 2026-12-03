// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.car

import android.Manifest
import android.annotation.SuppressLint
import android.app.Presentation
import android.content.pm.PackageManager
import android.graphics.Point
import android.graphics.Rect
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.os.Looper
import android.util.Log
import androidx.car.app.CarContext
import androidx.car.app.SurfaceCallback
import androidx.car.app.SurfaceContainer
import androidx.core.content.ContextCompat
import com.tracks.app.nav.Navigator
import com.tracks.app.ui.map.DirectionsViewModel
import com.tracks.app.ui.map.drawDirections
import com.tracks.core.nav.DirectionsDoc
import com.tracks.core.nav.Geo
import com.tracks.core.nav.NavigationSession
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import org.maplibre.android.MapLibre
import org.maplibre.android.camera.CameraPosition
import org.maplibre.android.camera.CameraUpdateFactory
import org.maplibre.android.location.LocationComponentActivationOptions
import org.maplibre.android.location.LocationComponentOptions
import org.maplibre.android.location.modes.CameraMode
import org.maplibre.android.location.modes.RenderMode
import org.maplibre.android.maps.MapLibreMap
import org.maplibre.android.maps.MapView
import org.maplibre.android.maps.Style
import kotlin.math.ln

/**
 * The map on the car's screen (docs/android-auto-plan.md, "How it fits
 * together").
 *
 * The host lends the app a [android.view.Surface] and passes on the
 * driver's gestures. MapLibre has no renderer that draws straight into a
 * bare surface, so the surface becomes a private [VirtualDisplay] and a
 * [Presentation] on it holds an ordinary [MapView]. That is the phone's map:
 * the same style, the same route layers ([drawDirections]) and the same
 * location puck, at the car screen's size and density. The view sees no
 * touches; the host's gestures arrive here and are applied to the camera.
 *
 * The camera follows the puck in one of two views, as Google Maps does:
 * north up and flat, or heading up, tilted, with the puck low on the screen
 * so the road ahead has the room. Panning lets go of the puck until
 * recentred. While following, the zoom closes in at town speeds and opens
 * out on a highway; the zoom buttons shift it, until the next recentre.
 *
 * Location is the phone's GPS, asked for only while the car screen has a
 * map (the surface exists). While a trip is guided along its line the puck
 * is drawn at the matched point on the line, pointing along it, so the
 * arrow keeps to the road between fixes as drivers expect; off the line it
 * is the raw fix again, since that is where the car is.
 */
internal class CarMapRenderer(
    private val carContext: CarContext,
    private val navigator: Navigator,
    /** The style document; the phone's cached copy of the server's. */
    private val styleJson: suspend () -> String?,
    private val scope: CoroutineScope,
    /** Following or the view changed: the screen's buttons depend on both. */
    private val onCameraChanged: () -> Unit,
) : SurfaceCallback {

    enum class View { NorthUp, HeadingUp }

    var view: View = View.HeadingUp
        private set

    /** The camera keeps to the puck; false once the map is panned. */
    var following: Boolean = true
        private set

    private var display: VirtualDisplay? = null
    private var presentation: Presentation? = null
    private var mapView: MapView? = null
    private var map: MapLibreMap? = null
    private var style: Style? = null
    private var visible: Rect? = null
    private var styleJob: Job? = null
    private var stateJob: Job? = null

    private var zoomShift = 0.0
    private var speedMps = 0.0
    private var drawn: Pair<DirectionsDoc?, Any?>? = null
    private var docAlong: Pair<DirectionsDoc, DoubleArray>? = null
    private var listening = false

    private val locationManager get() = carContext.getSystemService(LocationManager::class.java)

    private val listener = LocationListener { fix -> onFix(fix) }

    // ── Surface ──────────────────────────────────────────────────────────────

    override fun onSurfaceAvailable(surfaceContainer: SurfaceContainer) {
        val surface = surfaceContainer.surface ?: return
        release()
        val dm = carContext.getSystemService(DisplayManager::class.java) ?: return
        val vd = dm.createVirtualDisplay(
            "Tracks car map", surfaceContainer.width, surfaceContainer.height, surfaceContainer.dpi,
            surface, DisplayManager.VIRTUAL_DISPLAY_FLAG_OWN_CONTENT_ONLY,
        ) ?: return
        display = vd
        MapLibre.getInstance(carContext.applicationContext)
        val p = Presentation(carContext, vd.display)
        // The presentation's context carries the car screen's density, so
        // text and line widths are sized for the car, not the phone.
        val v = MapView(p.context)
        v.onCreate(null)
        p.setContentView(v)
        runCatching { p.show() }.onFailure {
            Log.w(TAG, "could not show the map on the car's display", it)
            v.onDestroy()
            vd.release()
            display = null
            return
        }
        v.onStart()
        v.onResume()
        presentation = p
        mapView = v
        v.getMapAsync { m ->
            map = m
            m.uiSettings.apply {
                // Nothing on the car's map is touched directly; the host's
                // buttons stand in for MapLibre's own.
                isCompassEnabled = false
                isLogoEnabled = false
                isAttributionEnabled = false
                setAllGesturesEnabled(false)
            }
            loadStyle(m)
        }
        startListening()
        stateJob = scope.launch { navigator.state.collect { onState(it) } }
    }

    override fun onVisibleAreaChanged(visibleArea: Rect) {
        visible = Rect(visibleArea)
        applyCamera(animate = true)
    }

    override fun onStableAreaChanged(stableArea: Rect) = Unit

    override fun onSurfaceDestroyed(surfaceContainer: SurfaceContainer) = release()

    /** Tear the map down: the surface went, or the session did. */
    fun release() {
        stopListening()
        styleJob?.cancel()
        stateJob?.cancel()
        styleJob = null
        stateJob = null
        mapView?.let {
            it.onPause()
            it.onStop()
            it.onDestroy()
        }
        runCatching { presentation?.dismiss() }
        display?.release()
        mapView = null
        presentation = null
        display = null
        map = null
        style = null
        drawn = null
    }

    private fun loadStyle(m: MapLibreMap) {
        styleJob = scope.launch {
            val json = runCatching { styleJson() }.getOrNull() ?: BLANK_STYLE
            m.setStyle(Style.Builder().fromJson(json)) { s ->
                style = s
                drawn = null
                activatePuck(m, s)
                onState(navigator.state.value)
                applyCamera(animate = false)
            }
        }
    }

    // ── Gestures, from the host ──────────────────────────────────────────────

    override fun onScroll(distanceX: Float, distanceY: Float) {
        val m = map ?: return
        letGo()
        // The host passes GestureDetector's distances, previous minus
        // current; the map moves with the finger, so the other way.
        m.scrollBy(-distanceX, -distanceY)
    }

    override fun onFling(velocityX: Float, velocityY: Float) {
        val m = map ?: return
        letGo()
        m.scrollBy(velocityX * FLING_S, velocityY * FLING_S, FLING_MS)
    }

    override fun onScale(focusX: Float, focusY: Float, scaleFactor: Float) {
        if (scaleFactor <= 0f) return
        val delta = ln(scaleFactor.toDouble()) / ln(2.0)
        if (following) {
            // A pinch while following zooms about the puck and keeps
            // following, as on the phone.
            zoomShift += delta
            applyCamera(animate = false)
        } else {
            map?.moveCamera(CameraUpdateFactory.zoomBy(delta, Point(focusX.toInt(), focusY.toInt())))
        }
    }

    // ── Buttons, from the screen ─────────────────────────────────────────────

    fun zoomBy(levels: Double) {
        val m = map ?: return
        if (following) {
            zoomShift = (zoomShift + levels).coerceIn(-6.0, 4.0)
            applyCamera(animate = true)
        } else {
            m.animateCamera(CameraUpdateFactory.zoomBy(levels), BUTTON_MS)
        }
    }

    fun toggleView() {
        view = if (view == View.HeadingUp) View.NorthUp else View.HeadingUp
        applyCamera(animate = true)
        onCameraChanged()
    }

    fun recenter() {
        following = true
        zoomShift = 0.0
        applyCamera(animate = true)
        onCameraChanged()
    }

    private fun letGo() {
        if (!following) return
        following = false
        map?.locationComponent?.takeIf { it.isLocationComponentActivated }?.cameraMode = CameraMode.NONE
        onCameraChanged()
    }

    // ── Camera ───────────────────────────────────────────────────────────────

    private fun applyCamera(animate: Boolean) {
        val m = map ?: return
        val lc = m.locationComponent.takeIf { it.isLocationComponentActivated }
        val ms = if (animate) BUTTON_MS.toLong() else 0L
        if (following && lc != null) {
            lc.cameraMode = if (view == View.HeadingUp) CameraMode.TRACKING_GPS else CameraMode.TRACKING_GPS_NORTH
            lc.paddingWhileTracking(padding(), ms)
            lc.tiltWhileTracking(if (view == View.HeadingUp) HEADING_TILT else 0.0, ms)
            lc.zoomWhileTracking(targetZoom(), ms)
        } else if (view == View.NorthUp) {
            val at = m.cameraPosition
            if (at.bearing != 0.0 || at.tilt != 0.0) {
                m.animateCamera(CameraUpdateFactory.newCameraPosition(CameraPosition.Builder(at).bearing(0.0).tilt(0.0).build()), BUTTON_MS)
            }
        }
    }

    /**
     * Keep the puck inside the area the host leaves uncovered. Heading up,
     * the top of that area is padded out too, which puts the puck about
     * three quarters of the way down: the road ahead is what matters.
     */
    private fun padding(): DoubleArray {
        val v = mapView ?: return DoubleArray(4)
        val area = visible ?: Rect(0, 0, v.width, v.height)
        val left = area.left.toDouble()
        val right = (v.width - area.right).coerceAtLeast(0).toDouble()
        val bottom = (v.height - area.bottom).coerceAtLeast(0).toDouble()
        var top = area.top.toDouble()
        if (view == View.HeadingUp) top += area.height() * HEADING_PUCK_SHIFT
        return doubleArrayOf(left, top, right, bottom)
    }

    /** Closer at walking and town speeds, wider on a highway, plus the driver's shift. */
    private fun targetZoom(): Double = (zoomForSpeed(speedMps) + zoomShift).coerceIn(3.0, 19.5)

    // ── Location ─────────────────────────────────────────────────────────────

    private fun permitted(): Boolean =
        ContextCompat.checkSelfPermission(carContext, Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED

    @SuppressLint("MissingPermission") // checked in permitted()
    private fun startListening() {
        if (listening || !permitted()) return
        val lm = locationManager ?: return
        runCatching {
            lm.requestLocationUpdates(LocationManager.GPS_PROVIDER, FIX_MS, 0f, listener, Looper.getMainLooper())
            listening = true
            lm.getLastKnownLocation(LocationManager.GPS_PROVIDER)?.let(::onFix)
        }.onFailure { Log.w(TAG, "no GPS for the car map", it) }
    }

    private fun stopListening() {
        if (!listening) return
        listening = false
        runCatching { locationManager?.removeUpdates(listener) }
    }

    @SuppressLint("MissingPermission") // activated only when permitted()
    private fun activatePuck(m: MapLibreMap, s: Style) {
        if (!permitted()) return
        val ctx = mapView?.context ?: return
        val lc = m.locationComponent
        lc.activateLocationComponent(
            LocationComponentActivationOptions.builder(ctx, s)
                // Fixes are pushed in (onFix, onState), so the guided puck
                // can sit on the line; MapLibre's own engine would not know.
                .useDefaultLocationEngine(false)
                .locationComponentOptions(LocationComponentOptions.builder(ctx).trackingGesturesManagement(false).build())
                .build(),
        )
        lc.isLocationComponentEnabled = true
        lc.renderMode = RenderMode.GPS
        // A car screen is a video stream at 30 frames a second at most;
        // drawing the puck's animation faster is work nobody sees.
        lc.setMaxAnimationFps(MAX_FPS)
    }

    private fun onFix(fix: Location) {
        if (fix.hasSpeed()) speedMps = fix.speed.toDouble()
        if (!startedOnLine()) push(fix)
        if (following) {
            val lc = map?.locationComponent?.takeIf { it.isLocationComponentActivated } ?: return
            val want = targetZoom()
            if (kotlin.math.abs((map?.cameraPosition?.zoom ?: want) - want) > ZOOM_SLACK) lc.zoomWhileTracking(want, ZOOM_MS)
        }
    }

    /** A guided trip on its line: the puck comes from the guidance, not the raw fix. */
    private fun startedOnLine(): Boolean {
        val g = navigator.state.value?.guidance ?: return false
        return !g.offRoute && !g.arrived
    }

    private fun onState(st: Navigator.State?) {
        val s = style ?: return
        val key = st?.doc to st?.stops
        if (drawn != key) {
            drawn = key
            drawDirections(
                s, st?.doc,
                // The first stop is where the route began, under the puck.
                st?.stops?.drop(1)?.let { rest -> listOf(null) + rest.map { DirectionsViewModel.Stop(it.lng, it.lat, it.name.orEmpty()) } }
                    ?: emptyList(),
                null,
            )
        }
        val g = st?.guidance ?: return
        if (g.offRoute || g.arrived) return
        val onLine = g.onLine
        push(
            Location("tracks-route").apply {
                longitude = onLine[0]
                latitude = onLine[1]
                bearing = lineBearing(st.doc, g.alongM).toFloat()
                speed = speedMps.toFloat()
                accuracy = 5f
                time = System.currentTimeMillis()
            },
        )
    }

    private fun push(fix: Location) {
        map?.locationComponent?.takeIf { it.isLocationComponentActivated }?.forceLocationUpdate(fix)
    }

    /**
     * Which way the line runs [alongM] metres in: towards a point a little
     * further on, so a vertex a metre ahead does not swing the arrow.
     */
    private fun lineBearing(doc: DirectionsDoc, alongM: Double): Double {
        val coords = doc.geometry.coordinates
        val along = docAlong?.takeIf { it.first === doc }?.second
            ?: Geo.along(coords).also { docAlong = doc to it }
        if (coords.size < 2) return 0.0
        val ahead = along.indexOfFirst { it > alongM + BEARING_LOOKAHEAD_M }.let { if (it < 0) coords.lastIndex else it }
        val behind = (along.indexOfLast { it <= alongM }).coerceIn(0, coords.lastIndex - 1)
        val to = coords[if (ahead > behind) ahead else behind + 1]
        val from = coords[behind]
        return NavigationSession.bearing(from[0], from[1], to[0], to[1])
    }

    companion object {
        private const val TAG = "CarMap"
        private const val FIX_MS = 1000L
        private const val BUTTON_MS = 300
        private const val ZOOM_MS = 1500L
        private const val FLING_MS = 300L
        private const val FLING_S = 0.15f
        private const val MAX_FPS = 30
        private const val HEADING_TILT = 55.0
        /** Heading up, this share of the visible height is padded off the top. */
        private const val HEADING_PUCK_SHIFT = 0.45
        /** Speed zoom is re-applied only past this many levels' difference. */
        private const val ZOOM_SLACK = 0.3
        private const val BEARING_LOOKAHEAD_M = 15.0

        /** A plain ground, for a phone that has never had a style to cache. */
        private const val BLANK_STYLE =
            """{"version":8,"sources":{},"layers":[{"id":"ground","type":"background","paint":{"background-color":"#ece8df"}}]}"""

        /**
         * The following zoom for a speed: 17.5 up to town speeds
         * (30 km/h), 15 from highway speeds (110 km/h), straight between.
         */
        fun zoomForSpeed(mps: Double): Double {
            val slow = 8.3
            val fast = 30.5
            val t = ((mps - slow) / (fast - slow)).coerceIn(0.0, 1.0)
            return 17.5 - t * 2.5
        }
    }
}
