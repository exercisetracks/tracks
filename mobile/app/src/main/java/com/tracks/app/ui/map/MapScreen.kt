// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.map

import com.tracks.app.ui.status.StatusSource
import com.tracks.app.ui.components.belowStatusBar
import kotlinx.coroutines.launch
import com.tracks.app.ui.theme.Tokens
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Menu
import androidx.compose.material.icons.filled.Create
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.material.icons.filled.LocationOn
import androidx.compose.material.icons.filled.Search
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilledTonalIconButton
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.IconButton
import androidx.compose.foundation.layout.Row
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.Text
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.ui.graphics.toArgb
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import com.tracks.app.ui.tour.tourAnchor
import androidx.compose.ui.layout.positionInRoot
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.composed
import androidx.compose.runtime.snapshots.SnapshotStateList
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.ui.unit.dp
import androidx.compose.runtime.SideEffect
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.ui.input.pointer.changedToUp
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.foundation.layout.offset
import androidx.compose.ui.layout.onSizeChanged
import com.tracks.core.format.distance
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.tracks.app.ui.MapDrawerButton
import com.tracks.app.ui.components.EmptyState
import com.tracks.core.api.Waypoint
import com.tracks.core.api.heatmapPoints
import org.maplibre.android.camera.CameraUpdateFactory
import org.maplibre.android.geometry.LatLng
import org.maplibre.android.maps.Style
import org.maplibre.android.style.expressions.Expression
import org.maplibre.android.style.layers.CircleLayer
import org.maplibre.android.style.layers.HeatmapLayer
import org.maplibre.android.style.layers.PropertyFactory
import org.maplibre.android.style.layers.LineLayer
import org.maplibre.android.style.layers.SymbolLayer
import org.maplibre.android.style.layers.Property
import org.maplibre.android.style.sources.GeoJsonSource
import org.maplibre.android.maps.MapLibreMap
import org.maplibre.geojson.Feature
import org.maplibre.geojson.FeatureCollection
import org.maplibre.geojson.LineString
import org.maplibre.geojson.Point
import org.maplibre.geojson.Polygon

/**
 * The map, with the user's whole GPS history burned into it.
 *
 * The heatmap is added as a layer here rather than being one of the 124 the
 * server's style already defines, because the data is per-user and encrypted:
 * the style document is public cartography that any client can hold, while
 * this is the one thing on the map that is nobody else's business. Keeping the
 * two apart is also what lets the style be cached on disk in the clear.
 *
 * MapLibre's built-in heatmap layer, not a hand-written GL shader. The web app
 * carries 666 lines of GLSL for this because the browser's MapLibre build
 * predates the native heatmap type being usable there; on Android it is a
 * layer type, and the plan's instruction was explicit — feed it the points and
 * delete the problem.
 */
