// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.map

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.tracks.app.AppContainer
import com.tracks.core.api.NotAuthenticatedException
import com.tracks.core.api.VaultLockedException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.builtins.serializer

data class MapUiState(
    val loading: Boolean = true,
    val styleJson: String? = null,
    /** Every GPS point the user has, as [lng, lat] pairs, for the heatmap. */
    val heatmap: List<List<Double>> = emptyList(),
    val error: String? = null,
    /**
     * Set when the basemap is up but the user's own tracks are not.
     *
     * Its own field rather than [error], because the two are different
     * screens: [error] means there is no map at all, this means there is a map
     * with nothing of the user's on it — which is exactly what a lapsed vault
     * looks like, since the heatmap is built from encrypted lat/lng columns.
     */
    val overlayNotice: String? = null,
    /**
     * No server and no cached style: the map is drawn on a plain canvas (see
     * [blankStyleJson]) with the person's own tracks and places on it, and
     * this one line says why the ground is empty. Public tile sources were
     * considered and deliberately deferred — they would send the phone's
     * location to a third party, which is a choice for the user to make
     * knowingly, not a silent fallback.
     */
    val blankBasemap: Boolean = false,
)

const val NO_SERVER_BASEMAP_NOTICE =
    "Basemaps come from a Tracks server — link one in Settings. Your tracks and places still draw here."

/**
 * The plainest style MapLibre will render: one background layer and nothing
 * else. Sources the screen adds (tracks, courses, waypoints) draw over it as
 * they would over a real basemap.
 */
fun blankStyleJson(backgroundHex: String): String =
    """{"version":8,"name":"blank","sources":{},"layers":[{"id":"background","type":"background","paint":{"background-color":"$backgroundHex"}}]}"""

/**
 * The style, and the heatmap.
 *
 * The style is cached to disk on every fetch and shown from there first (see
 * [openStyle]). That is not only a speed optimisation — it is what makes the Map tab open at all
 * with no signal. A 124-layer style document is the one thing the map cannot
 * render without, and re-fetching it on every visit would mean the map works
 * in town and shows an error in a valley.
 *
 * Tiles are a separate problem and not solved here: with no network the style
 * loads, the layers exist, and the basemap comes up empty until a region has
 * been downloaded. That is the PMTiles work, and it is deliberately not
 * pretended-at — an empty map that says why beats a spinner that never ends.
 */
class MapViewModel(private val container: AppContainer) : ViewModel() {

    private val _state = MutableStateFlow(MapUiState())
    val state: StateFlow<MapUiState> = _state.asStateFlow()

    init {
        load()
    }

    fun load() {
        viewModelScope.launch {
            val cache = container.mapStyleCache()
            val cached = withContext(Dispatchers.IO) { cache.read() }
            val linked = container.isLinked()
            // Only an open with nothing to draw waits, and only one that has a
            // server to wait for. This is also called when the server's
            // coverage changes (a region landing adds whole sources to the
            // style), and replacing a perfectly good map with a spinner because
            // a download finished elsewhere is worse than swapping the
            // document underneath it.
            if (_state.value.styleJson == null && cached == null) {
                _state.update {
                    if (linked) it.copy(loading = true, error = null)
                    // A phone that has never had a server has no style to fall
                    // back on, and that is a normal state, not an error.
                    else it.copy(loading = false, blankBasemap = true)
                }
            }
            // The heatmap is the phone's own and has no reason to wait on a
            // server that may never answer.
            launch { loadHeatmap() }

            val failure = openStyle(
                cached = cached,
                show = { style ->
                    _state.update { it.copy(loading = false, styleJson = style, blankBasemap = false, error = null) }
                },
                fetch = {
                    container.client().mapStyleJson()
                        .also { fresh -> withContext(Dispatchers.IO) { cache.write(fresh) } }
                },
            )
            if (failure != null && _state.value.styleJson == null && linked) {
                _state.update {
                    it.copy(
                        loading = false,
                        error = "Could not load the map style: ${failure.message ?: "no connection"}",
                    )
                }
            }
            // The server answered, so this is a moment to fetch what a saved
            // area is still missing (its places for offline search, chiefly
            // after an update changes them). Otherwise that waits for the
            // downloads list to be opened, which some people never do. Once
            // a process: a fetch that keeps failing should not start the job
            // on every visit to this tab.
            if (failure == null && linked && !extrasChecked && container.packs.extrasDue().isNotEmpty()) {
                extrasChecked = true
                com.tracks.app.map.packs.PackJobs.schedule(container.appContext, userInitiated = false)
            }
        }
    }

    /** Where you have been, from the tracks in this phone's own files — no request, and nothing to go stale. */
    private suspend fun loadHeatmap() {
        val heatmap = withContext(Dispatchers.Default) {
            runCatching { container.library.heatmap() }.getOrDefault(emptyList())
        }
        _state.update { it.copy(heatmap = heatmap, overlayNotice = null) }
    }

    /**
     * The heatmap is built from encrypted lat/lng columns, so it is the first
     * thing on this screen to notice a lapsed crypto session — and a 401 here
     * means "unlock", not "sign in", which is a distinction the user can act
     * on and a bare error message is not.
     */
    private fun describeOverlayFailure(e: Throwable): String = when (e) {
        is VaultLockedException ->
            "Your tracks are locked. Enter your password on the Settings tab to show them."
        is NotAuthenticatedException -> "Sign in on the Settings tab to see your tracks."
        else -> "Could not load your tracks: ${e.message ?: "no connection"}"
    }

    private companion object {
        /** Per process, not per screen: see [load]. */
        @Volatile
        var extrasChecked = false
    }
}

/**
 * Shows [cached] at once, then fetches, and shows the fresh style too if it
 * differs. Returns why the fetch failed, if it did.
 *
 * The disk first, the server second. The other way round, the Map tab sat on
 * a spinner whenever the server could not be reached (in the field, or with
 * the server down) for as long as the request took to give up, though the
 * style and the downloaded regions it draws were on the phone all along.
 *
 * Still fetched every time, not only when the disk is empty: the server
 * narrows each source's zooms to the tile archives that exist, so the style
 * changes when a region is built, and a copy never refreshed pins the phone
 * to whatever it saw first. A fresh copy identical to the cached one is not
 * shown again, since each new document is a full style reload.
 */
internal suspend fun openStyle(
    cached: String?,
    show: (String) -> Unit,
    fetch: suspend () -> String,
): Throwable? {
    cached?.let(show)
    return runCatching { fetch() }.fold(
        onSuccess = { fresh -> if (fresh != cached) show(fresh); null },
        onFailure = { it },
    )
}
