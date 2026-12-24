// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.car

import android.Manifest
import android.annotation.SuppressLint
import android.app.Presentation
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.Point
import android.graphics.Rect
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.os.Looper
import android.os.SystemClock
import android.util.Log
import android.util.TypedValue
import android.view.Gravity
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.TextView
import androidx.car.app.CarContext
import androidx.car.app.SurfaceCallback
import androidx.car.app.SurfaceContainer
import androidx.core.content.ContextCompat
import com.tracks.app.R
import com.tracks.app.nav.Navigator
import com.tracks.app.ui.map.DirectionsViewModel
import com.tracks.app.ui.map.drawDirections
import com.tracks.core.nav.DirectionsDoc
import com.tracks.core.nav.Geo
import com.tracks.core.nav.NavigationSession
import com.tracks.core.nav.NightStyle
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONObject
import org.maplibre.android.MapLibre
import org.maplibre.android.camera.CameraPosition
import org.maplibre.android.camera.CameraUpdateFactory
import org.maplibre.android.geometry.LatLngBounds
import org.maplibre.android.location.LocationComponent
import org.maplibre.android.location.LocationComponentActivationOptions
import org.maplibre.android.location.LocationComponentConstants
import org.maplibre.android.location.LocationComponentOptions
import org.maplibre.android.location.OnLocationCameraTransitionListener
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
 * the same style, the same route layers ([drawDirections]), the same
 * location puck and the same offline packs (they come through MapLibre's
 * shared HTTP client), at the car screen's size and density. The view sees
 * no touches; the host's gestures arrive here and are applied to the camera.
 *
 * **What the host says, and what is done with it:**
 *
 * - *The stable area* is the part of the screen nothing will cover: not the
 *   turn card, not the arrival strip, not a media card beside the map in a
 *   split screen. The puck is kept centred in it, so when the host says
 *   "the left third is now the music player", the map slides right and the
 *   car stays in view. While a trip's turn card is up, the left third is
 *   kept clear as well, unless the host already keeps a card's width clear
 *   ([padding]). On a car, the puck was seen centred under the card.
 * - *The visible area* is larger: it grows when the map buttons fade out
 *   after a few seconds. Centring on it would make the map lurch every time
 *   the buttons came and went, so it places only the map's attribution,
 *   which may sit wherever is uncovered right now.
 * - *A new surface* (the car's layout changed, or the app came back to the
 *   front) moves the same map onto it rather than building a new one: the
 *   style, the tiles and the camera survive, and there is no blank screen
 *   while they reload. Only a change of density, which would size every
 *   line wrongly, starts again. A map left without a surface is parked, and
 *   let go after a while so a car app nobody returns to holds no memory.
 * - *Day or night* ([night]) would swap between the day style and the
 *   night one derived from it ([NightStyle]); the night map is off for now
 *   ([NIGHT_MAP]), so the car shows the day map at every hour.
 * - *Gestures*: drag, fling and pinch, the host's double tap (a pinch by 2)
 *   and the rotary controller's nudges in pan mode, which arrive as drags.
 *
 * The camera keeps to one of three views, taken in turn with one button,
 * as in Google Maps ([cycleView]):
 *
 * - *Heading up*: following the puck, tilted, the map turned to the way of
 *   travel, with the puck low on the screen so the road ahead has the room.
 * - *North up*: following the puck, flat, north at the top.
 * - *Overview*: flat and north up, the route still ahead framed whole, and
 *   framed again as it shrinks. Only while there is a route.
 *
 * The view is kept between drives. Panning lets go until recentred, and
 * choosing a view always returns the camera to it. Following, the zoom
 * closes in at town speeds and opens out on a highway; zooming, with the
 * buttons or a pinch, sets the view's own offset from that (from the
 * route's frame in the overview), which is kept between drives too
 * ([zoomShift]). Google Maps forgets it; a driver who likes the
 * perspective view closer should only have to say so once.
 *
 * Location is the phone's GPS, asked for only while the car screen has a
 * map. While a trip is guided along its line the puck is drawn at the
 * matched point on the line, pointing along it, so the arrow keeps to the
 * road between fixes as drivers expect; off the line it is the raw fix
 * again, since that is where the car is. During the host's test drive
 * ([CarAutoDrive]) the invented fixes stand in for the GPS.
 *
 * The puck is an arrow, drawn above the route line ([activatePuck]): under
 * the line it showed as a white dot crossed by blue.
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

    /** The views, in the order the button takes them ([next]). */
    enum class View { HeadingUp, NorthUp, Overview }

    private val prefs = carContext.getSharedPreferences(PREFS, android.content.Context.MODE_PRIVATE)

    /** The view chosen, kept between drives; what the map shows is [shownView]. */
    var view: View = runCatching { View.valueOf(prefs.getString(KEY_VIEW, null) ?: "") }.getOrDefault(View.HeadingUp)
        private set

    /** The view on screen: [view], but north up when an overview has no route to show. */
    val shownView: View get() = effective(view, route = navigator.state.value != null)

    /** The camera keeps to its view (the puck, or in the overview the route); false once the map is panned. */
    var following: Boolean = true
        private set

    /**
     * Each view's zoom offset, in levels: from the speed's zoom while
     * following, from the route's frame in the overview. Kept between drives.
     */
    private val shifts = java.util.EnumMap<View, Double>(View::class.java).apply {
        for (v in View.entries) put(v, prefs.getFloat(KEY_ZOOM + v.name, 0f).toDouble())
    }

    /** [v]'s zoom offset, as kept. */
    fun zoomShift(v: View): Double = shifts[v] ?: 0.0

    /** The night style is up: the host's dark mode, while the night map is on ([nightMap]). */
    var night: Boolean = nightMap(carContext.isDarkMode)
        private set

    private var display: VirtualDisplay? = null
    private var dpi = 0
    private var surfaceH = 0
    private var presentation: Presentation? = null
    private var root: FrameLayout? = null
    private var attribution: TextView? = null
    private var recentre: TextView? = null
    private var mapView: MapView? = null
    private var map: MapLibreMap? = null
    private var style: Style? = null
    private var visible: Rect? = null
    private var stable: Rect? = null
    private var styleJob: Job? = null
    private var stateJob: Job? = null
    private var parkJob: Job? = null

    /** The day style as loaded, and the night one made from it, made once. */
    private var dayJson: String? = null
    private var nightJson: String? = null
    private var styleNight: Boolean? = null
    /** The style up is the real one, not the plain ground. */
    private var styleIsDay = false
    private var blankNight: Boolean? = null

    private var speedMps = 0.0
    /** When the overview last framed the route, on the elapsed-time clock. */
    private var framedAt = 0L
    private var drawn: Pair<DirectionsDoc?, Any?>? = null
    private var docAlong: Pair<DirectionsDoc, DoubleArray>? = null
    private var listening = false
    /** A trip is up, so its turn card covers the left of the screen ([padding]). */
    private var tripShown = false
    /**
     * Which way the car last pointed. A fix at a standstill carries no
     * bearing, and the arrow, and the heading-up map with it, would
     * otherwise swing to north at every red light.
     */
    private var heading: Float? = null

    private val locationManager get() = carContext.getSystemService(LocationManager::class.java)

    private val listener = LocationListener { fix -> onFix(fix) }

    // ── Surface ──────────────────────────────────────────────────────────────

    override fun onSurfaceAvailable(surfaceContainer: SurfaceContainer) {
        val surface = surfaceContainer.surface ?: return
        parkJob?.cancel()
        val vd = display
        val content = root
        if (vd != null && content != null && surfaceContainer.dpi == dpi) {
            // The same map onto the new surface: see the class notes.
            val moved = runCatching {
                detach()
                vd.resize(surfaceContainer.width, surfaceContainer.height, surfaceContainer.dpi)
                vd.surface = surface
                surfaceH = surfaceContainer.height
                show(vd, content)
            }.onFailure { Log.w(TAG, "could not move the map to the new surface; building it again", it) }.isSuccess
            if (moved) {
                mapView?.onStart()
                mapView?.onResume()
                startListening()
                return
            }
        }
        release()
        build(surfaceContainer, surface)
    }

    private fun build(sc: SurfaceContainer, surface: android.view.Surface) {
        val dm = carContext.getSystemService(DisplayManager::class.java) ?: return
        val vd = dm.createVirtualDisplay(
            "Tracks car map", sc.width, sc.height, sc.dpi,
            surface, DisplayManager.VIRTUAL_DISPLAY_FLAG_OWN_CONTENT_ONLY,
        ) ?: return
        display = vd
        dpi = sc.dpi
        surfaceH = sc.height
        MapLibre.getInstance(carContext.applicationContext)
        // The presentation's context carries the car screen's density, so
        // text and line widths are sized for the car, not the phone. A first
        // presentation only to borrow that context; show() makes the real one.
        val ctx = Presentation(carContext, vd.display).context
        val v = MapView(ctx)
        v.onCreate(null)
        // A car screen is a video stream, at 30 frames a second on most head
        // units: drawing the map faster is heat and battery nobody sees.
        v.setMaximumFps(MAX_FPS)
        val label = TextView(ctx).apply {
            setTextSize(TypedValue.COMPLEX_UNIT_SP, ATTRIBUTION_SP)
            setPadding(dp(ctx, 4), dp(ctx, 1), dp(ctx, 4), dp(ctx, 1))
        }
        val back = if (tapsReachMap) recentreButton(ctx) else null
        val frame = FrameLayout(ctx).apply {
            addView(v, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
            addView(label, FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.BOTTOM or Gravity.START))
            back?.let { addView(it, FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL)) }
        }
        val shown = runCatching { show(vd, frame) }.onFailure { Log.w(TAG, "could not show the map on the car's display", it) }.isSuccess
        if (!shown) {
            v.onDestroy()
            vd.release()
            display = null
            return
        }
        v.onStart()
        v.onResume()
        root = frame
        attribution = label
        recentre = back
        placeRecentre()
        mapView = v
        placeAttribution()
        v.getMapAsync { m ->
            map = m
            m.uiSettings.apply {
                // Nothing on the car's map is touched directly; the host's
                // buttons stand in for MapLibre's own, and the attribution is
                // drawn as plain text, since nothing on a car screen can be
                // tapped to open it.
                isCompassEnabled = false
                isLogoEnabled = false
                isAttributionEnabled = false
                setAllGesturesEnabled(false)
            }
            loadStyle()
        }
        startListening()
        stateJob = scope.launch { navigator.state.collect { onState(it) } }
    }

    private fun show(vd: VirtualDisplay, content: android.view.View) {
        val p = Presentation(carContext, vd.display)
        p.setContentView(content)
        p.show()
        presentation = p
    }

    /** Take the map off its presentation, keeping it whole. */
    private fun detach() {
        root?.let { (it.parent as? ViewGroup)?.removeView(it) }
        runCatching { presentation?.dismiss() }
        presentation = null
    }

    override fun onVisibleAreaChanged(visibleArea: Rect) {
        visible = Rect(visibleArea)
        placeAttribution()
        placeRecentre()
    }

    // ── Re-centre, on the map ────────────────────────────────────────────────

    /**
     * Whether a tap on the map reaches the app (SurfaceCallback.onClick,
     * car API 5). Where it does, re-centring is a button drawn at the foot
     * of the map that is there only while the map has been moved away from
     * the car, as in the phone's own navigation: the driver who never pans
     * never sees it, and the column of buttons stays the three that are
     * always wanted. Where taps do not arrive, it stays in that column.
     * Before the host's handshake has set a level, the library throws
     * rather than answer; that counts as no taps, so the button stays in
     * the column, where it always works.
     */
    val tapsReachMap: Boolean =
        runCatching { carContext.carAppApiLevel >= 5 }.getOrDefault(false)

    private fun recentreButton(ctx: android.content.Context) = TextView(ctx).apply {
        text = "Re-centre"
        setTextSize(TypedValue.COMPLEX_UNIT_SP, RECENTRE_SP)
        setTypeface(typeface, android.graphics.Typeface.BOLD)
        setTextColor(android.graphics.Color.WHITE)
        val target = androidx.core.content.ContextCompat.getDrawable(ctx, com.tracks.app.R.drawable.ic_car_recenter)
        target?.setBounds(0, 0, dp(ctx, 22), dp(ctx, 22))
        setCompoundDrawables(target, null, null, null)
        compoundDrawablePadding = dp(ctx, 8)
        gravity = Gravity.CENTER_VERTICAL
        setPadding(dp(ctx, 18), dp(ctx, 10), dp(ctx, 20), dp(ctx, 10))
        // The route's dark blue, as the arrow: one colour for "this is you".
        background = android.graphics.drawable.GradientDrawable().apply {
            cornerRadius = dp(ctx, 28).toFloat()
            setColor(0xFF1E3A8A.toInt())
        }
        elevation = dp(ctx, 4).toFloat()
        visibility = android.view.View.GONE
    }

    /** Above the bottom of what the host leaves visible, in the middle of it, shown only once panned. */
    private fun placeRecentre() {
        val b = recentre ?: return
        b.visibility = if (following) android.view.View.GONE else android.view.View.VISIBLE
        val area = visible ?: return
        val lp = b.layoutParams as? FrameLayout.LayoutParams ?: return
        val inset = dp(b.context, 16)
        val bottom = (surfaceH - area.bottom).coerceAtLeast(0) + inset
        // Centred in the visible area, which a turn card may push to one side.
        val w = root?.width ?: 0
        val shift = if (w > 0) (area.left + area.right) / 2 - w / 2 else 0
        if (lp.bottomMargin == bottom && lp.leftMargin == maxOf(0, shift * 2) && lp.rightMargin == maxOf(0, -shift * 2)) return
        lp.bottomMargin = bottom
        lp.leftMargin = maxOf(0, shift * 2)
        lp.rightMargin = maxOf(0, -shift * 2)
        b.layoutParams = lp
    }

    /** A tap on the map (car API 5): the re-centre button, if it is up and under the tap. */
    override fun onClick(x: Float, y: Float) {
        val b = recentre ?: return
        if (b.visibility != android.view.View.VISIBLE) return
        // A finger is wider than the button's edge; a little slack round it.
        val slack = dp(b.context, 12)
        if (x >= b.left - slack && x <= b.right + slack && y >= b.top - slack && y <= b.bottom + slack) recenter()
    }

    override fun onStableAreaChanged(stableArea: Rect) {
        if (stable == stableArea) return
        stable = Rect(stableArea)
        // Screen pixels only. Each host lays the screen out its own way, and
        // this line is how to see, on a car, what room it left the map.
        Log.i(TAG, "stable area ${stableArea.toShortString()} of ${root?.width}x${root?.height}, visible ${visible?.toShortString()}")
        applyCamera(animate = true)
    }

    /**
     * The surface is gone: the app left the car's screen, or the screen is
     * being laid out again. Park the map rather than destroy it, in case a
     * surface comes straight back, and let it go if none does.
     */
    override fun onSurfaceDestroyed(surfaceContainer: SurfaceContainer) {
        stopListening()
        mapView?.onPause()
        mapView?.onStop()
        detach()
        runCatching { display?.surface = null }
        parkJob?.cancel()
        parkJob = scope.launch {
            delay(PARK_MS)
            release()
        }
    }

    /** Tear the map down: parked too long, a new density, or the session ended. */
    fun release() {
        parkJob?.cancel()
        parkJob = null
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
        detach()
        display?.release()
        mapView = null
        root = null
        attribution = null
        display = null
        map = null
        style = null
        styleNight = null
        styleIsDay = false
        blankNight = null
        drawn = null
    }

    // ── Style ────────────────────────────────────────────────────────────────

    /** The car switched between day and night. */
    fun setNight(hostDark: Boolean) {
        val on = nightMap(hostDark)
        if (on == night) return
        night = on
        loadStyle()
    }

    private fun loadStyle() {
        val m = map ?: return
        styleJob?.cancel()
        styleJob = scope.launch {
            // A server that does not answer must not hold the car's screen
            // blank: Google's review allows ten seconds to show content.
            val day = dayJson ?: withTimeoutOrNull(STYLE_WAIT_MS) { runCatching { styleJson() }.getOrNull() }?.also { dayJson = it }
            val wantNight = night
            val json = when {
                day == null -> if (wantNight) BLANK_NIGHT else BLANK_DAY
                !wantNight -> day
                else -> nightJson ?: withContext(Dispatchers.Default) { NightStyle.from(day) }.also { nightJson = it }
            }
            // What is up already is what is wanted: nothing to reload.
            val loaded = if (day != null) styleNight == wantNight && styleIsDay else blankNight == wantNight
            if (!(loaded && style != null)) m.setStyle(Style.Builder().fromJson(json)) { s ->
                style = s
                styleIsDay = day != null
                styleNight = wantNight
                blankNight = if (day == null) wantNight else null
                drawn = null
                activatePuck(m, s)
                onState(navigator.state.value)
                applyCamera(animate = false)
            }
            attributionText(day)?.let { attribution?.text = it }
            styleAttribution()
            if (day == null) {
                // No style yet (a phone that never cached one, out of
                // signal): the plain ground stays up, and the server is asked
                // again now and then until it answers.
                delay(STYLE_RETRY_MS)
                loadStyle()
            }
        }
    }

    /**
     * The sources' credits, as plain text: OpenStreetMap's licence asks for
     * its credit wherever its map is shown, a car's screen included.
     */
    private fun attributionText(style: String?): String? {
        style ?: return null
        val sources = runCatching { JSONObject(style).optJSONObject("sources") }.getOrNull() ?: return null
        val credits = LinkedHashSet<String>()
        for (key in sources.keys()) {
            val raw = sources.optJSONObject(key)?.optString("attribution").orEmpty()
            val plain = android.text.Html.fromHtml(raw, android.text.Html.FROM_HTML_MODE_COMPACT).toString().trim()
            if (plain.isNotEmpty()) credits += plain
        }
        return credits.joinToString(" · ").takeIf { it.isNotEmpty() }
    }

    private fun styleAttribution() {
        attribution?.apply {
            setTextColor(if (night) ATTRIBUTION_NIGHT else ATTRIBUTION_DAY)
            setBackgroundColor(if (night) ATTRIBUTION_NIGHT_BG else ATTRIBUTION_DAY_BG)
        }
    }

    /** In the bottom corner of whatever is uncovered right now. */
    private fun placeAttribution() {
        val label = attribution ?: return
        val area = visible ?: return
        val lp = label.layoutParams as? FrameLayout.LayoutParams ?: return
        val inset = dp(label.context, 4)
        val left = area.left + inset
        val bottom = (surfaceH - area.bottom).coerceAtLeast(0) + inset
        if (lp.leftMargin == left && lp.bottomMargin == bottom) return
        lp.leftMargin = left
        lp.bottomMargin = bottom
        label.layoutParams = lp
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
            // A pinch while following zooms the view and keeps following,
            // as on the phone; the zoom it ends at is the view's from now on.
            shiftZoom(delta)
            applyCamera(animate = false)
        } else {
            // The host sends a double tap at (-1, -1): about the centre.
            val about = if (focusX < 0 || focusY < 0) null else Point(focusX.toInt(), focusY.toInt())
            map?.moveCamera(if (about != null) CameraUpdateFactory.zoomBy(delta, about) else CameraUpdateFactory.zoomBy(delta))
        }
    }

    // ── Buttons, from the screen ─────────────────────────────────────────────

    /** The zoom buttons: the view's own zoom while it holds, the map's alone once panned. */
    fun zoomBy(levels: Double) {
        if (following) {
            shiftZoom(levels)
            applyCamera(animate = true)
        } else {
            map?.animateCamera(CameraUpdateFactory.zoomBy(levels), BUTTON_MS)
        }
    }

    /** Move the view on screen's zoom by [levels], and keep it. */
    private fun shiftZoom(levels: Double) {
        val v = shownView
        val s = (zoomShift(v) + levels).coerceIn(ZOOM_SHIFT_MIN, ZOOM_SHIFT_MAX)
        shifts[v] = s
        // A pinch writes many times a second; apply() puts each in memory
        // and writes only the latest to disk.
        prefs.edit().putFloat(KEY_ZOOM + v.name, s.toFloat()).apply()
    }

    /**
     * The view button: heading up, north up, the overview while there is a
     * route, and round again. The camera always goes to the view chosen,
     * panned or not. The two-way switch it replaces only changed its icon on
     * a panned map, and a drag on the map is all it takes to pan one: on a
     * car it seemed not to work at times.
     */
    fun cycleView() {
        view = next(shownView, route = navigator.state.value != null)
        prefs.edit().putString(KEY_VIEW, view.name).apply()
        following = true
        placeRecentre()
        applyCamera(animate = true)
        onCameraChanged()
    }

    /** Back to the view, at the zoom kept for it. */
    fun recenter() {
        following = true
        placeRecentre()
        applyCamera(animate = true)
        onCameraChanged()
    }

    /** The host's pan mode: the driver is about to move the map, so stop following it. */
    fun onPanMode(on: Boolean) {
        if (on) letGo()
    }

    private fun letGo() {
        if (!following) return
        following = false
        map?.locationComponent?.takeIf { it.isLocationComponentActivated }?.cameraMode = CameraMode.NONE
        placeRecentre()
        onCameraChanged()
    }

    // ── Camera ───────────────────────────────────────────────────────────────

    private fun applyCamera(animate: Boolean) {
        val m = map ?: return
        val lc = m.locationComponent.takeIf { it.isLocationComponentActivated }
        val ms = if (animate) BUTTON_MS.toLong() else 0L
        val pad = padding()
        val shown = shownView
        if (following && shown == View.Overview) {
            frameRoute(m, lc, animate)
        } else if (following && lc != null) {
            // Changing the camera mode flies the camera to the puck. During
            // that flight the component turns down padding, tilt and zoom
            // (each *WhileTracking call is dropped with a log line). They
            // used to be set straight after the mode, so they were lost on
            // every recentre and when the map first loaded, and the puck
            // stayed in the middle of the screen. Now they are set when the
            // flight ends. With no flight, the listener is called at once.
            val mode = if (shown == View.HeadingUp) CameraMode.TRACKING_GPS else CameraMode.TRACKING_GPS_NORTH
            lc.setCameraMode(
                mode, if (animate) RECENTRE_MS else 0L, targetZoom(), null, tilt(),
                object : OnLocationCameraTransitionListener {
                    override fun onLocationCameraTransitionFinished(cameraMode: Int) = track(ms)
                    override fun onLocationCameraTransitionCanceled(cameraMode: Int) = track(ms)
                },
            )
        } else {
            // Not following: the same point stays in the middle of what can
            // be seen, so a split screen does not hide what was panned to.
            val at = m.cameraPosition
            val target = CameraPosition.Builder(at).padding(pad).apply {
                if (shown != View.HeadingUp) bearing(0.0).tilt(0.0)
            }.build()
            if (animate) m.animateCamera(CameraUpdateFactory.newCameraPosition(target), BUTTON_MS)
            else m.moveCamera(CameraUpdateFactory.newCameraPosition(target))
        }
    }

    /**
     * Following: the padding, tilt and zoom, each set on the camera directly
     * when the component still refuses it. It does that before its first
     * fix, and a puck that appears later must still land in the right place.
     */
    private fun track(ms: Long) {
        // A flight that ends after the overview was chosen is not to undo it.
        if (!following || shownView == View.Overview) return
        val m = map ?: return
        val lc = m.locationComponent.takeIf { it.isLocationComponentActivated } ?: return
        val pad = padding()
        val tilt = tilt()
        val zoom = targetZoom()
        if (refused { lc.paddingWhileTracking(pad, ms, it) }) m.moveCamera(CameraUpdateFactory.paddingTo(pad))
        if (refused { lc.tiltWhileTracking(tilt, ms, it) }) m.moveCamera(CameraUpdateFactory.tiltTo(tilt))
        if (refused { lc.zoomWhileTracking(zoom, ms, it) }) m.moveCamera(CameraUpdateFactory.zoomTo(zoom))
    }

    private fun tilt(): Double = if (shownView == View.HeadingUp) HEADING_TILT else 0.0

    /**
     * The overview: the route still ahead framed whole in the room the map
     * has, flat and north up, at the zoom kept for it. The camera lets go of
     * the puck, which moves on through the frame.
     */
    private fun frameRoute(m: MapLibreMap, lc: LocationComponent?, animate: Boolean) {
        val st = navigator.state.value ?: return
        lc?.cameraMode = CameraMode.NONE
        val b = aheadBounds(st) ?: return
        val pad = padding()
        val v = root ?: return
        // Room round the route, so its ends are not on the screen's edge.
        val mx = v.width * OVERVIEW_MARGIN
        val my = v.height * OVERVIEW_MARGIN
        val inset = doubleArrayOf(pad[0] + mx, pad[1] + my, pad[2] + mx, pad[3] + my)
        val fit = m.getCameraForLatLngBounds(
            LatLngBounds.from(b[3], b[2], b[1], b[0]),
            IntArray(4) { inset[it].toInt() }, 0.0, 0.0,
        ) ?: return
        val target = CameraPosition.Builder(fit)
            .zoom((fit.zoom + zoomShift(View.Overview)).coerceIn(MIN_ZOOM, OVERVIEW_MAX_ZOOM))
            .bearing(0.0)
            .tilt(0.0)
            .padding(inset)
            .build()
        framedAt = SystemClock.elapsedRealtime()
        if (animate) m.animateCamera(CameraUpdateFactory.newCameraPosition(target), RECENTRE_MS.toInt())
        else m.moveCamera(CameraUpdateFactory.newCameraPosition(target))
    }

    /** What the overview frames: see the companion's [aheadBounds]. */
    private fun aheadBounds(st: Navigator.State): DoubleArray? {
        val coords = st.doc.geometry.coordinates
        val along = docAlong?.takeIf { it.first === st.doc }?.second
            ?: Geo.along(coords).also { docAlong = st.doc to it }
        val here = lastFix?.let { listOf(it.longitude, it.latitude) }
        return aheadBounds(coords, along, st.guidance?.alongM ?: 0.0, here)
    }

    /**
     * Keep the puck inside the area nothing covers. Heading up, the top of
     * that area is padded out too, which puts the puck about three quarters
     * of the way down: the road ahead is what matters.
     */
    private fun padding(): DoubleArray {
        val v = root ?: return DoubleArray(4)
        val w = v.width.takeIf { it > 0 } ?: return DoubleArray(4)
        val h = v.height.takeIf { it > 0 } ?: return DoubleArray(4)
        return padding(stable ?: visible, w, h, shownView, card = tripShown)
    }

    /** Closer at walking and town speeds, wider on a highway, plus the view's own shift. */
    private fun targetZoom(): Double = (zoomForSpeed(speedMps) + zoomShift(shownView)).coerceIn(MIN_ZOOM, 19.5)

    // ── Location ─────────────────────────────────────────────────────────────

    fun permitted(): Boolean =
        ContextCompat.checkSelfPermission(carContext, Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED

    /** Location was just allowed, from the car's prompt. */
    fun onPermissionGranted() {
        val m = map ?: return
        style?.let { activatePuck(m, it) }
        startListening()
        applyCamera(animate = false)
    }

    @SuppressLint("MissingPermission") // checked in permitted()
    private fun startListening() {
        if (listening || !permitted() || mapView == null) return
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
        val lc = m.locationComponent
        // Once activated, the component follows style changes by itself.
        if (lc.isLocationComponentActivated) return
        val ctx = mapView?.context ?: return
        lc.activateLocationComponent(
            LocationComponentActivationOptions.builder(ctx, s)
                // Fixes are pushed in (onFix, onState), so the guided puck
                // can sit on the line; MapLibre's own engine would not know.
                .useDefaultLocationEngine(false)
                .locationComponentOptions(
                    LocationComponentOptions.builder(ctx)
                        .trackingGesturesManagement(false)
                        // No pulsing ring: Google's review allows no animation
                        // on a car screen but the map's own movement (SA-1).
                        .pulseEnabled(false)
                        // An arrow, as in every car's navigation: GPS mode
                        // draws this, turned to the fix's bearing. MapLibre's
                        // own is a small pale arrow in a white disc, which
                        // reads as a dot from the driver's seat. The white
                        // circle GPS mode also draws under the arrow (the
                        // background icons) is blanked, or the arrow would
                        // sit on a dot again.
                        .gpsDrawable(R.drawable.car_puck)
                        .backgroundDrawable(R.drawable.car_puck_blank)
                        .backgroundDrawableStale(R.drawable.car_puck_blank)
                        // One size at every zoom. MapLibre shrinks the puck
                        // as the map zooms out, so it would change size with
                        // speed.
                        .minZoomIconScale(1f)
                        .maxZoomIconScale(1f)
                        .build(),
                )
                .build(),
        )
        lc.isLocationComponentEnabled = true
        lc.renderMode = RenderMode.GPS
        lc.setMaxAnimationFps(MAX_FPS)
    }

    private fun onFix(fix: Location) {
        // The test drive is in charge; the phone on the desk is not moving.
        if (navigator.simulated) return
        take(fix)
    }

    /** A fix from the host's test drive ([CarAutoDrive]). */
    fun onSimulatedFix(fix: Location) = take(fix)

    /** The last fix, real or from the test drive: where a spoken destination is routed from. */
    var lastFix: Location? = null
        private set

    private fun take(fix: Location) {
        lastFix = fix
        if (fix.hasSpeed()) speedMps = fix.speed.toDouble()
        if (!startedOnLine()) push(pointed(fix))
        // The speed's zoom is for following; the overview is framed instead.
        if (following && shownView != View.Overview) {
            val lc = map?.locationComponent?.takeIf { it.isLocationComponentActivated } ?: return
            val want = targetZoom()
            if (kotlin.math.abs((map?.cameraPosition?.zoom ?: want) - want) > ZOOM_SLACK) lc.zoomWhileTracking(want, ZOOM_MS)
        }
    }

    /** [fix], pointing the way the car last moved when it carries no bearing of its own. */
    private fun pointed(fix: Location): Location {
        val h = headingOf(fix, heading) ?: return fix
        heading = h
        return if (fix.hasBearing() && fix.bearing == h) fix else Location(fix).apply { bearing = h }
    }

    /** A guided trip on its line: the puck comes from the guidance, not the raw fix. */
    private fun startedOnLine(): Boolean {
        val g = navigator.state.value?.guidance ?: return false
        return !g.offRoute && !g.arrived
    }

    private fun onState(st: Navigator.State?) {
        // A trip's card came or went: the room kept for it changes.
        if ((st != null) != tripShown) {
            tripShown = st != null
            applyCamera(animate = true)
        }
        val s = style ?: return
        // By identity: a new route is a new document, and comparing two
        // routes' geometry point by point every second is work for nothing.
        val doc = st?.doc
        val key = doc to st?.stops
        val last = drawn
        val newRoute = last == null || last.first !== doc || last.second != key.second
        if (newRoute) {
            drawn = key
            drawDirections(
                s, doc,
                // The first stop is where the route began, under the puck.
                st?.stops?.drop(1)?.let { rest -> listOf(null) + rest.map { DirectionsViewModel.Stop(it.lng, it.lat, it.name.orEmpty()) } }
                    ?: emptyList(),
                null,
                // Under the arrow, whichever was added first: MapLibre puts
                // each new layer on top, and the line hid the puck.
                below = PUCK_LAYERS.firstOrNull { s.getLayer(it) != null },
            )
        }
        // The overview frames a new route (a re-route; the first is framed
        // when the trip comes up) at once, and the shrinking route ahead now
        // and then, not on every fix: a camera that moves each second is one
        // more thing on the screen to look at.
        val rerouted = newRoute && last?.first != null && last.first !== doc
        if (following && shownView == View.Overview && doc != null &&
            (rerouted || SystemClock.elapsedRealtime() - framedAt >= OVERVIEW_REFRAME_MS)
        ) applyCamera(animate = true)
        val g = st?.guidance ?: return
        if (g.offRoute || g.arrived) return
        val onLine = g.onLine
        val along = lineBearing(st.doc, g.alongM).toFloat()
        heading = along
        push(
            Location("tracks-route").apply {
                longitude = onLine[0]
                latitude = onLine[1]
                bearing = along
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
        if (coords.size < 2) return 0.0
        val along = docAlong?.takeIf { it.first === doc }?.second
            ?: Geo.along(coords).also { docAlong = doc to it }
        val (from, to) = bearingSpan(along, alongM, BEARING_LOOKAHEAD_M)
        return NavigationSession.bearing(coords[from][0], coords[from][1], coords[to][0], coords[to][1])
    }

    /**
     * Whether the location component turned [call] down. It refuses by
     * cancelling at once, inside the call. A cancel that comes later is an
     * animation cut short by the next one, which is not a refusal.
     */
    private fun refused(call: (MapLibreMap.CancelableCallback) -> Unit): Boolean {
        var inside = true
        var no = false
        call(
            object : MapLibreMap.CancelableCallback {
                override fun onCancel() {
                    if (inside) no = true
                }

                override fun onFinish() {}
            },
        )
        inside = false
        return no
    }

    companion object {
        /**
         * The night map is off: the car shows the day map at every hour. The
         * maintainer did not like the derived night style ([NightStyle]),
         * and turned it off knowing that Google's quality
         * guidelines ask for a dark map at night (MR-1 in
         * docs/android-auto-plan.md), so Tracks does not qualify for a Play
         * listing on Android Auto while it is off. A night style worth
         * keeping, drawn by hand on the server, is the way back. Until then
         * the code for it stays, and stays tested; this turns it on again.
         */
        const val NIGHT_MAP = false

        /** Whether the night style shows when the host is [hostDark]. */
        fun nightMap(hostDark: Boolean): Boolean = NIGHT_MAP && hostDark

        private const val TAG = "CarMap"
        private const val PREFS = "car_map"
        private const val KEY_VIEW = "view"
        /** Each view's zoom offset, by the view's name. */
        private const val KEY_ZOOM = "zoom_"
        private const val RECENTRE_SP = 16f
        private const val MIN_ZOOM = 3.0
        /** The overview never closes in further than this, however short the route left. */
        private const val OVERVIEW_MAX_ZOOM = 17.0
        /** The overview's room round the route, as a share of the screen's width and height. */
        private const val OVERVIEW_MARGIN = 0.06
        /** How often the overview frames the route ahead again as it shrinks. */
        private const val OVERVIEW_REFRAME_MS = 30_000L
        private const val FIX_MS = 1000L
        private const val BUTTON_MS = 300
        /** The flight back to the puck on recentre, MapLibre's own length. */
        private const val RECENTRE_MS = 750L
        /** Slower than this, a fix's bearing is not trusted to turn the arrow. */
        private const val HEADING_MIN_MPS = 1.0
        private const val ZOOM_MS = 1500L
        private const val FLING_MS = 300L
        private const val FLING_S = 0.15f
        private const val MAX_FPS = 30
        private const val HEADING_TILT = 55.0
        /** Heading up, this share of the stable height is padded off the top. */
        private const val HEADING_PUCK_SHIFT = 0.45
        /** The share of a landscape screen a trip's turn card covers, on the left. */
        const val CARD_SHARE = 0.35
        /** A host that already keeps this much of [CARD_SHARE] clear on a side has made room for the card. */
        private const val HOST_ROOM = 0.8

        /**
         * MapLibre's location layers, lowest first (the order its symbol
         * renderer stacks them in). The route goes under the first present.
         */
        private val PUCK_LAYERS = listOf(
            LocationComponentConstants.PULSING_CIRCLE_LAYER,
            LocationComponentConstants.ACCURACY_LAYER,
            LocationComponentConstants.SHADOW_LAYER,
            LocationComponentConstants.BACKGROUND_LAYER,
            LocationComponentConstants.FOREGROUND_LAYER,
            LocationComponentConstants.BEARING_LAYER,
        )
        /** Speed zoom is re-applied only past this many levels' difference. */
        private const val ZOOM_SLACK = 0.3
        private const val ZOOM_SHIFT_MIN = -6.0
        private const val ZOOM_SHIFT_MAX = 4.0
        private const val BEARING_LOOKAHEAD_M = 15.0
        /** A parked map is let go after this long without a surface. */
        private const val PARK_MS = 120_000L
        private const val STYLE_WAIT_MS = 8_000L
        private const val STYLE_RETRY_MS = 30_000L
        private const val ATTRIBUTION_SP = 9f
        private val ATTRIBUTION_DAY = Color.argb(200, 40, 40, 40)
        private val ATTRIBUTION_DAY_BG = Color.argb(110, 255, 255, 255)
        private val ATTRIBUTION_NIGHT = Color.argb(200, 200, 200, 200)
        private val ATTRIBUTION_NIGHT_BG = Color.argb(110, 0, 0, 0)

        /** A plain ground, for a phone that has never had a style to cache. */
        private const val BLANK_DAY =
            """{"version":8,"sources":{},"layers":[{"id":"ground","type":"background","paint":{"background-color":"#ece8df"}}]}"""
        private const val BLANK_NIGHT =
            """{"version":8,"sources":{},"layers":[{"id":"ground","type":"background","paint":{"background-color":"#15171a"}}]}"""

        private fun dp(ctx: android.content.Context, v: Int) = (v * ctx.resources.displayMetrics.density).toInt()

        /** The view the button turns [view] to: an overview only when there is a [route] for it. */
        fun next(view: View, route: Boolean): View = when (effective(view, route)) {
            View.HeadingUp -> View.NorthUp
            View.NorthUp -> if (route) View.Overview else View.HeadingUp
            View.Overview -> View.HeadingUp
        }

        /**
         * The view shown for [view]: an overview with no [route] shows north
         * up, the overview's own flat, north-up look, and is the overview
         * again when the next trip starts.
         */
        fun effective(view: View, route: Boolean): View = if (view == View.Overview && !route) View.NorthUp else view

        /**
         * `[west, south, east, north]` of the route from [alongM] metres on
         * (from the point at or behind it, so the car's own stretch is in)
         * and of [here], where the car is: what the overview frames. Null for
         * a route with no points.
         */
        fun aheadBounds(coords: List<List<Double>>, along: DoubleArray, alongM: Double, here: List<Double>?): DoubleArray? {
            if (coords.isEmpty()) return null
            var w = Double.MAX_VALUE
            var s = Double.MAX_VALUE
            var e = -Double.MAX_VALUE
            var n = -Double.MAX_VALUE
            fun add(p: List<Double>) {
                w = minOf(w, p[0]); e = maxOf(e, p[0]); s = minOf(s, p[1]); n = maxOf(n, p[1])
            }
            val from = if (along.size == coords.size) bearingSpan(along, alongM, 0.0).first else 0
            for (i in from..coords.lastIndex) add(coords[i])
            here?.let(::add)
            return doubleArrayOf(w, s, e, n)
        }

        /**
         * The following zoom for a speed: 16.5 up to town speeds
         * (30 km/h), 14 from highway speeds (110 km/h), straight between.
         * A level further out than it was (17.5 and 15), which showed too
         * little of the road ahead; the zoom buttons still move it either way.
         */
        fun zoomForSpeed(mps: Double): Double {
            val slow = 8.3
            val fast = 30.5
            val t = ((mps - slow) / (fast - slow)).coerceIn(0.0, 1.0)
            return 16.5 - t * 2.5
        }

        /**
         * Camera padding (left, top, right, bottom) that centres the puck in
         * [area] of a [width] × [height] surface: the stable area, so a media
         * card beside the map moves the car out from under it. Heading up,
         * the puck sits low in that area.
         *
         * With a trip's turn [card] up on a landscape screen, the left
         * [CARD_SHARE] is kept clear too, so the puck sits in the middle of
         * the map beside the card rather than under it. The host is not
         * trusted to have done it: on a car the puck was seen centred under
         * the card. If the host already keeps a card's width clear on either
         * side (the card may stand on the right of a right-hand-drive
         * layout), the card is taken to be there, and nothing is added. On a
         * portrait screen the card is above the map, and heading up already
         * puts the puck low.
         */
        fun padding(area: Rect?, width: Int, height: Int, view: View, card: Boolean = false): DoubleArray {
            val a = area ?: Rect(0, 0, width, height)
            var left = a.left.coerceIn(0, width).toDouble()
            val right = (width - a.right).coerceIn(0, width).toDouble()
            if (card && width > height) {
                val room = width * CARD_SHARE
                if (maxOf(left, right) < room * HOST_ROOM) left = room
            }
            val bottom = (height - a.bottom).coerceIn(0, height).toDouble()
            var top = a.top.coerceIn(0, height).toDouble()
            if (view == View.HeadingUp) top += a.height().coerceAtLeast(0) * HEADING_PUCK_SHIFT
            return doubleArrayOf(left, top, right, bottom)
        }

        /**
         * The way to draw [fix] pointing: its own bearing once the car is
         * moving, otherwise the [last] one kept. At a crawl a GPS bearing is
         * noise, and at a standstill there is none.
         */
        fun headingOf(fix: Location, last: Float?): Float? =
            if (fix.hasBearing() && (!fix.hasSpeed() || fix.speed >= HEADING_MIN_MPS)) fix.bearing else last

        /**
         * The two line vertices to take a bearing between at [alongM]: the
         * last one at or behind it, and the first past [lookahead] metres
         * ahead. By binary search, as this runs on every fix along routes of
         * thousands of points.
         */
        fun bearingSpan(along: DoubleArray, alongM: Double, lookahead: Double): Pair<Int, Int> {
            val last = along.lastIndex
            if (last < 1) return 0 to 0
            fun firstAbove(x: Double): Int {
                var lo = 0
                var hi = along.size
                while (lo < hi) {
                    val mid = (lo + hi) ushr 1
                    if (along[mid] > x) hi = mid else lo = mid + 1
                }
                return lo
            }
            val behind = (firstAbove(alongM) - 1).coerceIn(0, last - 1)
            val ahead = firstAbove(alongM + lookahead).coerceAtMost(last)
            return behind to if (ahead > behind) ahead else behind + 1
        }
    }
}