@Composable
fun MapScreen(
    vm: MapViewModel,
    regionsVm: RegionsViewModel,
    toolsVm: MapToolsViewModel,
    /** The directions card: stops, modes and the route preview. */
    dirVm: DirectionsViewModel,
    /**
     * Opens the navigation sidebar. The map has no app bar to put the button in
     * — it is the one screen whose content is meant to reach every edge — so it
     * carries its own, in the same top-left corner as everywhere else.
     */
    onOpenDrawer: () -> Unit = {},
    /** Open a recorded activity's screen, from its line on the map. */
    onOpenActivity: (Int) -> Unit = {},
    modifier: Modifier = Modifier,
) {
    val state by vm.state.collectAsStateWithLifecycle()
    val regions by regionsVm.state.collectAsStateWithLifecycle()
    val tools by toolsVm.state.collectAsStateWithLifecycle()
    val directions by dirVm.state.collectAsStateWithLifecycle()
    // The route notification's tap: show the sent route, not the offer of it.
    // Keyed on the offer too, which is read from the replica after the screen
    // opens; the request waits for it rather than being lost.
    val showSent by toolsVm.container.showPhoneRoute.collectAsStateWithLifecycle()
    LaunchedEffect(showSent, directions.offer) {
        if (showSent && directions.offer != null && toolsVm.container.navigator.state.value == null) {
            toolsVm.container.showPhoneRoute.value = false
            toolsVm.dismissPoint()
            toolsVm.clearSelection()
            dirVm.takeOffer()
        }
    }
    // Files opened with or shared to Tracks (MainActivity.takeFiles), taken
    // as if picked with Import.
    val incoming by toolsVm.container.incomingFiles.collectAsStateWithLifecycle()
    LaunchedEffect(incoming) {
        if (incoming.isEmpty()) return@LaunchedEffect
        toolsVm.container.incomingFiles.value = emptyList()
        for (file in incoming) toolsVm.importTrack(file.name, file.bytes)
    }
    val navigator = toolsVm.container.navigator
    val nav by navigator.state.collectAsStateWithLifecycle()

    var map by remember { mutableStateOf<org.maplibre.android.maps.MapLibreMap?>(null) }
    var style by remember { mutableStateOf<org.maplibre.android.maps.Style?>(null) }
    var showDownloads by remember { mutableStateOf(false) }
    // The area picked with "show on map" in the downloads sheet: its own
    // outline is drawn inside the combined one until the sheet opens again.
    var highlightedArea by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(showDownloads) { if (showDownloads) highlightedArea = null }
    var showLibrary by remember { mutableStateOf(false) }
    // Where the turn banner ends, in root pixels; 0 with none. The buttons
    // down the right start below it: the banner spans the width and was
    // drawn over them, which hid the search and library buttons for a whole
    // trip.
    var bannerBottomPx by remember { mutableStateOf(0f) }
    var controlsParentTopPx by remember { mutableStateOf(0f) }
    // The map's symbols, for the editor's symbol picker.
    var editorSprite by remember { mutableStateOf<SpriteSheet?>(null) }
    LaunchedEffect(Unit) { editorSprite = SpriteSheet.load(toolsVm.container) }
    // Editing a track's line happens on the map, so the library makes way.
    LaunchedEffect(tools.route.editing, tools.route.editingPlace) {
        if (tools.route.editing != null || tools.route.editingPlace != null) showLibrary = false
    }
    // A track or place tapped on the map while the panel is open: the panel
    // makes way for its details, and comes back when they close.
    var libraryBehindDetails by remember { mutableStateOf(false) }
    LaunchedEffect(tools.selected != null) {
        if (tools.selected != null && showLibrary) {
            showLibrary = false
            libraryBehindDetails = true
        } else if (tools.selected == null && libraryBehindDetails) {
            libraryBehindDetails = false
            if (tools.tool != MapTool.Route) showLibrary = true
        }
    }
    // GPX export, through the system's own save dialog.
    var pendingExport by remember { mutableStateOf<Pair<String, String>?>(null) }
    val exportContext = androidx.compose.ui.platform.LocalContext.current
    val exportScope = rememberCoroutineScope()
    val saveGpx = rememberLauncherForActivityResult(
        androidx.activity.result.contract.ActivityResultContracts.CreateDocument("application/gpx+xml"),
    ) { uri ->
        val (name, text) = pendingExport ?: return@rememberLauncherForActivityResult
        pendingExport = null
        if (uri == null) return@rememberLauncherForActivityResult
        val ok = runCatching {
            exportContext.contentResolver.openOutputStream(uri)?.use { it.write(text.toByteArray()) } != null
        }.getOrDefault(false)
        toolsVm.exported(name, ok)
    }
    // ...and comes back, on the same track, when the edit is saved or abandoned.
    var libraryOpenOn by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(tools.reopenLibraryFor) {
        tools.reopenLibraryFor?.let { key ->
            libraryOpenOn = key
            showLibrary = true
            toolsVm.loadLibrary()
            toolsVm.libraryReopened()
        }
    }
    // The library panel's size, as the person last left it — kept across
    // openings and launches, because a size somebody chose is a preference.
    val appContext = androidx.compose.ui.platform.LocalContext.current
    val uiPrefs = remember { appContext.getSharedPreferences("map_ui", android.content.Context.MODE_PRIVATE) }
    var libraryFraction by remember { mutableStateOf(uiPrefs.getFloat("library_fraction", DEFAULT_SHEET_FRACTION)) }
    // Its share of the screen, for framing what is opened from it above it.
    val libraryInsetPx = with(androidx.compose.ui.platform.LocalDensity.current) {
        (androidx.compose.ui.platform.LocalConfiguration.current.screenHeightDp.dp * libraryFraction).roundToPx()
    }
    var showMenu by remember { mutableStateOf(false) }
    // Selection mode is its own thing rather than part of the sheet: the whole
    // point of a drag box is seeing the map under it, which a modal sheet
    // covering half the screen would defeat.
    var choosingArea by remember { mutableStateOf(false) }
    var showSearch by remember { mutableStateOf(false) }
    // Coming back to the tab mid-trip finds it following, heading up, as it
    // was left: a guided trip is the case following exists for.
    var follow by remember { mutableStateOf(if (navigator.active) FollowMode.FollowWithHeading else FollowMode.Off) }

    val context = androidx.compose.ui.platform.LocalContext.current
    // Start on the directions card: guidance from the route on it. Precise
    // location only, since a coarse fix cannot tell one street from the next;
    // without it, Start asks, and starts once it is given.
    var startWhenAllowed by remember { mutableStateOf(false) }
    val beginNavigation: () -> Unit = begin@{
        val st = dirVm.state.value
        val answer = st.answer ?: return@begin
        val stops = st.stops.filterNotNull().map {
            com.tracks.core.nav.PhoneRouteStop(it.lng, it.lat, it.name.takeIf { _ -> !it.here })
        }
        navigator.start(answer, stops, st.mode, st.allow4x4)
        com.tracks.app.nav.NavigationService.start(context)
        dirVm.close()
        follow = FollowMode.FollowWithHeading
    }
    // OpenDocument rather than GetContent: GPX is not a type Android's picker
    // reliably knows, and a MIME filter that excludes it leaves the file the
    // user is looking at greyed out with no explanation.
    // Several at once: a folder of GPX files is how routes and places arrive
    // from most other apps. Each is filed as what it is — a track, or places.
    val pickTrackFile = rememberLauncherForActivityResult(
        ActivityResultContracts.OpenMultipleDocuments()
    ) { uris ->
        for (uri in uris) {
            val bytes = runCatching {
                context.contentResolver.openInputStream(uri)?.use { it.readBytes() }
            }.getOrNull() ?: continue
            toolsVm.importTrack(uri.fileName(context) ?: "track.gpx", bytes)
        }
    }
    val askLocation = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { granted ->
        // Advance only on success. Cycling the mode anyway would leave the
        // button showing "following" over a map that cannot follow anything.
        if (granted.values.any { it }) follow = FollowMode.Follow
        if (startWhenAllowed && granted[android.Manifest.permission.ACCESS_FINE_LOCATION] == true) beginNavigation()
        startWhenAllowed = false
        // "Your location" on a directions stop, refused: say so on the card.
        if (granted.values.none { it } && dirVm.state.value.locating != null) dirVm.locateFailed()
    }
    var selection by remember { mutableStateOf<org.maplibre.android.geometry.LatLngBounds?>(null) }
    // Where the floating controls are, in screen pixels.
    //
    // The map is an AndroidView under Compose's own overlay, and a tap on a
    // button was reaching both: the sheet opened *and* the map reported a click
    // at the same spot, so pressing "menu" also popped the point inspector, as
    // if it had been double-tapped. Consuming the gesture in Compose does not
    // help — the embedded view gets its own dispatch. Knowing where the chrome
    // is and declining map clicks underneath it does.
    val chrome = remember { mutableStateListOf<android.graphics.RectF>() }

    // Which handle a little menu is open against, and where to draw it.
    var handleMenu by remember { mutableStateOf<Int?>(null) }
    var handleMenuAt by remember { mutableStateOf(IntOffset.Zero) }
    var menuSize by remember { mutableStateOf(androidx.compose.ui.unit.IntSize.Zero) }
    val screenWidthPx = with(androidx.compose.ui.platform.LocalDensity.current) {
        androidx.compose.ui.platform.LocalConfiguration.current.screenWidthDp.dp.toPx()
    }.toInt()
    // Set while a finger is on a handle. The map must not also act on that
    // gesture — dragging a point would otherwise pan the map under it, and
    // lifting would drop a second point on top of the first.
    var grabbedHandle by remember { mutableStateOf(false) }

    // Which groups the user has switched off. Hidden rather than shown, so a
    // style reloading (a region download changes it) leaves everything visible
    // by default and only the explicit refusals survive. Read from what was
    // left last time (LayerChoices), and saved at every switch.
    val layerContext = androidx.compose.ui.platform.LocalContext.current
    var hiddenGroups by rememberSaveable { mutableStateOf(LayerChoices.load(layerContext)) }

    // Tell the downloads poller whether anyone is looking. It runs in a
    // ViewModel, which outlives this screen going away — a download started
    // before the phone went into a pocket would otherwise keep waking the radio
    // every three seconds to move a progress bar nobody can see. It cannot stop
    // outright: finishing the server's half is what starts the phone's.
    val lifecycleOwner = LocalLifecycleOwner.current
    DisposableEffect(lifecycleOwner, regionsVm) {
        val observer = LifecycleEventObserver { _, event ->
            when (event) {
                Lifecycle.Event.ON_START -> regionsVm.setOnScreen(true)
                Lifecycle.Event.ON_STOP -> regionsVm.setOnScreen(false)
                else -> Unit
            }
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose {
            lifecycleOwner.lifecycle.removeObserver(observer)
            // Leaving the tab is the same as leaving the screen, and this
            // composable is destroyed for both.
            regionsVm.setOnScreen(false)
        }
    }

    val haptics = LocalHapticFeedback.current

    // Back, mid-draw, means "not this" rather than "not this screen". Left to
    // the system default it popped the whole tab off the back stack to
    // whatever opened it — usually the dashboard — discarding a half-drawn
    // route along the way with no more warning than leaving any other screen
    // gets. Enabled only while there is a draft to lose; back does its
    // ordinary thing the rest of the time.
    androidx.activity.compose.BackHandler(enabled = tools.tool == MapTool.Route) {
        toolsVm.cancelRoute()
    }

    Box(modifier.fillMaxSize()) {
        when {
            state.loading -> Box(Modifier.fillMaxSize(), Alignment.Center) {
                CircularProgressIndicator()
            }

            state.error != null -> EmptyState(
                title = "No map yet",
                body = state.error ?: "",
                modifier = Modifier.fillMaxSize(),
            )

            state.styleJson != null || state.blankBasemap -> {
                // Just the basemap. The heatmap lives on the dashboard, as it
                // does on the web: this tab is for reading terrain and finding
                // your way, and a year of overlaid GPS obscures exactly the
                // contours and paths someone opens a map to look at.
                val canvas = MaterialTheme.colorScheme.surfaceVariant
                val styleJson = state.styleJson ?: remember(canvas) {
                    blankStyleJson(String.format("#%06X", 0xFFFFFF and canvas.toArgb()))
                }
                MapLibreView(
                    styleJson = styleJson,
                    modifier = Modifier.fillMaxSize(),
                    // Tilt and rotation are first-class gestures on this map, and
                    // each is tuned so it cannot be triggered by accident: see [MapGestures].
                    tunedGestures = true,
                    // And what it tilts into is real ground: see [Terrain3D].
                    terrain = true,
                    onMapReady = { ready, loaded ->
                        map = ready
                        style = loaded
                        // Wherever this phone last left the map, before
                        // anything else — a saved area's outline or a
                        // search result moving the camera afterwards is
                        // expected to win, but the default open should not
                        // be the world view every time the tab is reopened.
                        // No animation: a visible fly-in from the default
                        // position to the real one on every open would be
                        // its own kind of wrong.
                        MapViewport.restore(context)?.let {
                            ready.moveCamera(CameraUpdateFactory.newCameraPosition(it))
                        }
                        // Capped at 60 degrees, matching the browser's MAX_PITCH:
                        // past that the view reaches toward the horizon, where the
                        // terrain tile fan explodes and costs more to draw than
                        // it is worth. The phone has no fog to hide the far
                        // ground, which is one more reason not to show it.
                        ready.setMaxPitchPreference(MAX_PITCH)
                        // The same zoom window the browser uses (useMapInit).
                        // Not cosmetic: past z16 there is no data left to show
                        // — the detail archives stop at 15 and MapLibre would
                        // simply magnify the last tile — and with terrain on,
                        // a DEM stretched that far shatters the line work into
                        // dashes. Below z1 the world repeats.
                        ready.setMinZoomPreference(MIN_ZOOM)
                        ready.setMaxZoomPreference(MAX_ZOOM)
                        // Two fingers dragged up and down tilts into 3D. Set
                        // explicitly rather than left to MapLibre's default,
                        // because the dashboard's map turns this *off* — the
                        // difference between the two is deliberate and should
                        // be readable in both places.
                        ready.uiSettings.isTiltGesturesEnabled = true
                        // Rotation is what makes heading-up worth having, and
                        // the compass is how you get back to north afterwards.
                        // MapLibre only shows it while the map is turned.
                        ready.uiSettings.isRotateGesturesEnabled = true
                        ready.uiSettings.isCompassEnabled = true
                        ready.uiSettings.setCompassMargins(0, COMPASS_TOP_MARGIN, COMPASS_RIGHT_MARGIN, 0)
                    },
                )

                // Straight after the map, so every sheet and panel drawn later
                // covers it rather than the other way round. Bottom centre, as
                // on the web: MapLibre's logo and attribution hold the corner.
                map?.let { ready ->
                    val imperial by toolsVm.container.imperial.collectAsStateWithLifecycle()
                    MapScaleBar(
                        ready,
                        imperial,
                        Modifier
                            .align(Alignment.BottomCenter)
                            .navigationBarsPadding()
                            .padding(bottom = 8.dp),
                    )
                }

                // Re-applied on every style load as well as every mode change:
                // the dot lives in the style's own layers, so a region download
                // — which changes the served style — would otherwise take it
                // away silently.
                LaunchedEffect(map, style, follow) {
                    val ready = map ?: return@LaunchedEffect
                    val loaded = style ?: return@LaunchedEffect
                    MyLocation.apply(context, ready, loaded, follow)
                }

                // While the watch records, the dot is where the watch is, on
                // every report. Re-checked once the reports could have gone
                // stale, since a watch that stops sending sends nothing to
                // recompose on, and the dot has to go back to the phone.
                val watchTrack by com.tracks.device.garmin.live.LiveActivity.track.collectAsStateWithLifecycle()
                LaunchedEffect(map, watchTrack) {
                    val ready = map ?: return@LaunchedEffect
                    val clock = com.tracks.device.garmin.live.LiveActivity.now
                    val fix = watchTrack.fix(clock())
                    MyLocation.showWatch(context, ready, fix)
                    if (fix != null) {
                        val age = clock() - watchTrack.updatedAt
                        kotlinx.coroutines.delay(com.tracks.device.garmin.live.LiveActivity.STALE_MS - age + 500)
                        MyLocation.showWatch(context, ready, watchTrack.fix(clock()))
                    }
                }

                // Taps mean different things per tool, and are ignored entirely
                // while the download box is up — a tap there is aimed at the
                // box, not the map under it.
                //
                // Registered once per map and *only* once. MapLibre accumulates
                // click listeners and has no "replace"; keying this effect on
                // the tool as well would add a second listener on every switch,
                // each holding the tool it was created with. Three switches and
                // one tap inspected a point, dropped a waypoint, and inspected
                // again. `rememberUpdatedState` is what lets the single
                // long-lived listener read today's values instead.
                //
                // (There is a `removeOnMapClickListener`, so add-and-remove would
                // also work. One listener that reads current state is simpler
                // than a pair of effects that have to stay balanced.)
                val currentTool = rememberUpdatedState(tools.tool)
                val boxUp = rememberUpdatedState(choosingArea)
                val directionsOpen = rememberUpdatedState(directions.open)
                val chromeSnapshot = rememberUpdatedState(chrome.toList())
                // The map hears a tap on a handle as well as the overlay does —
                // an embedded view gets its own dispatch — so it has to know
                // which taps are not its business. Without this, adjusting a
                // point also added one.
                val handles = rememberUpdatedState(tools.route.waypoints)
                val dragging = rememberUpdatedState(grabbedHandle)
                // A long press starts drawing, from wherever it landed.
                //
                // Reaching for a tool in the rail first is the step people skip
                // — the intent is "a track starts *here*", and having to arm a
                // mode before expressing it loses the point you were pointing
                // at. Pressing again while already drawing simply adds a
                // waypoint, so the gesture means one thing throughout.
                // Taps in 3D are moved onto the ground under the finger
                // ([TerrainTap]), which may need a terrain tile: hence a
                // coroutine. The checks on the screen point stay synchronous.
                val tapScope = rememberCoroutineScope()
                LaunchedEffect(map) {
                    val ready = map ?: return@LaunchedEffect
                    ready.addOnMapLongClickListener { tapped ->
                        if (!boxUp.value && !dragging.value &&
                            !chromeSnapshot.value.covers(ready, tapped) &&
                            ready.handleNear(tapped, handles.value) == null
                        ) tapScope.launch {
                            val point = ready.groundAt(tapped, toolsVm::groundElevation)
                            if (currentTool.value != MapTool.Route) {
                                // A new drawing gets the screen: whatever sheet
                                // was open (a place's details, the library, a
                                // search) closes, or the editor opens under it.
                                showLibrary = false
                                showSearch = false
                                showDownloads = false
                                showMenu = false
                                toolsVm.clearSelection()
                                toolsVm.selectTool(MapTool.Route)
                            }
                            toolsVm.addWaypoint(point)
                            haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                        }
                        true
                    }
                }

                LaunchedEffect(map) {
                    val ready = map ?: return@LaunchedEffect
                    ready.addOnMapClickListener { tapped ->
                        if (!boxUp.value && !dragging.value &&
                            !chromeSnapshot.value.covers(ready, tapped)
                        ) tapScope.launch {
                            val point = ready.groundAt(tapped, toolsVm::groundElevation)
                            // While the directions card is open a tap fills its
                            // next stop, a searched place's pin by its name,
                            // instead of opening the place card over it.
                            if (directionsOpen.value) {
                                val pin = ready.searchMarkAt(tapped)
                                dirVm.tapped(
                                    if (pin != null) DirectionsViewModel.Stop(pin.lng, pin.lat, pin.name)
                                    else DirectionsViewModel.Stop(
                                        point.longitude, point.latitude, coordinateLabel(point.latitude, point.longitude),
                                    ),
                                )
                                return@launch
                            }
                            when (currentTool.value) {
                                // A saved thing under the finger wins over the
                                // ground under it. Tapping your own track used
                                // to fall through to the point inspector, which
                                // reported the land cover and said nothing at
                                // all about the route being pointed at.
                                MapTool.Inspect -> {
                                    val hit = ready.savedItemAt(point)
                                    // Then a searched place's pin: it is what
                                    // was asked for, and opens as that place.
                                    val pin = if (hit.courseId == null && hit.waypointId == null) ready.searchMarkAt(tapped) else null
                                    if (pin != null) {
                                        val at = LatLng(pin.lat, pin.lng)
                                        toolsVm.inspect(at, ready.surroundingsAt(at), place = pin)
                                    } else if (!toolsVm.selectAt(hit.courseId, hit.waypointId)) {
                                        // A saved track wins over an activity
                                        // under it; an activity over the ground.
                                        val activity = ready.activityAt(point)
                                        if (activity != null) toolsVm.selectActivity(activity)
                                        else toolsVm.inspect(point, ready.surroundingsAt(point))
                                    }
                                }

                                // A tap on a handle is the handle's, and the
                                // overlay has already opened its menu.
                                MapTool.Route ->
                                    if (ready.handleNear(tapped, handles.value) == null) {
                                        toolsVm.addWaypoint(point)
                                    }
                            }
                        }
                        true
                    }
                }

                // Remember where this leaves the map — see [MapViewport] for
                // why idle is the only save point that cannot be missed by a
                // plain close.
                DisposableEffect(map) {
                    val ready = map
                    if (ready == null) {
                        onDispose {}
                    } else {
                        val idle = MapLibreMap.OnCameraIdleListener {
                            MapViewport.save(context, ready.cameraPosition)
                        }
                        ready.addOnCameraIdleListener(idle)
                        onDispose { ready.removeOnCameraIdleListener(idle) }
                    }
                }

                // A searched category's marks: drawn whenever they change, and
                // asked for again when the map settles somewhere new, so they
                // follow the view as a map search's do.
                val pickedMark = tools.point?.nearestPoi?.takeIf { poi ->
                    tools.marked?.hits?.any { it.lat == poi.lat && it.lng == poi.lng } == true
                }
                // The directions card's line and stops, and the step or the
                // height marked on it.
                val dirDoc = directions.answer?.doc?.takeIf { directions.open }
                val dirMark = directions.cursor ?: directions.focus?.let { k ->
                    dirDoc?.let { d -> d.steps.getOrNull(k)?.let { d.geometry.coordinates.getOrNull(it.at) } }
                }
                // While guiding, the trip's route instead: the card is closed.
                val navDoc = nav?.doc
                val navStops = nav?.stops
                LaunchedEffect(style, dirDoc, directions.stops, directions.open, dirMark, navDoc, navStops) {
                    val loaded = style ?: return@LaunchedEffect
                    if (navDoc != null && navStops != null) {
                        drawDirections(
                            loaded, navDoc,
                            // The first stop of a new route is where the user
                            // left the old one: the dot is there already.
                            navStops.drop(1).let { rest ->
                                listOf(null) + rest.map { DirectionsViewModel.Stop(it.lng, it.lat, it.name.orEmpty()) }
                            },
                            null,
                        )
                    } else {
                        drawDirections(loaded, dirDoc, if (directions.open) directions.stops else emptyList(), dirMark)
                    }
                }
                // Framed once per route, above the card, which covers the
                // lower half: a mode switched to shows its whole line.
                LaunchedEffect(dirDoc) {
                    val ready = map ?: return@LaunchedEffect
                    val doc = dirDoc ?: return@LaunchedEffect
                    frameCamera(
                        ready,
                        doc.geometry.coordinates.map { LatLng(it[1], it[0]) },
                        paddingPx = 64,
                        bottomPx = (context.resources.displayMetrics.heightPixels * 0.55).toInt(),
                    )
                }
                LaunchedEffect(style, tools.marked, pickedMark) {
                    val loaded = style ?: return@LaunchedEffect
                    drawSearchMarks(loaded, tools.marked?.hits.orEmpty(), pickedMark?.let { it.lat to it.lng }, context)
                }
                DisposableEffect(map) {
                    val ready = map
                    if (ready == null) {
                        onDispose {}
                    } else {
                        val idle = MapLibreMap.OnCameraIdleListener {
                            toolsVm.refreshMarked(ready.projection.visibleRegion.latLngBounds)
                        }
                        ready.addOnCameraIdleListener(idle)
                        onDispose { ready.removeOnCameraIdleListener(idle) }
                    }
                }

                // Redrawn on every change to the list, so a region appears the
                // moment its download starts and firms up when it finishes.
                LaunchedEffect(style, regions.rows, highlightedArea) {
                    style?.let { drawRegions(it, regions.rows, highlightedArea) }
                    // No basemap trail under the overlay's own, wherever an
                    // area has the overlay (BasemapTrailMask).
                    style?.let { loaded ->
                        BasemapTrailMask.apply(
                            loaded,
                            regions.rows.filter { it.coverage != Coverage.Building && it.bounds != null }
                                .flatMap(::polygonsOf),
                        )
                    }
                }

                // Fetched when the map opens, not when the library sheet does.
                // A saved track exists to be looked at; keeping it invisible
                // until somebody opened a list would mean the map never showed
                // the routes planned on it.
                LaunchedEffect(Unit) { toolsVm.loadLibrary() }

                // Recorded activities, drawn from the phone's own files. The
                // served style has the layer and an empty source; nothing on
                // the phone fed it, so the "Activity Tracks" toggle showed
                // nothing at all.
                LaunchedEffect(Unit) { toolsVm.loadActivityTracks() }
                // Drawn as the dashboard's heatmap draws them — light that adds
                // up where routes overlap — rather than as flat lines, which
                // piled into one colour over anywhere often run. The served
                // style's lines stay for what they are still good at: being
                // tapped (see drawActivityTracks).
                val glowScope = rememberCoroutineScope()
                val glowDensity = androidx.compose.ui.platform.LocalDensity.current.density
                // In the theme's accent, as these lines always were: orange
                // ink is lost among the basemap's orange roads.
                val activityInk = MaterialTheme.colorScheme.primary.toArgb() and 0xFFFFFF
                val activityGlow = remember(activityInk) {
                    com.tracks.app.ui.dashboard.HeatmapGlow(
                        glowScope, glowDensity,
                        maxPixels = com.tracks.app.ui.dashboard.HeatmapGlow.MAP_MAX_PIXELS,
                        frequencyIntensity = com.tracks.app.ui.dashboard.HeatmapGlow.MAP_INTENSITY,
                        widthScale = com.tracks.app.ui.dashboard.HeatmapGlow.MAP_WIDTH,
                        ink = activityInk,
                    )
                }
                DisposableEffect(activityGlow) { onDispose { activityGlow.detach() } }
                LaunchedEffect(map, style, tools.activityGeoJson, hiddenGroups) {
                    val ready = map ?: return@LaunchedEffect
                    val loaded = style ?: return@LaunchedEffect
                    val geo = tools.activityGeoJson ?: return@LaunchedEffect
                    drawActivityTracks(loaded, geo)
                    // Under every label and the selected-activity highlight —
                    // found in the style rather than assumed, because a style
                    // cached from an older server has its activity layers
                    // above the labels.
                    activityGlow.attach(ready, loaded, below = ActivityLines3D.labelAnchor(loaded))
                    ActivityLines3D.install(loaded, activityInk)
                    val shown = "activity_tracks" !in hiddenGroups
                    // The camera listener below may have run before these
                    // layers existed (a map reopened tilted).
                    val camera = ready.cameraPosition
                    ActivityLines3D.apply(
                        loaded, shown, ActivityLines3D.isFlat(camera.tilt, camera.bearing),
                        com.tracks.app.ui.dashboard.HeatmapGlow.LAYER,
                    )
                    activityGlow.setRoutes(if (shown) geo else NO_ROUTES, dark = false, valueColoured = false)
                }
                // Glow when flat and north-up, lines on the ground otherwise:
                // see [ActivityLines3D]. On every camera move, so the swap
                // happens with the tilt rather than after it.
                DisposableEffect(map, style, tools.activityGeoJson, hiddenGroups) {
                    val ready = map
                    val loaded = style
                    if (ready == null || loaded == null) {
                        onDispose {}
                    } else {
                        val shown = "activity_tracks" !in hiddenGroups
                        var flat: Boolean? = null
                        val sync = {
                            val camera = ready.cameraPosition
                            val now = ActivityLines3D.isFlat(camera.tilt, camera.bearing)
                            if (now != flat) {
                                flat = now
                                ActivityLines3D.apply(loaded, shown, now, com.tracks.app.ui.dashboard.HeatmapGlow.LAYER)
                            }
                        }
                        sync()
                        val move = MapLibreMap.OnCameraMoveListener { sync() }
                        ready.addOnCameraMoveListener(move)
                        onDispose { ready.removeOnCameraMoveListener(move) }
                    }
                }

                LaunchedEffect(map, tools.focus) {
                    val ready = map ?: return@LaunchedEffect
                    when (val target = tools.focus) {
                        null -> Unit
                        // With the library open, framed into the strip of map
                        // above it: opening a row there zooms to it, and a
                        // track centred behind the sheet is a track not shown.
                        is Focus.Point -> if (showLibrary) frameCamera(
                            ready,
                            listOf(LatLng(target.lat, target.lng)),
                            paddingPx = FOCUS_PADDING_PX,
                            maxZoom = SEARCH_RESULT_ZOOM,
                            bottomPx = libraryInsetPx,
                        ) else ready.animateCamera(
                            CameraUpdateFactory.newLatLngZoom(
                                LatLng(target.lat, target.lng), SEARCH_RESULT_ZOOM,
                            )
                        )
                        // Padded, because a line drawn hard against the screen
                        // edge is a line you cannot see the end of — and capped,
                        // because a fit is only as sensible as the box it is
                        // given. A hundred-metre track framed exactly would
                        // arrive at maximum zoom showing the track and nothing
                        // whatsoever around it, which answers "what does it look
                        // like" while hiding "where is it".
                        is Focus.Area -> frameCamera(
                            ready,
                            listOf(
                                LatLng(target.bounds[3], target.bounds[2]),
                                LatLng(target.bounds[1], target.bounds[0]),
                            ),
                            paddingPx = FOCUS_PADDING_PX,
                            maxZoom = CONTEXT_ZOOM,
                            bottomPx = if (showLibrary) libraryInsetPx else FOCUS_PADDING_PX,
                        )
                    }
                    if (tools.focus != null) toolsVm.focusHandled()
                }

                // A place being edited is drawn where the editor has it, in the
                // editor's colour and symbol: the place itself moves under the
                // finger rather than a stand-in handle, and it jumping only on
                // Save made the drag feel like it had not taken.
                val editedPlace = tools.route.editingPlace
                val draftAt = tools.route.waypoints.firstOrNull()
                val placesShown = remember(tools.waypoints, editedPlace, draftAt, tools.route.editColor, tools.route.editIcon) {
                    if (editedPlace == null || draftAt == null) tools.waypoints
                    else tools.waypoints.map { w ->
                        if (w.id != editedPlace) w
                        else w.copy(
                            lat = draftAt.latitude, lng = draftAt.longitude,
                            color = tools.route.editColor ?: w.color, icon = tools.route.editIcon ?: w.icon,
                        )
                    }
                }
                // The switches as they are when a layer is created, not when
                // this effect was keyed: the layers can first appear long after
                // the style loaded, past the pass that applied the switches.
                val hiddenNow by rememberUpdatedState(hiddenGroups)
                LaunchedEffect(style, tools.courseGeoJson, placesShown) {
                    val loaded = style ?: return@LaunchedEffect
                    drawLibrary(context, loaded, tools.courseGeoJson, placesShown, hiddenNow)
                }

                LaunchedEffect(style, tools.route.geoJson, tools.route.waypoints) {
                    val loaded = style ?: return@LaunchedEffect
                    drawRoute(loaded, tools.route)
                }

                // What the watch is recording now, drawn as it arrives -- the
                // track so far and where the watch is (phone only; see
                // LiveActivity).
                val live by com.tracks.device.garmin.live.LiveActivity.track.collectAsStateWithLifecycle()
                val liveInk = MaterialTheme.colorScheme.primary.toArgb() and 0xFFFFFF
                LaunchedEffect(style, live, liveInk) {
                    val loaded = style ?: return@LaunchedEffect
                    drawLiveTrack(loaded, live, liveInk)
                }

                // And what the phone is recording itself, redrawn on each fix
                // it keeps (fixCount) -- fixes arrive on the main thread, as
                // this runs, so the list is read whole between two of them.
                val phoneRun by com.tracks.app.run.RunRecorder.state.collectAsStateWithLifecycle()
                LaunchedEffect(style, phoneRun.fixCount, phoneRun.phase, liveInk) {
                    val loaded = style ?: return@LaunchedEffect
                    val points = if (phoneRun.phase == com.tracks.app.run.RunPhase.Idle) {
                        emptyList()
                    } else {
                        com.tracks.app.run.RunRecorder.fixes.map { Point.fromLngLat(it.lng, it.lat) }
                    }
                    drawPhoneTrack(loaded, points, liveInk)
                }

                LaunchedEffect(style, tools.profileCursor) {
                    val loaded = style ?: return@LaunchedEffect
                    drawProfileCursor(loaded, tools.profileCursor)
                }

                LaunchedEffect(style, tools.point) {
                    val loaded = style ?: return@LaunchedEffect
                    drawTappedPoint(
                        loaded,
                        tools.point?.let { LatLng(it.lat, it.lon) },
                    )
                }

                LaunchedEffect(style, tools.route.segments) {
                    val loaded = style ?: return@LaunchedEffect
                    drawSegmentLabels(loaded, tools.route.segments)
                }

                if (tools.tool == MapTool.Route) {
                    // Handles first in the stack so the bar, which is chrome,
                    // draws over them rather than under.
                    RouteHandles(
                        map = map,
                        waypoints = tools.route.waypoints,
                        grabbed = { grabbedHandle = it },
                        onMove = toolsVm::moveWaypoint,
                        onTap = { index, at ->
                            handleMenu = index
                            handleMenuAt = at
                        },
                    )
                    RouteBar(
                        route = tools.route,
                        onSave = { name, color -> toolsVm.saveTrack(name, color) },
                        onSnapToTrails = toolsVm::setSnapToTrails,
                        onCancel = toolsVm::cancelRoute,
                        onEditName = toolsVm::setEditName,
                        onEditColor = toolsVm::setEditColor,
                        onEditIcon = toolsVm::setEditIcon,
                        sprite = editorSprite,
                        onSimplify = toolsVm::setSimplify,
                        collections = tools.collections,
                        onEditCollection = toolsVm::setEditCollection,
                        onNewCollection = toolsVm::newCollectionForDraft,
                        onProfileScrub = { m ->
                            toolsVm.scrubProfile(tools.route.coordinates().map { c -> c.map { it as Double? } }, m)
                        },
                        modifier = Modifier
                            .align(Alignment.BottomCenter)
                            .reportBoundsTo(chrome),
                    )

                    // Anchored to the handle it is about. Dismissed by anything
                    // that could make the index mean a different point.
                    handleMenu?.let { index ->
                        if (index !in tools.route.waypoints.indices) {
                            handleMenu = null
                            return@let
                        }
                        HandleMenu(
                            onDelete = {
                                toolsVm.removeWaypointAt(index)
                                handleMenu = null
                            },
                            onDismiss = { handleMenu = null },
                            modifier = Modifier
                                // Above the handle and centred on it, rather
                                // than under the finger that opened it —
                                // otherwise the one thing it is about is the one
                                // thing it covers. Kept inside the screen, since
                                // a handle near an edge would push it off.
                                .onSizeChanged { menuSize = it }
                                .offset {
                                    IntOffset(
                                        (handleMenuAt.x - menuSize.width / 2).coerceIn(
                                            0,
                                            (screenWidthPx - menuSize.width).coerceAtLeast(0),
                                        ),
                                        (handleMenuAt.y - menuSize.height - HANDLE_MENU_GAP_PX)
                                            .coerceAtLeast(0),
                                    )
                                }
                                .reportBoundsTo(chrome),
                        )
                    }
                } else if (handleMenu != null) {
                    handleMenu = null
                }

                // Re-applied whenever either side changes: switching a group off
                // is remembered across a style reload, which a region download
                // causes. Every layer from every switch, never one group's: a
                // layer in two groups (the public-land names) needs both.
                LaunchedEffect(style, hiddenGroups) {
                    val loaded = style ?: return@LaunchedEffect
                    applyLayerVisibility(loaded, hiddenGroups)
                }

                if (choosingArea) {
                    RegionSelector(
                        map = map,
                        onBoundsChange = { bounds ->
                            selection = bounds
                            bounds?.let(regionsVm::estimate)
                        },
                        modifier = Modifier.fillMaxSize(),
                    )
                    SelectionBar(
                        state = regions,
                        bounds = selection,
                        onSave = regionsVm::download,
                        onServerOnly = regionsVm::downloadServerOnly,
                        onDone = {
                            choosingArea = false
                            selection = null
                            regionsVm.clearEstimate()
                        },
                        modifier = Modifier.align(Alignment.BottomCenter),
                    )
                }

                // Follows the user out of the downloads sheet. An area takes
                // minutes to cut on the server, and the sheet is the first
                // thing anyone dismisses to go and watch the map while they
                // wait — leaving no evidence the work was still running.

                MapControls(
                    onSearch = { showSearch = true },
                    onMenu = { showMenu = true },
                    follow = follow,
                    onToggleFollow = {
                        if (MyLocation.permitted(context)) {
                            follow = follow.next()
                        } else {
                            askLocation.launch(MyLocation.permissions)
                        }
                    },
                    // A second tap puts the panel away.
                    onLibrary = {
                        if (showLibrary) {
                            showLibrary = false
                        } else {
                            showLibrary = true
                            toolsVm.loadLibrary()
                        }
                    },
                    modifier = Modifier
                        .align(Alignment.TopEnd)
                        .padding(top = with(LocalDensity.current) {
                            (bannerBottomPx - controlsParentTopPx).coerceAtLeast(0f).toDp()
                        })
                        .padding(12.dp)
                        .onGloballyPositioned { c ->
                            c.parentLayoutCoordinates?.let { controlsParentTopPx = it.positionInRoot().y }
                        }
                        .reportBoundsTo(chrome),
                )

                // Top-left, where the app bar's button sits on every
                // other screen. Hidden while framing a download, because
                // the selection box reaches into that corner and a
                // button over a draggable handle is a fight.
                if (!choosingArea) {
                    val board = toolsVm.container.status
                    val runningJobs by board.jobs.collectAsStateWithLifecycle()
                    val boardNotes by board.notes.collectAsStateWithLifecycle()
                    val seen by board.seenUpTo.collectAsStateWithLifecycle()
                    MapDrawerButton(
                        onOpen = onOpenDrawer,
                        modifier = Modifier.align(Alignment.TopStart).reportBoundsTo(chrome),
                        running = runningJobs.isNotEmpty(),
                        alert = boardNotes.any { it.failed && it.id > seen },
                    )
                }
            }
        }

        val actions = libraryActions(
            toolsVm,
            collections = tools.collections,
            onOpenActivity = { id -> toolsVm.clearSelection(); onOpenActivity(id) },
            onImport = { pickTrackFile.launch(TRACK_FILE_TYPES) },
            onExport = { name, gpx ->
                exportScope.launch {
                    val text = gpx() ?: return@launch toolsVm.exported(name, ok = false)
                    pendingExport = name to text
                    saveGpx.launch(Gpx.fileName(name))
                }
            },
        )

        TrackLibraryHost(
            toolsVm.container, tools, actions, showLibrary,
            fraction = libraryFraction,
            onFraction = { libraryFraction = it; uiPrefs.edit().putFloat("library_fraction", it).apply() },
            openOn = libraryOpenOn,
        ) { showLibrary = false; libraryOpenOn = null }

        // Watch and library receipts, at the top where neither sheet reaches.
        // An area's download follows the user out of the downloads sheet: it
        // takes minutes to cut on the server, and the sheet is the first thing
        // anyone dismisses to watch the map while they wait.
        // Both go to the app's one status pill rather than drawing their own.
        val status = toolsVm.container.status
        val downloading = downloadJob(regions.rows)
        LaunchedEffect(downloading) { status.setJob(StatusSource.Maps, downloading) }
        // Off the map nothing updates the download's progress, so it leaves
        // with the map rather than freezing at its last percentage.
        DisposableEffect(Unit) { onDispose { status.setJob(StatusSource.Maps, null) } }
        LaunchedEffect(tools.notice) {
            val notice = tools.notice ?: return@LaunchedEffect
            status.post(notice, source = mapNoticeSource(notice))
            toolsVm.dismissNotice()
        }
        // The status bar is hidden here, so the map runs to the top edge; a
        // swipe from the edge brings it back for a moment, and every other
        // page has it as usual.
        val view = androidx.compose.ui.platform.LocalView.current
        DisposableEffect(view) {
            val window = view.context.findActivity()?.window
            val bars = window?.let { androidx.core.view.WindowCompat.getInsetsController(it, view) }
            bars?.systemBarsBehavior =
                androidx.core.view.WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            bars?.hide(androidx.core.view.WindowInsetsCompat.Type.statusBars())
            onDispose { bars?.show(androidx.core.view.WindowInsetsCompat.Type.statusBars()) }
        }
        // What is marked sits under the status pill, never beneath it.
        val pillHeight = with(androidx.compose.ui.platform.LocalDensity.current) { status.hostHeightPx.toDp() }
        Column(
            Modifier.align(Alignment.TopCenter).belowStatusBar().padding(top = pillHeight),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            nav?.let {
                NavigationBanner(
                    it,
                    Modifier
                        .padding(top = 6.dp, start = 12.dp, end = 12.dp)
                        .onGloballyPositioned { c -> bannerBottomPx = c.positionInRoot().y + c.size.height },
                )
            }
            if (nav == null && bannerBottomPx != 0f) SideEffect { bannerBottomPx = 0f }
            // A route sent from the web, offered once.
            directions.offer?.takeIf { !directions.open && nav == null }?.let { offer ->
                PhoneRouteOffer(
                    offer,
                    onShow = {
                        toolsVm.dismissPoint()
                        toolsVm.clearSelection()
                        dirVm.takeOffer()
                    },
                    onDismiss = dirVm::dismissOffer,
                    modifier = Modifier.padding(top = 6.dp, start = 16.dp, end = 16.dp),
                )
            }
            // What is marked, and the way to unmark it.
            tools.marked?.let { marked ->
                Surface(
                    shape = RoundedCornerShape(Tokens.Radius.xl),
                    color = MaterialTheme.colorScheme.surface,
                    tonalElevation = 3.dp,
                    shadowElevation = 2.dp,
                    modifier = Modifier.padding(top = 6.dp),
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(start = 12.dp)) {
                        Text(
                            when {
                                marked.hits.isEmpty() -> "No ${marked.category} in view"
                                marked.capped -> "${marked.hits.size}+ ${marked.category} — zoom in for the rest"
                                else -> "${marked.hits.size} ${marked.category}"
                            },
                            style = MaterialTheme.typography.labelMedium,
                        )
                        IconButton(onClick = toolsVm::clearMarked, modifier = Modifier.size(32.dp)) {
                            Icon(Icons.Filled.Close, contentDescription = "Clear the marked places", modifier = Modifier.size(16.dp))
                        }
                    }
                }
            }
        }

        nav?.let { st ->
            NavigationFooter(
                st,
                onEnd = {
                    navigator.end()
                    follow = FollowMode.Follow
                },
                modifier = Modifier
                    .align(Alignment.BottomCenter)
                    .navigationBarsPadding()
                    .padding(horizontal = 12.dp, vertical = 8.dp),
            )
        }

        tools.selected?.let { selection ->
            SelectionSheet(
                container = toolsVm.container,
                selection = selection,
                notice = tools.notice,
                actions = actions,
                onDismiss = toolsVm::clearSelection,
            )
        }

        tools.point?.let { point ->
            PointSheet(
                container = toolsVm.container,
                point = point,
                surroundings = tools.surroundings,
                weatherLoading = tools.weatherLoading,
                onSaveWaypoint = { spot ->
                    toolsVm.saveWaypoint(spot, point.lat, point.lon, point.elevationMetres)
                },
                onDirections = {
                    val name = point.nearestPoi?.name ?: tools.surroundings.landName
                        ?: coordinateLabel(point.lat, point.lon)
                    toolsVm.dismissPoint()
                    dirVm.open(DirectionsViewModel.Stop(point.lon, point.lat, name), hereOf(map))
                },
                onDismiss = toolsVm::dismissPoint,
            )
        }

        // "Your location" waiting for a fix: the dot's first one fills the
        // stop. A cold GPS can take a while outdoors and never come indoors,
        // so after a time the card says so instead of waiting on.
        LaunchedEffect(directions.locating) {
            val i = directions.locating ?: return@LaunchedEffect
            repeat(LOCATE_TRIES) {
                hereOf(map)?.let { dirVm.pick(i, it); return@LaunchedEffect }
                kotlinx.coroutines.delay(500)
            }
            dirVm.locateFailed()
        }

        if (directions.open) {
            DirectionsSheet(
                state = directions,
                vm = dirVm,
                onStart = {
                    val fine = androidx.core.content.ContextCompat.checkSelfPermission(
                        context, android.Manifest.permission.ACCESS_FINE_LOCATION,
                    ) == android.content.pm.PackageManager.PERMISSION_GRANTED
                    if (fine) {
                        beginNavigation()
                    } else {
                        startWhenAllowed = true
                        askLocation.launch(MyLocation.permissions)
                    }
                },
                near = map?.cameraPosition?.target,
                view = map?.projection?.visibleRegion?.latLngBounds,
                onHere = { i ->
                    // The dot's fix when there is one. Otherwise location is
                    // turned on — asked for, if it never was — and the stop is
                    // filled by the effect below when the first fix comes:
                    // picking "Your location" is asking for it.
                    val here = hereOf(map)
                    if (here != null) {
                        dirVm.pick(i, here)
                    } else {
                        dirVm.locate(i)
                        if (!MyLocation.permitted(context)) askLocation.launch(MyLocation.permissions)
                    }
                },
                onFocusStep = { k ->
                    dirVm.focus(k)
                    val doc = directions.answer?.doc ?: return@DirectionsSheet
                    val at = doc.geometry.coordinates.getOrNull(doc.steps[k].at) ?: return@DirectionsSheet
                    map?.animateCamera(
                        CameraUpdateFactory.newLatLngZoom(LatLng(at[1], at[0]), maxOf(map?.cameraPosition?.zoom ?: 0.0, 15.0)),
                    )
                },
            )
        }

        if (showSearch) {
            SearchSheet(
                vm = toolsVm,
                state = tools,
                near = map?.cameraPosition?.target,
                view = map?.projection?.visibleRegion?.latLngBounds,
                // Picked, as a tap on its pin picks it: flown to and opened.
                // Its sheet reads the ground there from the drawn tiles, so it
                // opens once the camera has arrived. A category's pins stay.
                onPick = { hit ->
                    if (directions.open) {
                        // The card's next stop, as a tap on its pin would be.
                        showSearch = false
                        toolsVm.clearSearch()
                        dirVm.tapped(DirectionsViewModel.Stop(hit.lng, hit.lat, hit.name))
                        map?.animateCamera(CameraUpdateFactory.newLatLng(LatLng(hit.lat, hit.lng)))
                        return@SearchSheet
                    }
                    showSearch = false
                    toolsVm.clearSearch()
                    val ready = map ?: return@SearchSheet
                    val at = LatLng(hit.lat, hit.lng)
                    val zoom = maxOf(ready.cameraPosition.zoom, SEARCH_RESULT_ZOOM)
                    ready.animateCamera(
                        CameraUpdateFactory.newLatLngZoom(at, zoom),
                        object : MapLibreMap.CancelableCallback {
                            override fun onFinish() = toolsVm.inspect(at, ready.surroundingsAt(at), place = hit)
                            override fun onCancel() = Unit
                        },
                    )
                },
                onDismiss = {
                    showSearch = false
                    toolsVm.clearSearch()
                },
            )
        }

        if (showMenu) {
            MapMenuSheet(
                container = toolsVm.container,
                style = style,
                hidden = hiddenGroups,
                onToggleLayer = { group, on ->
                    hiddenGroups = if (on) hiddenGroups - group.id else hiddenGroups + group.id
                    LayerChoices.save(layerContext, group.id, on)
                },
                onOfflineMaps = {
                    showMenu = false
                    showDownloads = true
                },
                onDismiss = { showMenu = false },
            )
        }

        if (showDownloads) {
            RegionsSheet(
                vm = regionsVm,
                state = regions,
                onChooseArea = {
                    showDownloads = false
                    choosingArea = true
                },
                onShowOnMap = { row ->
                    // Its own box, drawn inside the combined outline, until
                    // the downloads sheet is opened again.
                    highlightedArea = rowKey(row)
                    row.bounds?.let { bounds ->
                        // Closes the sheet, because the sheet is what is in the
                        // way of seeing the answer.
                        showDownloads = false
                        map?.let { frameCamera(it, bounds.corners(), paddingPx = 64) }
                    }
                },
                onDismiss = {
                    showDownloads = false
                    regionsVm.clearEstimate()
                },
            )
        }

        // Over the map rather than replacing it: the basemap is genuinely
        // usable without the user's tracks, so losing the overlay should not
        // cost the map.
        (state.overlayNotice ?: NO_SERVER_BASEMAP_NOTICE.takeIf { state.blankBasemap })?.let { notice ->
            Surface(
                modifier = Modifier
                    .align(Alignment.BottomCenter)
                    .padding(16.dp),
                shape = RoundedCornerShape(Tokens.Radius.lg),
                color = MaterialTheme.colorScheme.surfaceVariant,
                tonalElevation = 3.dp,
            ) {
                Text(
                    notice,
                    modifier = Modifier.padding(horizontal = 14.dp, vertical = 10.dp),
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
    }
}

/**
 * Which status source a notice from the map's tools belongs to. What it says
 * about the map's own tracks and places is the map's news, so it is posted as
 * [StatusSource.Maps], the one source whose failures pop up over the map;
 * news about the watch or the server stays theirs, and stays in the drawer
 * there. A "…" goes to the Maps slot too, so the result that follows ends it.
 * That slot is also an area download's running job. A file read during a
 * download takes it for a moment, and the download's next tick puts it back.
 */
internal fun mapNoticeSource(notice: String): StatusSource =
    StatusSource.guess(notice).takeUnless { it == StatusSource.App } ?: StatusSource.Maps

private const val HEATMAP_SOURCE = "tracks_heatmap"
private const val HEATMAP_LAYER = "tracks_heatmap_layer"

/**
 * Frame the camera on every line in a GeoJSON FeatureCollection of LineStrings.
 *
 * Everything, as the web does. It once narrowed to the last 30 days, because
 * lifetime bounds on a phone can span continents; the dashboard's heatmap now
 * follows its period selector, so how much history to frame is the user's
 * choice rather than a guess made here. Does nothing for an empty collection,
 * which leaves the camera where it was.
 */
internal fun frameToGeoJson(map: org.maplibre.android.maps.MapLibreMap, geoJson: String) {
    val collection = runCatching { FeatureCollection.fromJson(geoJson) }.getOrNull() ?: return
    val framed = collection.features().orEmpty()

    val points = framed.mapNotNull { it.geometry() as? LineString }
        .flatMap { it.coordinates() }
    if (points.isEmpty()) return
    // GeoJSON is [lng, lat]; asLatLng expects [lat, lng], so build directly.
    frameTo(map, points.map { listOf(it.latitude(), it.longitude()) })
}

/**
 * The points arrive as **`[lat, lng]`** pairs.
 *
 * This file previously said `[lng, lat]` — GeoJSON's order, and a confident
 * comment asserting the opposite of what `/activities/heatmap` actually sends.
 * The server builds `[round(r.lat, 4), round(r.lng, 4)]`; latitude is first.
 *
 * The consequence was not a subtly shifted map. Every point was plotted with
 * its coordinates transposed, and [frameTo] handed a longitude to `LatLng` as
 * a latitude — which throws for any |longitude| > 90, i.e. most of the Americas
 * and Asia. So the heatmap did not render "wrongly", it took the whole app
 * down, and that is why it appeared never to have been implemented at all.
 *
 * Hence [asLatLng] rather than indexing inline: one place converts, and it is
 * named after what the pair means rather than the order it happens to be in.
 */
internal fun addHeatmap(style: org.maplibre.android.maps.Style, points: List<List<Double>>) {
    if (!style.isFullyLoaded) return

    if (style.getSource(HEATMAP_SOURCE) != null) return

    val features = heatmapPoints(points).map { p ->
        Feature.fromGeometry(Point.fromLngLat(p.lng, p.lat))
    }
    if (features.isEmpty()) return

    style.addSource(GeoJsonSource(HEATMAP_SOURCE, FeatureCollection.fromFeatures(features)))
    style.addLayer(
        HeatmapLayer(HEATMAP_LAYER, HEATMAP_SOURCE).withProperties(
            PropertyFactory.heatmapRadius(6f),
            PropertyFactory.heatmapOpacity(0.7f),
            // Intensity rises with zoom so a dense city does not read as one
            // saturated blob when the user zooms in to find a single street.
            PropertyFactory.heatmapIntensity(1f),
        )
    )
}

/**
 * Point the camera at the data.
 *
 * Bounds rather than a centre point: the user's history might be one town or
 * two continents, and a fixed zoom would be wrong for both. Padded so tracks
 * at the edge are not flush against the screen. [frameCamera] owns the two
 * awkward parts — a history that collapses to a single point, and a fit that
 * would close in past the deepest tile anyone has.
 */
internal fun frameTo(map: org.maplibre.android.maps.MapLibreMap, points: List<List<Double>>) {
    frameCamera(
        map,
        heatmapPoints(points).map { LatLng(it.lat, it.lng) },
        paddingPx = 64,
    )
}

/**
 * The controls that sit over the map.
 *
 * Three actions and a menu, down from six buttons. The map is the content and
 * every pixel of chrome is terrain someone cannot see, so only the things you
 * do *mid-task* — find yourself, find a place, plan a line — keep a permanent
 * button. Layers, the legend and downloads are settings about the map and live
 * together in [MapMenuSheet]; tilting into 3D is a two-finger drag, so it needs
 * no control at all.
 *
 * Icons come from `material-icons-core`, which is what the app already carries;
 * the extended set is a far larger artifact for a handful of glyphs. That
 * constraint is why the route tool is a send arrow rather than a signpost, and
 * it is also how two pins ended up next to each other in the first version.
 */
@Composable
private fun MapControls(
    follow: FollowMode,
    onToggleFollow: () -> Unit,
    onSearch: () -> Unit,
    onLibrary: () -> Unit,
    onMenu: () -> Unit,
    modifier: Modifier = Modifier,
) {
    Column(modifier, verticalArrangement = Arrangement.spacedBy(8.dp)) {
        FilledTonalIconButton(onClick = onToggleFollow, modifier = Modifier.tourAnchor("map-locate")) {
            Icon(
                Icons.Filled.LocationOn,
                contentDescription = when (follow) {
                    FollowMode.Off -> "Show my location"
                    FollowMode.Follow -> "Following you — tap to face your heading"
                    FollowMode.FollowWithHeading -> "Facing your heading — tap to stop following"
                },
                tint = when (follow) {
                    FollowMode.Off -> MaterialTheme.colorScheme.onSurfaceVariant
                    else -> MaterialTheme.colorScheme.primary
                },
            )
        }
        FilledTonalIconButton(onClick = onSearch, modifier = Modifier.tourAnchor("map-search")) {
            Icon(Icons.Filled.Search, contentDescription = "Search places")
        }
        // Its own button rather than a line in the options sheet. What you have
        // saved and what is on your watch is a thing you open *during* a trip —
        // to send tomorrow's route over, to check the water stop is on the
        // wrist — and two taps behind a menu labelled "map options" is where it
        // was, which is to say nowhere anybody looked.
        //
        // There is no longer a button that starts a track, and this one wears
        // the pencil it used to. Drawing begins with a long press on the map,
        // which is the gesture that already worked and carries something the
        // button never could: *where*. Arming a mode first and then aiming is
        // two steps for one intention, and the rail is not the place you were
        // looking when you decided a route starts here.
        FilledTonalIconButton(onClick = onLibrary, modifier = Modifier.tourAnchor("map-library")) {
            Icon(
                Icons.Filled.Create,
                contentDescription = "Tracks and waypoints",
            )
        }
        FilledTonalIconButton(onClick = onMenu, modifier = Modifier.tourAnchor("map-menu")) {
            Icon(Icons.Filled.Menu, contentDescription = "Map options")
        }
    }
}

/**
 * Groups that start switched off.
 *
 * Taken from the browser's own defaults rather than "everything on": Long
 * Trails draws emblem badges across whole states and is opt-in there for the
 * same reason it should be here.
 */
/** Matches the browser's MAX_PITCH (`use3D.js`) — see the note at the call site. */
private const val MAX_PITCH = 60.0

/** The browser's zoom window (`useMapInit.js`), for the same reasons. */
private const val MIN_ZOOM = 1.0
private const val MAX_ZOOM = 17.0

/** Half-second looks for a first fix after "Your location": 20 seconds. */
private const val LOCATE_TRIES = 40

/** Close enough to see the place, far enough to see what is around it. */
private const val SEARCH_RESULT_ZOOM = 13.0

/**
 * The closest a "show me this" ever lands.
 *
 * Framing solves for the shape and stops there, so a small saved thing gets the
 * deepest zoom the tiles allow and no surroundings at all. Somewhere near the
 * search zoom is the answer to the question actually being asked.
 */
private const val CONTEXT_ZOOM = 14.0

/**
 * Clear of the control rail.
 *
 * MapLibre's compass is a plain view positioned in pixels, so it does not know
 * about the buttons Compose draws over the same corner — without a margin it
 * lands underneath them.
 */
private const val COMPASS_TOP_MARGIN = 40
private const val COMPASS_RIGHT_MARGIN = 230

private const val ROUTE_SOURCE = "tracks_route_draft"
private const val ROUTE_LAYER = "tracks_route_draft_line"
private const val ROUTE_POINTS_SOURCE = "tracks_route_points"
private const val ROUTE_POINTS_LAYER = "tracks_route_points_circles"

/**
 * The route being built, drawn over everything else.
 *
 * Two sources: the snapped line from the router, and the taps themselves. Both
 * are needed, and showing only the line would be worse than it sounds — before
 * the second tap there is no line at all, so a lone start point would leave the
 * user unsure whether their tap registered.
 *
 * Sources are re-fed rather than re-added. Adding a layer that already exists
 * throws, and this runs on every waypoint.
 */
internal fun drawRoute(style: Style, route: RouteDraft) {
    // A style object is only valid until a newer one starts loading, and every
    // accessor on it throws afterwards rather than returning null. These are
    // called from effects keyed on data that keeps arriving — a download's
    // progress, a route being drawn — so one landing during a style reload
    // crashed the map outright. The check costs nothing and the state it guards
    // against is normal, not exceptional.
    if (!style.isFullyLoaded) return

    val line = route.geoJson ?: EMPTY_COLLECTION
    (style.getSource(ROUTE_SOURCE) as? GeoJsonSource)?.setGeoJson(line)
        ?: run {
            style.addSource(GeoJsonSource(ROUTE_SOURCE, line))
            style.addLayer(
                LineLayer(ROUTE_LAYER, ROUTE_SOURCE).withProperties(
                    PropertyFactory.lineColor("#2563eb"),
                    PropertyFactory.lineWidth(4.5f),
                    PropertyFactory.lineCap(Property.LINE_CAP_ROUND),
                    PropertyFactory.lineJoin(Property.LINE_JOIN_ROUND),
                ),
            )
        }

    // No handle dot for a place being edited: the place's own symbol is drawn
    // there instead (see the library draw), and moves with the finger.
    val points = FeatureCollection.fromFeatures(
        if (route.editingPlace != null) emptyList()
        else route.waypoints.map { Feature.fromGeometry(Point.fromLngLat(it.longitude, it.latitude)) }
    )
    (style.getSource(ROUTE_POINTS_SOURCE) as? GeoJsonSource)?.setGeoJson(points)
        ?: run {
            style.addSource(GeoJsonSource(ROUTE_POINTS_SOURCE, points))
            style.addLayer(
                CircleLayer(ROUTE_POINTS_LAYER, ROUTE_POINTS_SOURCE).withProperties(
                    PropertyFactory.circleRadius(6f),
                    PropertyFactory.circleColor("#ffffff"),
                    PropertyFactory.circleStrokeWidth(2.5f),
                    PropertyFactory.circleStrokeColor("#2563eb"),
                ),
            )
        }
}

private const val LIVE_TRACK_SOURCE = "tracks_live_track"
private const val LIVE_TRACK_LINE = "tracks_live_track_line"
private const val LIVE_TRACK_CASING = "tracks_live_track_casing"
private const val PHONE_TRACK_SOURCE = "tracks_phone_track"
private const val PHONE_TRACK_LINE = "tracks_phone_track_line"
private const val PHONE_TRACK_CASING = "tracks_phone_track_casing"

/**
 * The watch's activity in progress, as Garmin Explore shows it: the line so
 * far. Empty (not removed) when nothing is recording, so the layers stay in
 * their place in the stack. Where the watch is now is the location dot
 * itself (MyLocation.showWatch), not a second dot here.
 *
 * In the theme's accent ([ink], RGB), like the activity lines: the track is
 * yours, and chrome-coloured. Set on every draw, not only when the layer is
 * made, so changing the accent recolours a track already on the map.
 *
 * Above the saved library and below the route editor's own layers, which are
 * added later: a live position is the most current thing on the map, but a
 * route being drawn still has to be legible over it.
 */
internal fun drawLiveTrack(style: Style, live: com.tracks.device.garmin.live.LiveActivity.Track, ink: Int) {
    val points = if (live.live) live.points.map { Point.fromLngLat(it.lng, it.lat) } else emptyList()
    drawRecordingLine(style, LIVE_TRACK_SOURCE, LIVE_TRACK_CASING, LIVE_TRACK_LINE, points, ink)
}

/**
 * The activity the phone itself is recording (RunRecorder), as the watch's is
 * drawn above: the track so far, in the accent, from the first fix until the
 * finished activity is saved or discarded. Where the phone is now is the
 * location dot, which already is the phone's own fix.
 *
 * A pause leaves no gap: the recorder drops fixes while paused, so the line
 * runs straight from where the pause began to where it ended, as the
 * recorded activity's own track will.
 */
internal fun drawPhoneTrack(style: Style, points: List<Point>, ink: Int) =
    drawRecordingLine(style, PHONE_TRACK_SOURCE, PHONE_TRACK_CASING, PHONE_TRACK_LINE, points, ink)

/** One recording's line: a white casing under the accent, made once and refilled. */
private fun drawRecordingLine(
    style: Style,
    sourceId: String,
    casingId: String,
    lineId: String,
    points: List<Point>,
    ink: Int,
) {
    if (!style.isFullyLoaded) return
    val line = if (points.size >= 2) {
        FeatureCollection.fromFeature(Feature.fromGeometry(LineString.fromLngLats(points)))
    } else {
        FeatureCollection.fromFeatures(emptyList())
    }
    (style.getSource(sourceId) as? GeoJsonSource)?.setGeoJson(line)
        ?: run {
            style.addSource(GeoJsonSource(sourceId, line))
            style.addLayer(
                LineLayer(casingId, sourceId).withProperties(
                    PropertyFactory.lineColor("#ffffff"),
                    PropertyFactory.lineWidth(7f),
                    PropertyFactory.lineCap(Property.LINE_CAP_ROUND),
                    PropertyFactory.lineJoin(Property.LINE_JOIN_ROUND),
                ),
            )
            style.addLayer(
                LineLayer(lineId, sourceId).withProperties(
                    PropertyFactory.lineWidth(4f),
                    PropertyFactory.lineCap(Property.LINE_CAP_ROUND),
                    PropertyFactory.lineJoin(Property.LINE_JOIN_ROUND),
                ),
            )
        }
    style.getLayer(lineId)?.setProperties(PropertyFactory.lineColor(String.format("#%06X", ink)))
}

/** What an empty GeoJSON source is fed, since null is not a document. */
private const val EMPTY_COLLECTION = """{"type":"FeatureCollection","features":[]}"""

private const val LIBRARY_TRACKS_SOURCE = "tracks_saved_tracks"
private const val LIBRARY_PLACES_SOURCE = "tracks_saved_places"

/**
 * The tracks and places you have saved, on the map they are about.
 *
 * They were only ever in a list, which made the library a filing cabinet for
 * things you could not see — you could send a route to a watch without ever
 * looking at where it went. Everything here is drawn beneath the route builder's
 * own layers, because a line being drawn now has to stay legible over the ones
 * already saved.
 *
 * Colours come from the data rather than from here. Each track and place
 * carries the colour somebody chose for it, and `get("color")` is what makes
 * one source able to draw twelve differently — the alternative is a layer per
 * track, which is a layer per track.
 *
 * The casing under each line is not decoration. A saved track is frequently
 * drawn directly over the trail it follows, in a palette picked to stand out
 * from terrain rather than from a red dashed path; without a dark edge the two
 * blend into one ambiguous line at exactly the zoom where you are trying to
 * tell them apart.
 */
internal fun drawLibrary(
    context: android.content.Context,
    style: Style,
    courseGeoJson: String?,
    waypoints: List<Waypoint>,
    hidden: Set<String>,
) {
    // A style object is only valid until a newer one starts loading, and every
    // accessor afterwards throws rather than returning null. This is keyed on
    // data that keeps arriving, so one landing mid-reload would crash the map.
    if (!style.isFullyLoaded) return

    val tracks = courseGeoJson ?: EMPTY_COLLECTION
    (style.getSource(LIBRARY_TRACKS_SOURCE) as? GeoJsonSource)?.setGeoJson(tracks)
        ?: run {
            style.addSource(GeoJsonSource(LIBRARY_TRACKS_SOURCE, tracks))
            style.addLayer(
                LineLayer(LIBRARY_TRACKS_CASING, LIBRARY_TRACKS_SOURCE).withProperties(
                    PropertyFactory.visibility(visibilityOf(LIBRARY_TRACKS_CASING, hidden)),
                    PropertyFactory.lineColor("#1f2937"),
                    PropertyFactory.lineWidth(6.5f),
                    PropertyFactory.lineOpacity(0.55f),
                    PropertyFactory.lineCap(Property.LINE_CAP_ROUND),
                    PropertyFactory.lineJoin(Property.LINE_JOIN_ROUND),
                ),
            )
            style.addLayer(
                LineLayer(LIBRARY_TRACKS_LAYER, LIBRARY_TRACKS_SOURCE).withProperties(
                    PropertyFactory.visibility(visibilityOf(LIBRARY_TRACKS_LAYER, hidden)),
                    PropertyFactory.lineColor(Expression.get("color")),
                    PropertyFactory.lineWidth(3.5f),
                    PropertyFactory.lineCap(Property.LINE_CAP_ROUND),
                    PropertyFactory.lineJoin(Property.LINE_JOIN_ROUND),
                ),
            )
        }

    // Before the features that name them: a symbol layer pointing at an image
    // the style does not hold draws nothing at all, silently.
    WaypointPins.ensure(context, style, waypoints)
    val symbols = WaypointIcons.ensure(context, style, waypoints)

    val places = FeatureCollection.fromFeatures(
        waypoints.map { waypoint ->
            Feature.fromGeometry(Point.fromLngLat(waypoint.lng, waypoint.lat)).apply {
                addNumberProperty("id", waypoint.id)
                addStringProperty("name", waypoint.name)
                // The style's own atlas is already loaded, so naming a sprite
                // is all it takes to draw one — no bundled icon set, and the
                // symbol matches the cartography around it because it IS the
                // cartography's. "marker" resolves to no sprite on purpose:
                // that is the plain dot.
                // The symbol, already tinted to this place's colour and
                // registered under its own name. Empty when the style has no
                // such sprite, which sends the feature to the pin layer rather
                // than drawing an empty square.
                val symbol = spriteFor(waypoint.icon)
                    ?.let { WaypointIcons.idFor(it, waypoint.color) }
                    ?.takeIf { it in symbols }
                addStringProperty("sprite", symbol ?: "")
                // A place with no particular symbol gets the classic pin, in
                // its own colour. Held as a separate property because the two
                // are drawn by different layers, anchored differently: a
                // symbol sits centred on the spot, a pin stands on its point.
                addStringProperty("pin", WaypointPins.idFor(waypoint.color))
            }
        }
    )
    (style.getSource(LIBRARY_PLACES_SOURCE) as? GeoJsonSource)?.setGeoJson(places)
        ?: run {
            style.addSource(GeoJsonSource(LIBRARY_PLACES_SOURCE, places))
            style.addLayer(
                SymbolLayer(LIBRARY_PLACES_LAYER, LIBRARY_PLACES_SOURCE).withProperties(
                    PropertyFactory.visibility(visibilityOf(LIBRARY_PLACES_LAYER, hidden)),
                    // The symbol *is* the mark now, drawn in the colour its
                    // owner chose. It used to be a monochrome sprite sitting on
                    // a coloured disc, because MapLibre cannot tint an ordinary
                    // image — see [WaypointIcons] for how that stopped being a
                    // constraint. A badge behind every place was a lot of ink
                    // spent saying nothing the symbol was not already saying.
                    PropertyFactory.iconImage(Expression.get("sprite")),
                    PropertyFactory.iconSize(1f),
                    // A saved place is never dropped for clutter: it is on the
                    // map because somebody put it there.
                    PropertyFactory.iconAllowOverlap(true),
                    PropertyFactory.iconIgnorePlacement(true),
                ).withFilter(HAS_SYMBOL)
            )
            style.addLayer(
                SymbolLayer(LIBRARY_PLACES_PIN, LIBRARY_PLACES_SOURCE).withProperties(
                    PropertyFactory.visibility(visibilityOf(LIBRARY_PLACES_PIN, hidden)),
                    PropertyFactory.iconImage(Expression.get("pin")),
                    // Standing on its point, which is the position it marks —
                    // a pin centred on its coordinate points at the ground a
                    // pin-height north of the place it means.
                    PropertyFactory.iconAnchor(Property.ICON_ANCHOR_BOTTOM),
                    PropertyFactory.iconAllowOverlap(true),
                    PropertyFactory.iconIgnorePlacement(true),
                ).withFilter(Expression.not(HAS_SYMBOL))
            )
            style.addLayer(
                SymbolLayer(LIBRARY_PLACES_LABEL, LIBRARY_PLACES_SOURCE).withProperties(
                    PropertyFactory.visibility(visibilityOf(LIBRARY_PLACES_LABEL, hidden)),
                    // Text only. The symbol and the pin are drawn by their own
                    // layers, which anchor differently — a name shares neither
                    // anchoring and would drag one of them around.
                    //
                    // The font is named explicitly, and that is not cosmetic.
                    // MapLibre defaults a layer's text-font to "Open Sans
                    // Regular", the glyph endpoint only serves Noto, and a font
                    // stack that 404s renders *no text at all* — silently.
                    // Every label added from code has to say this.
                    PropertyFactory.textFont(LABEL_FONT),
                    PropertyFactory.textField(Expression.get("name")),
                    PropertyFactory.textSize(11f),
                    PropertyFactory.textOffset(arrayOf(0f, 1.1f)),
                    PropertyFactory.textAnchor(Property.TEXT_ANCHOR_TOP),
                    PropertyFactory.textColor("#1f2937"),
                    PropertyFactory.textHaloColor("#ffffff"),
                    PropertyFactory.textHaloWidth(1.4f),
                    // The label may be dropped where the map is busy; the
                    // symbol above never is. Losing a name to clutter is fine,
                    // losing the mark is not.
                    PropertyFactory.textAllowOverlap(false),
                    PropertyFactory.textIgnorePlacement(false),
                    PropertyFactory.textOptional(true),
                ),
            )
        }
}

/**
 * Whether a place carries one of the map's own symbols.
 *
 * The empty string is how "no symbol" travels — a GeoJSON property cannot be
 * absent for some features and present for others without the expression
 * having to handle null, and this reads the same in both layers that ask.
 */
private val HAS_SYMBOL: Expression =
    Expression.neq(Expression.get("sprite"), Expression.literal(""))

/**
 * The font the glyph server actually has.
 *
 * The style ships Noto Sans and nothing else. MapLibre's default for a layer
 * created in code is Open Sans, which the endpoint answers with a 404, and the
 * failure mode is the worst kind: the layer is added, the features are there,
 * the placement runs, and nothing appears. This was why segment distances drew
 * nothing at all — and why saved places have been quietly nameless.
 */
internal val LABEL_FONT = arrayOf("Noto Sans Regular")

private const val TAP_SOURCE = "tracks_tapped_point"
private const val TAP_LAYER = "tracks_tapped_point_ring"
private const val TAP_CENTRE = "tracks_tapped_point_dot"

/**
 * A mark where you just tapped.
 *
 * Without it the sheet describes "this spot" and the map gives no clue which
 * spot that is — and on a phone the sheet covers the bottom half of the screen,
 * so the tap is frequently *behind* the thing describing it. Two rings rather
 * than one symbol: a hollow ring reads as a transient pointer rather than as
 * something saved, which is the distinction that matters next to waypoints
 * drawn as solid dots.
 *
 * Cleared by passing null, which the screen does when the sheet closes. A mark
 * that outlived its sheet would be indistinguishable from a saved place.
 */
internal fun drawTappedPoint(style: Style, point: LatLng?) {
    if (!style.isFullyLoaded) return

    val features = FeatureCollection.fromFeatures(
        point?.let { listOf(Feature.fromGeometry(Point.fromLngLat(it.longitude, it.latitude))) }
            ?: emptyList()
    )

    (style.getSource(TAP_SOURCE) as? GeoJsonSource)?.setGeoJson(features)
        ?: run {
            style.addSource(GeoJsonSource(TAP_SOURCE, features))
            style.addLayer(
                CircleLayer(TAP_LAYER, TAP_SOURCE).withProperties(
                    PropertyFactory.circleRadius(13f),
                    PropertyFactory.circleColor("#2563eb"),
                    PropertyFactory.circleOpacity(0.16f),
                    PropertyFactory.circleStrokeWidth(2f),
                    PropertyFactory.circleStrokeColor("#2563eb"),
                ),
            )
            style.addLayer(
                CircleLayer(TAP_CENTRE, TAP_SOURCE).withProperties(
                    PropertyFactory.circleRadius(3f),
                    PropertyFactory.circleColor("#2563eb"),
                    PropertyFactory.circleStrokeWidth(1.5f),
                    PropertyFactory.circleStrokeColor("#ffffff"),
                ),
            )
        }
}

/** Where on a track a finger on its height profile is. Cleared with null. */
internal fun drawProfileCursor(style: Style, point: LatLng?) {
    if (!style.isFullyLoaded) return
    val features = FeatureCollection.fromFeatures(
        point?.let { listOf(Feature.fromGeometry(Point.fromLngLat(it.longitude, it.latitude))) } ?: emptyList()
    )
    (style.getSource(CURSOR_SOURCE) as? GeoJsonSource)?.setGeoJson(features)
        ?: run {
            style.addSource(GeoJsonSource(CURSOR_SOURCE, features))
            style.addLayer(
                CircleLayer(CURSOR_LAYER, CURSOR_SOURCE).withProperties(
                    PropertyFactory.circleRadius(7f),
                    PropertyFactory.circleColor("#111827"),
                    PropertyFactory.circleStrokeWidth(3f),
                    PropertyFactory.circleStrokeColor("#ffffff"),
                ),
            )
        }
}

private const val CURSOR_SOURCE = "tracks_profile_cursor"
private const val CURSOR_LAYER = "tracks_profile_cursor_dot"

private const val REGIONS_SOURCE = "tracks_offline_regions"
private const val REGIONS_LINE_LAYER = "tracks_offline_regions_outline"

/**
 * Blue: stored on this phone, and good with the radio off.
 *
 * The colour the browser uses for a downloaded area, kept deliberately, because
 * this is the one that means what "downloaded" has always meant here.
 */
private const val PHONE_BORDER = "#2563eb"

/**
 * Orange: the server has this ground at full detail, the phone does not.
 *
 * Worth a colour of its own rather than a shade of the first. Inside an orange
 * box the map is as detailed as inside a blue one — every trail, contour and
 * building — right up until the signal goes, and then it is the coarse
 * overview. That is a genuinely different thing to know before walking into a
 * canyon, and it is not knowable from a list of names.
 */
private const val SERVER_BORDER = "#f97316"

/** Neither yet: still being cut on the server, or still being fetched here. */
private const val BUILDING_BORDER = "#94a3b8"

/**
 * The areas you can rely on, outlined on the map.
 *
 * Without this the download list is the only place a saved area exists, so the
 * question the map is actually asked — *am I covered where I am going* — has to
 * be answered by reading names in a sheet and imagining where they are. A
 * boundary you can see answers it at a glance, and shows the gaps between
 * regions that a list cannot.
 *
 * The border only, with no fill. The browser tints the interior as well, which
 * works on a large screen showing one or two regions and does not here: a wash
 * over the whole area competes with the terrain underneath, which is the thing
 * the map is for. The edge is the only part that carries information — inside it
 * you have the map, outside you do not.
 *
 * Dashed, because these are not features of the world. Nothing is there on the
 * ground, and a solid line at this weight reads like a boundary that is.
 */
internal fun drawRegions(style: Style, rows: List<RegionRow>, highlighted: String? = null) {
    // A style object is only valid until a newer one starts loading, and every
    // accessor on it throws afterwards rather than returning null. These are
    // called from effects keyed on data that keeps arriving — a download's
    // progress, a route being drawn — so one landing during a style reload
    // crashed the map outright. The check costs nothing and the state it guards
    // against is normal, not exceptional.
    if (!style.isFullyLoaded) return

    // One combined outline per kind of coverage (AreaOutline): where areas of
    // the same kind overlap, the lines inside the overlap are gone. The web
    // draws the same. An area's own box is drawn only while it is the one
    // picked in the downloads sheet.
    val features = rows.filter { it.bounds != null }.groupBy { it.coverage }.mapNotNull { (coverage, group) ->
        val segments = AreaOutline.union(group.flatMap(::polygonsOf))
        if (segments.isEmpty()) return@mapNotNull null
        Feature.fromGeometry(org.maplibre.geojson.MultiLineString.fromLngLats(segments.map { (a, b) ->
            listOf(Point.fromLngLat(a.first, a.second), Point.fromLngLat(b.first, b.second))
        })).apply { addStringProperty("coverage", coverage.name.lowercase()) }
    } + rows.filter { highlighted != null && rowKey(it) == highlighted && it.bounds != null }.mapNotNull { row ->
        (row.shape?.let(::outlineOf) ?: rectangle(row.bounds!!)).apply {
            addStringProperty("coverage", row.coverage.name.lowercase())
            addBooleanProperty("own", true)
        }
    }
    val collection = FeatureCollection.fromFeatures(features)

    (style.getSource(REGIONS_SOURCE) as? GeoJsonSource)?.setGeoJson(collection)
        ?: run {
            style.addSource(GeoJsonSource(REGIONS_SOURCE, collection))
            style.addLayer(
                LineLayer(REGIONS_LINE_LAYER, REGIONS_SOURCE).withProperties(
                    PropertyFactory.lineColor(
                        Expression.match(
                            Expression.get("coverage"),
                            Expression.literal(BUILDING_BORDER),
                            Expression.stop("phone", Expression.literal(PHONE_BORDER)),
                            Expression.stop("server", Expression.literal(SERVER_BORDER)),
                        )
                    ),
                    PropertyFactory.lineWidth(
                        Expression.switchCase(Expression.has("own"), Expression.literal(3.5f), Expression.literal(2f))
                    ),
                    PropertyFactory.lineDasharray(arrayOf(4f, 4f)),
                    PropertyFactory.lineOpacity(
                        Expression.match(
                            Expression.get("coverage"),
                            Expression.literal(0.45f),
                            Expression.stop("phone", Expression.literal(1f)),
                            Expression.stop("server", Expression.literal(0.9f)),
                        )
                    ),
                ),
            )
        }
}

/** An area as polygons for [AreaOutline]: its shape where it has one, else its box. */
private fun polygonsOf(row: RegionRow): List<AreaPolygon> {
    val shape = row.shape?.let(::outlineOf)?.geometry()
    fun ring(points: List<Point>): AreaRing = points.map { it.longitude() to it.latitude() }
    return when (shape) {
        is Polygon -> listOf(shape.coordinates().map(::ring))
        is org.maplibre.geojson.MultiPolygon -> shape.coordinates().map { poly -> poly.map(::ring) }
        else -> row.bounds?.let { b ->
            listOf(AreaOutline.box(b.longitudeWest, b.latitudeSouth, b.longitudeEast, b.latitudeNorth))
        }.orEmpty()
    }
}

/** The plain box, as a feature. */
private fun rectangle(bounds: org.maplibre.android.geometry.LatLngBounds): Feature = Feature.fromGeometry(
    Polygon.fromLngLats(
        listOf(
            listOf(
                Point.fromLngLat(bounds.longitudeWest, bounds.latitudeSouth),
                Point.fromLngLat(bounds.longitudeEast, bounds.latitudeSouth),
                Point.fromLngLat(bounds.longitudeEast, bounds.latitudeNorth),
                Point.fromLngLat(bounds.longitudeWest, bounds.latitudeNorth),
                Point.fromLngLat(bounds.longitudeWest, bounds.latitudeSouth),
            )
        )
    )
)

/**
 * A server-sent geometry as a feature, or null if it cannot be read.
 *
 * Wrapped into a Feature document rather than dispatched on its `type`, because
 * the server sends a Polygon or a MultiPolygon depending on how a merge went
 * and the parser already knows how to tell them apart. Null on anything
 * malformed, so the caller falls back to the box: an area drawn as a rectangle
 * is a small overstatement, and an area not drawn at all is invisible coverage.
 */
private fun outlineOf(geometry: String): Feature? = runCatching {
    Feature.fromJson("""{"type":"Feature","properties":{},"geometry":$geometry}""")
}.getOrNull()

/**
 * The actions both sheets offer.
 *
 * Built once and handed to each, so the list and the tapped-item sheet cannot
 * drift into offering different things for the same track.
 */
@Composable
private fun libraryActions(
    toolsVm: MapToolsViewModel,
    collections: List<com.tracks.core.api.TrackCollection> = emptyList(),
    onOpenActivity: (Int) -> Unit = {},
    onImport: () -> Unit = {},
    /** Save GPX text under a name, through the system's save dialog. */
    onExport: (name: String, gpx: suspend () -> String?) -> Unit = { _, _ -> },
) = LibraryActions(
    onCourseSendNow = toolsVm::sendCourseToWatch,
    onCourseRemove = toolsVm::removeCourseFromWatch,
    onCourseColor = toolsVm::setCourseColor,
    onCourseShow = toolsVm::showOnMap,
    onCourseRename = toolsVm::renameCourse,
    onCourseDelete = toolsVm::deleteCourse,
    onCourseEditLine = toolsVm::editCourseLine,
    onCourseExport = { c -> onExport(c.name) { toolsVm.gpx(c) } },
    onCourseHidden = toolsVm::setCourseHidden,
    onWaypointEdit = toolsVm::editWaypoint,
    onWaypointExport = { w -> onExport(w.name) { toolsVm.gpx(w) } },
    onProfileScrub = { m -> toolsVm.scrubProfile(toolsVm.selectedLine, m) },
    onCombine = toolsVm::combineTracks,
    onWaypointSendNow = toolsVm::sendWaypointToWatch,
    onWaypointRemove = toolsVm::removeWaypointFromWatch,
    onWaypointStyle = toolsVm::setWaypointStyle,
    onWaypointShow = toolsVm::showOnMap,
    onWaypointRename = toolsVm::renameWaypoint,
    onCourseNotes = toolsVm::setCourseNotes,
    onWaypointNotes = toolsVm::setWaypointNotes,
    onWaypointDelete = toolsVm::deleteWaypoint,
    onImport = onImport,
    onReadWatch = toolsVm::readFromWatch,
    onDismissNotice = toolsVm::dismissNotice,
    onOpenActivity = onOpenActivity,
    onMakeTrack = toolsVm::makeTrackFromActivity,
    onCollectionCreate = toolsVm::createCollection,
    onCollectionRename = toolsVm::renameCollection,
    onCollectionDelete = toolsVm::deleteCollection,
    onCollectionOnWatch = toolsVm::setCollectionOnWatch,
    onMove = toolsVm::moveToCollection,
    onNewCollectionFor = toolsVm::newCollectionFor,
    collections = collections,
)

/** Keeps the library sheet's wiring out of the screen's own body. */
@Composable
private fun TrackLibraryHost(
    container: com.tracks.app.AppContainer,
    tools: MapToolsUiState,
    actions: LibraryActions,
    visible: Boolean,
    fraction: Float,
    onFraction: (Float) -> Unit,
    openOn: String?,
    onDismiss: () -> Unit,
) {
    // Slides like the app's other sheets rather than appearing at once; it
    // keeps whatever size it was left at, since that lives outside.
    androidx.compose.animation.AnimatedVisibility(
        visible = visible,
        enter = androidx.compose.animation.slideInVertically { it } + androidx.compose.animation.fadeIn(),
        exit = androidx.compose.animation.slideOutVertically { it } + androidx.compose.animation.fadeOut(),
    ) {
    TrackLibrarySheet(
        container = container,
        courses = tools.courses,
        waypoints = tools.waypoints,
        collections = tools.collections,
        leaving = tools.leavingWatch,
        loading = tools.libraryLoading,
        notice = tools.notice,
        actions = actions,
        onDismiss = onDismiss,
        fraction = fraction,
        onFraction = onFraction,
        initiallyOpen = openOn,
    )
    }
}

/**
 * Which saved thing, if any, is under a tap.
 *
 * Places beat tracks when both are hit: a waypoint is a point somebody put
 * there deliberately and is the smaller target of the two, so a tap that
 * catches both almost always meant the dot.
 */
private fun MapLibreMap.savedItemAt(point: LatLng): SavedHit {
    val screen = projection.toScreenLocation(point)
    val slop = TAP_SLOP_PX
    val box = android.graphics.RectF(
        screen.x - slop, screen.y - slop, screen.x + slop, screen.y + slop,
    )

    fun query(vararg ids: String): List<Feature> = runCatching {
        queryRenderedFeatures(box, *ids)
    }.getOrDefault(emptyList())

    val place = query(LIBRARY_PLACES_LAYER, LIBRARY_PLACES_LABEL, LIBRARY_PLACES_PIN)
        .firstNotNullOfOrNull { it.getNumberProperty("id")?.toInt() }
    val track = query(LIBRARY_TRACKS_LAYER, LIBRARY_TRACKS_CASING)
        .firstNotNullOfOrNull { it.getNumberProperty("id")?.toInt() }

    return SavedHit(courseId = track, waypointId = place)
}

private data class SavedHit(val courseId: Int?, val waypointId: Int?)

/** The recorded activity whose line is under a tap, if the layer is showing. */
private fun MapLibreMap.activityAt(point: LatLng): Selection.Activity? {
    val screen = projection.toScreenLocation(point)
    val slop = TAP_SLOP_PX
    val box = android.graphics.RectF(screen.x - slop, screen.y - slop, screen.x + slop, screen.y + slop)
    val f = runCatching { queryRenderedFeatures(box, "activity_tracks_hit") }
        .getOrDefault(emptyList()).firstOrNull() ?: return null
    val uid = f.getStringProperty("uid") ?: return null
    fun str(key: String) = runCatching { f.getStringProperty(key) }.getOrNull()
    return Selection.Activity(
        id = f.getNumberProperty("id")?.toInt() ?: return null,
        uid = uid,
        name = str("name"),
        sport = str("sport"),
        date = str("date"),
        distanceMetres = runCatching { f.getNumberProperty("distance_m")?.toDouble() }.getOrNull(),
    )
}

/**
 * Feed the served style's `activity_tracks` source, which the glow does not
 * need but a tap does: [activityAt] finds the activity under a finger in its
 * wide hit line.
 *
 * That line is drawn at 1 % rather than the style's 0 because MapLibre Native,
 * unlike the web's MapLibre, leaves a layer it does not draw out of
 * `queryRenderedFeatures` — at 0 a tap only ever found the thin visible line,
 * which is how tapping an activity came to seem not to work. 1 % of black
 * over a line's width is not something an eye can see.
 */
private fun drawActivityTracks(style: org.maplibre.android.maps.Style, geoJson: String) {
    if (!style.isFullyLoaded) return
    (style.getSource("activity_tracks") as? GeoJsonSource)?.setGeoJson(geoJson) ?: return
    style.getLayer("activity_tracks_hit")?.setProperties(PropertyFactory.lineOpacity(0.01f))
}

private const val SEARCH_MARKS_SOURCE = "tracks_search_marks"
private const val SEARCH_MARKS_PIN = "tracks_search_marks_pin"
private const val SEARCH_PIN_IMAGE = "tracks_search_pin"

/**
 * A searched category's matches as small red pins with their names, over
 * everything but the saved places; the one picked stands larger and on top.
 * Names may drop where crowded; the pins never do, they are what was asked
 * for. Pins rather than the dots these were: a pin's point is the place, and
 * it reads as "a result" where a red dot read as one more map symbol.
 */
private fun drawSearchMarks(
    style: org.maplibre.android.maps.Style,
    hits: List<com.tracks.core.api.PoiHit>,
    picked: Pair<Double, Double>?,
    context: android.content.Context,
) {
    if (!style.isFullyLoaded) return
    val fc = FeatureCollection.fromFeatures(hits.map { h ->
        Feature.fromGeometry(Point.fromLngLat(h.lng, h.lat)).apply {
            addStringProperty("name", h.name)
            addStringProperty("description", h.description)
            addBooleanProperty("picked", picked == h.lat to h.lng)
        }
    })
    (style.getSource(SEARCH_MARKS_SOURCE) as? GeoJsonSource)?.setGeoJson(fc) ?: run {
        if (style.getImage(SEARCH_PIN_IMAGE) == null) {
            style.addImage(SEARCH_PIN_IMAGE, searchPin(context.resources.displayMetrics.density))
        }
        style.addSource(GeoJsonSource(SEARCH_MARKS_SOURCE, fc))
        val picking = Expression.get("picked")
        style.addLayer(
            SymbolLayer(SEARCH_MARKS_PIN, SEARCH_MARKS_SOURCE).withProperties(
                PropertyFactory.iconImage(SEARCH_PIN_IMAGE),
                PropertyFactory.iconAnchor(Property.ICON_ANCHOR_BOTTOM),
                PropertyFactory.iconSize(Expression.switchCase(picking, Expression.literal(1.35f), Expression.literal(1f))),
                PropertyFactory.iconAllowOverlap(true),
                PropertyFactory.iconIgnorePlacement(true),
                PropertyFactory.symbolSortKey(Expression.switchCase(picking, Expression.literal(1f), Expression.literal(0f))),
                // Named explicitly: see LABEL_FONT.
                PropertyFactory.textFont(LABEL_FONT),
                PropertyFactory.textField(Expression.get("name")),
                PropertyFactory.textSize(11f),
                PropertyFactory.textAnchor(Property.TEXT_ANCHOR_TOP),
                PropertyFactory.textOffset(arrayOf(0f, 0.3f)),
                PropertyFactory.textColor("#991b1b"),
                PropertyFactory.textHaloColor("#ffffff"),
                PropertyFactory.textHaloWidth(1.4f),
                PropertyFactory.textOptional(true),
            ),
        )
    }
}

/** A map pin, its point at the bottom centre: red, white-edged, a white eye. */
private fun searchPin(density: Float): android.graphics.Bitmap {
    val w = 22 * density
    val h = 30 * density
    val bitmap = android.graphics.Bitmap.createBitmap(w.toInt(), h.toInt(), android.graphics.Bitmap.Config.ARGB_8888)
    val canvas = android.graphics.Canvas(bitmap)
    val edge = 1.5f * density
    val r = w / 2 - edge
    val cx = w / 2
    val cy = r + edge
    val path = android.graphics.Path().apply {
        // Round head, then two straight sides meeting at the point.
        addCircle(cx, cy, r, android.graphics.Path.Direction.CW)
        moveTo(cx - r * 0.62f, cy + r * 0.78f)
        lineTo(cx, h - edge)
        lineTo(cx + r * 0.62f, cy + r * 0.78f)
        close()
    }
    val paint = android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG)
    paint.style = android.graphics.Paint.Style.STROKE
    paint.strokeWidth = edge * 2
    paint.strokeJoin = android.graphics.Paint.Join.ROUND
    paint.color = android.graphics.Color.WHITE
    canvas.drawPath(path, paint)
    paint.style = android.graphics.Paint.Style.FILL
    paint.color = android.graphics.Color.parseColor("#dc2626")
    canvas.drawPath(path, paint)
    paint.color = android.graphics.Color.WHITE
    canvas.drawCircle(cx, cy, r * 0.38f, paint)
    return bitmap
}

/** The searched place whose pin is under a tap, if one is. */
private fun MapLibreMap.searchMarkAt(tapped: LatLng): com.tracks.core.api.PoiHit? {
    val screen = projection.toScreenLocation(tapped)
    val slop = TAP_SLOP_PX
    // Symbols are hit by the icon as drawn, so a tap on the pin's head finds
    // it although its point is below the finger.
    val box = android.graphics.RectF(screen.x - slop, screen.y - slop, screen.x + slop, screen.y + slop)
    val f = runCatching { queryRenderedFeatures(box, SEARCH_MARKS_PIN) }.getOrDefault(emptyList())
        .firstOrNull() ?: return null
    val p = f.geometry() as? Point ?: return null
    return com.tracks.core.api.PoiHit(
        name = f.getStringProperty("name") ?: "",
        description = f.getStringProperty("description") ?: "",
        lat = p.latitude(),
        lng = p.longitude(),
    )
}

/** An empty collection: the glow with the Activity Tracks layer switched off. */
private const val NO_ROUTES = """{"type":"FeatureCollection","features":[]}"""

/**
 * Keep [into] holding this composable's position on screen.
 *
 * A list rather than one rectangle because the chrome is in pieces — a rail on
 * the right, a drawer button on the left — and each moves independently.
 * Registered on every layout pass and de-registered on disposal, so a control
 * that goes away (the drawer button hides while framing a download) stops
 * blocking taps where it used to be.
 */
private fun Modifier.reportBoundsTo(into: SnapshotStateList<android.graphics.RectF>): Modifier =
    composed {
        var mine by remember { mutableStateOf<android.graphics.RectF?>(null) }
        DisposableEffect(Unit) {
            onDispose { mine?.let(into::remove) }
        }
        onGloballyPositioned { coordinates ->
            val origin = coordinates.positionInRoot()
            val bounds = android.graphics.RectF(
                origin.x, origin.y,
                origin.x + coordinates.size.width, origin.y + coordinates.size.height,
            )
            if (bounds != mine) {
                mine?.let(into::remove)
                into.add(bounds)
                mine = bounds
            }
        }
    }

/** Whether a map click at this position landed under a piece of chrome. */
private fun List<android.graphics.RectF>.covers(map: MapLibreMap, point: LatLng): Boolean {
    if (isEmpty()) return false
    val screen = map.projection.toScreenLocation(point)
    return any { it.contains(screen.x, screen.y) }
}

/** Room around a framed track, so its ends are not against the screen edge. */
private const val FOCUS_PADDING_PX = 90

/**
 * What the file picker will offer.
 *
 * Wide on purpose. GPX has no registered MIME type that providers agree on —
 * Drive calls it `application/octet-stream`, a file manager may call it
 * `application/gpx+xml` or nothing at all — so a precise filter greys out the
 * very file somebody is trying to pick. The server checks the extension and
 * rejects anything it cannot parse, which is the honest place for that test.
 */
private val TRACK_FILE_TYPES = arrayOf("*/*")

/**
 * The name a content URI is presenting itself under.
 *
 * Needed rather than nice: the server picks its parser from the extension, so
 * an import whose name is lost arrives as an unparseable blob. Falls back to
 * the last path segment, which is right for a plain file URI and harmless
 * otherwise.
 */
private fun android.net.Uri.fileName(context: android.content.Context): String? = runCatching {
    context.contentResolver.query(this, null, null, null, null)?.use { cursor ->
        val column = cursor.getColumnIndex(android.provider.OpenableColumns.DISPLAY_NAME)
        if (column >= 0 && cursor.moveToFirst()) cursor.getString(column) else null
    }
}.getOrNull() ?: lastPathSegment?.substringAfterLast('/')

/**
 * The land and trails under a tap, read from what is drawn.
 *
 * A few pixels of slop around the point, because a trail is a one-pixel line
 * and nobody hits one exactly. Layer ids come from [LAYER_GROUPS] so this
 * cannot drift from what the map is actually showing, and a missing layer is
 * skipped rather than an error — the served style is trimmed to the archives
 * that exist, so the trail layers genuinely are not there until a region is
 * downloaded.
 */
private fun MapLibreMap.surroundingsAt(point: LatLng): PointSurroundings {
    val screen = projection.toScreenLocation(point)
    val slop = TAP_SLOP_PX
    val box = android.graphics.RectF(
        screen.x - slop, screen.y - slop, screen.x + slop, screen.y + slop,
    )

    fun query(ids: List<String>): List<Feature> = runCatching {
        queryRenderedFeatures(box, *ids.toTypedArray())
    }.getOrDefault(emptyList())

    // The fills only: the group's other layers are names and edges, and a name
    // hit first used to stand in for the land it labels.
    val land = publicLandAt(
        query(PUBLIC_LAND_FILLS).map { f ->
            fun text(key: String) = f.getStringProperty(key)?.takeIf { it.isNotBlank() }
            LandPiece(
                name = text("name"),
                type = text("land_type"),
                ownership = text("ownership"),
                minZoom = f.getNumberProperty("min_zoom")?.toInt() ?: 0,
            )
        }
    )

    val trailLayers = LAYER_GROUPS
        .filter { it.id == "trails" || it.id == "long_trails" }
        .flatMap { it.layers }
    val trails = query(trailLayers)
        .mapNotNull { feature ->
            feature.getStringProperty("name")?.takeIf { it.isNotBlank() }
        }
        .distinct()
        .take(MAX_NEARBY_TRAILS)

    return PointSurroundings(
        landName = land.firstOrNull()?.name,
        landType = land.firstOrNull()?.type,
        landOwnership = land.firstOrNull()?.ownership,
        landAround = land.drop(1).mapNotNull { it.name },
        trails = trails,
    )
}

/** A trail is a hairline; a fingertip is not. */
private const val TAP_SLOP_PX = 14f

/** Enough to say what is around without turning the sheet into a list. */
private const val MAX_NEARBY_TRAILS = 6

/**
 * A bounds as the four points that define it.
 *
 * [frameCamera] takes points rather than a bounds so it can nudge a degenerate
 * one open; handing it the corners lets a saved area reuse the same framing —
 * including the zoom cap, which matters here because a small region would
 * otherwise be framed closer than any tile exists for.
 */
private fun org.maplibre.android.geometry.LatLngBounds.corners(): List<LatLng> = listOf(
    LatLng(latitudeNorth, longitudeEast),
    LatLng(latitudeSouth, longitudeWest),
)

private const val ROUTE_SEGMENTS_SOURCE = "tracks_route_segments"
private const val ROUTE_SEGMENTS_LAYER = "tracks_route_segments_label"

/**
 * How long each piece of the line being drawn is, written on the piece.
 *
 * The bar can only say what the whole route comes to, which is the answer to a
 * question asked once at the end. While the line is being built the useful
 * number is per-leg — this bit down to the lake is 2.4 km, that bit over the
 * saddle is 11 — and it is useful *in place*, next to the leg it describes,
 * because that is where the decision to keep or move the point is being made.
 *
 * Placed halfway along the drawn geometry rather than between the two taps, so
 * a leg that follows a switchbacked trail carries its label on the trail.
 */
internal fun drawSegmentLabels(style: Style, segments: List<RouteSegment>) {
    if (!style.isFullyLoaded) return

    val features = FeatureCollection.fromFeatures(
        segments.map { segment ->
            Feature.fromGeometry(Point.fromLngLat(segment.lng, segment.lat)).apply {
                addStringProperty("label", distance(segment.metres))
            }
        }
    )

    (style.getSource(ROUTE_SEGMENTS_SOURCE) as? GeoJsonSource)?.setGeoJson(features)
        ?: run {
            style.addSource(GeoJsonSource(ROUTE_SEGMENTS_SOURCE, features))
            style.addLayer(
                SymbolLayer(ROUTE_SEGMENTS_LAYER, ROUTE_SEGMENTS_SOURCE).withProperties(
                    PropertyFactory.textField(Expression.get("label")),
                    // See [LABEL_FONT]: without this the distances are computed,
                    // placed, and drawn in a font that does not exist.
                    PropertyFactory.textFont(LABEL_FONT),
                    PropertyFactory.textSize(11f),
                    PropertyFactory.textColor("#1d4ed8"),
                    PropertyFactory.textHaloColor("#ffffff"),
                    PropertyFactory.textHaloWidth(1.6f),
                    // Off the line rather than on it: a label centred on the
                    // route hides the very geometry it is measuring.
                    PropertyFactory.textOffset(arrayOf(0f, -0.9f)),
                    // Every leg is labelled, always. These are transient — they
                    // exist only while a line is being drawn — and a label the
                    // placement engine dropped for clutter would read as a leg
                    // with no length rather than as a crowded map.
                    PropertyFactory.textAllowOverlap(true),
                    PropertyFactory.textIgnorePlacement(true),
                ),
            )
        }
}

/**
 * The handles of the line being drawn, as things you can grab.
 *
 * One small touch target per handle, positioned over the map — *not* one sheet
 * across the whole screen. That was the first attempt and it broke placing
 * points entirely: a full-screen `pointerInput` wins the hit test at every
 * position, so the MapView beneath it stopped receiving taps and the second
 * point of every route went nowhere. Declining to consume is not enough; being
 * hit at all is what takes the map out of the path.
 *
 * The positions are recomputed as the camera moves, because they are projected
 * screen coordinates of world positions and the world slides under them on
 * every pan. Cheap: a handful of points, and only while a line is being drawn.
 *
 * While a handle is held, the map's own scrolling is switched off. An embedded
 * view gets its own touch dispatch regardless of what Compose does with the
 * gesture, so without this the map pans out from under the point being moved.
 */
@Composable
private fun RouteHandles(
    map: MapLibreMap?,
    waypoints: List<LatLng>,
    grabbed: (Boolean) -> Unit,
    onMove: (Int, LatLng, Boolean) -> Unit,
    onTap: (Int, IntOffset) -> Unit,
) {
    val ready = map ?: return
    if (waypoints.isEmpty()) return

    // Bumped on every camera change so the projections below are recomputed.
    // Both listeners: a fling reports moves, a programmatic fly-to may only
    // report idle, and a handle left behind by either is a target that is not
    // where it is drawn.
    var camera by remember { mutableStateOf(0) }
    DisposableEffect(ready) {
        val moving = MapLibreMap.OnCameraMoveListener { camera++ }
        val idle = MapLibreMap.OnCameraIdleListener { camera++ }
        ready.addOnCameraMoveListener(moving)
        ready.addOnCameraIdleListener(idle)
        onDispose {
            ready.removeOnCameraMoveListener(moving)
            ready.removeOnCameraIdleListener(idle)
        }
    }

    val positions = remember(waypoints, camera) {
        waypoints.map { ready.projection.toScreenLocation(it) }
    }
    val live = rememberUpdatedState(positions)
    val move = rememberUpdatedState(onMove)
    val tap = rememberUpdatedState(onTap)
    val half = with(LocalDensity.current) { HANDLE_TOUCH.toPx() / 2f }
    val moveSlop = with(LocalDensity.current) { HANDLE_DRAG_SLOP.toPx() }

    positions.forEachIndexed { index, screen ->
        Box(
            Modifier
                .offset { IntOffset((screen.x - half).toInt(), (screen.y - half).toInt()) }
                .size(HANDLE_TOUCH)
                .pointerInput(index, ready) {
                    awaitEachGesture {
                        val down = awaitFirstDown(requireUnconsumed = false)
                        down.consume()
                        grabbed(true)
                        ready.uiSettings.isScrollGesturesEnabled = false

                        // The box is centred on the handle and moves with it, so
                        // a position local to the box plus the box's own origin
                        // is the finger — and stays the finger as the point is
                        // dragged out from under it.
                        fun rootOf(local: androidx.compose.ui.geometry.Offset) =
                            live.value.getOrNull(index)?.let {
                                androidx.compose.ui.geometry.Offset(
                                    it.x - half + local.x,
                                    it.y - half + local.y,
                                )
                            }

                        var moved = false
                        try {
                            while (true) {
                                val change = awaitPointerEvent().changes
                                    .firstOrNull { it.id == down.id } ?: break
                                if (change.changedToUp()) {
                                    change.consume()
                                    // A press that never travelled is a tap, and
                                    // asks about the point rather than moving it.
                                    if (moved) {
                                        rootOf(change.position)?.let {
                                            move.value(index, ready.latLngAt(it), true)
                                        }
                                    } else {
                                        tap.value(
                                            index,
                                            IntOffset(screen.x.toInt(), screen.y.toInt()),
                                        )
                                    }
                                    break
                                }
                                if (!moved &&
                                    (change.position - down.position).getDistance() > moveSlop
                                ) {
                                    moved = true
                                }
                                if (moved) {
                                    rootOf(change.position)?.let {
                                        move.value(index, ready.latLngAt(it), false)
                                    }
                                }
                                change.consume()
                            }
                        } finally {
                            ready.uiSettings.isScrollGesturesEnabled = true
                            grabbed(false)
                        }
                    }
                }
        )
    }
}

/** Big enough for a fingertip, small enough to leave the map tappable around it. */
private val HANDLE_TOUCH = 44.dp

/** The handle within [slop] pixels of a screen position, nearest first. */
private fun MapLibreMap.handleAt(
    position: androidx.compose.ui.geometry.Offset,
    handles: List<LatLng>,
    slop: Float,
): Int? {
    var best: Int? = null
    var bestDistance = slop
    handles.forEachIndexed { index, handle ->
        val screen = projection.toScreenLocation(handle)
        val distance = kotlin.math.hypot(screen.x - position.x, screen.y - position.y)
        if (distance <= bestDistance) {
            bestDistance = distance
            best = index
        }
    }
    return best
}

/** Whether a map click landed on one of the line's own handles. */
private fun MapLibreMap.handleNear(point: LatLng, handles: List<LatLng>): Int? {
    if (handles.isEmpty()) return null
    val screen = projection.toScreenLocation(point)
    return handleAt(
        androidx.compose.ui.geometry.Offset(screen.x, screen.y),
        handles,
        HANDLE_GRAB_PX,
    )
}

private fun MapLibreMap.latLngAt(position: androidx.compose.ui.geometry.Offset): LatLng =
    projection.fromScreenLocation(android.graphics.PointF(position.x, position.y))

private fun androidx.compose.ui.geometry.Offset.asIntOffset(): IntOffset =
    IntOffset(x.toInt(), y.toInt())

/**
 * How close a finger has to be to a handle to have grabbed it.
 *
 * Larger than the dot it is grabbing, because the dot is drawn for the eye and
 * this is sized for a fingertip.
 */
private val HANDLE_GRAB = 26.dp

/** The same distance in raw pixels, for the map's own click arbitration. */
private const val HANDLE_GRAB_PX = 70f

/** Clear of the handle, so the menu points at it rather than hiding it. */
private const val HANDLE_MENU_GAP_PX = 18

/** Far enough that a shaky tap is still a tap and not a two-metre move. */
private val HANDLE_DRAG_SLOP = 7.dp


private tailrec fun android.content.Context.findActivity(): android.app.Activity? = when (this) {
    is android.app.Activity -> this
    is android.content.ContextWrapper -> baseContext.findActivity()
    else -> null
}

/** [point] moved onto the terrain under it when the map is tilted: see [TerrainTap]. */
private suspend fun MapLibreMap.groundAt(point: LatLng, elevation: suspend (Double, Double) -> Double?): LatLng {
    val camera = TerrainTap.camera(this) ?: return point
    return TerrainTap.ground(point, camera) { elevation(it.latitude, it.longitude) }
}

/**
 * Where the phone is, as the map's location dot last knew it: the start
 * the directions card offers. Null when the dot is off, so the start is
 * then the first tap; the card never turns location on by itself.
 */
private fun hereOf(map: MapLibreMap?): DirectionsViewModel.Stop? = runCatching {
    val component = map?.locationComponent ?: return@runCatching null
    if (!component.isLocationComponentActivated || !component.isLocationComponentEnabled) return@runCatching null
    component.lastKnownLocation?.let { DirectionsViewModel.Stop(it.longitude, it.latitude, "Your location", here = true) }
}.getOrNull()
