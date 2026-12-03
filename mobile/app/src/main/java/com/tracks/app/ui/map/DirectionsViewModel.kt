// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.map

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.tracks.app.AppContainer
import com.tracks.app.map.PhoneDirections
import com.tracks.core.nav.DirectionsWords
import com.tracks.core.nav.Navigation
import com.tracks.core.nav.PhoneRoute
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/**
 * The Map tab's directions card: stops, a mode, and each mode's route
 * (docs/navigation-plan.md, the phone preview). The web's card
 * (useDirections.js) on the phone, with the same order of asking: the chosen
 * mode first, so its line draws as soon as it can, then the others one at a
 * time for their times, since BRouter on a phone runs one search at a time
 * anyway.
 *
 * Routes come from [PhoneDirections]: made on the phone when it holds the
 * data, else by the server.
 */
class DirectionsViewModel(internal val container: AppContainer) : ViewModel() {

    /** A stop: a place's name, "Your location", or the coordinates of a tap. */
    data class Stop(val lng: Double, val lat: Double, val name: String, val here: Boolean = false)

    sealed interface ModeResult {
        data object Loading : ModeResult
        data class Done(val answer: PhoneDirections.Answer) : ModeResult
        data class Failed(val message: String, val code: String) : ModeResult
    }

    data class State(
        val open: Boolean = false,
        /** In order; null is a slot the next map tap fills. */
        val stops: List<Stop?> = listOf(null, null),
        val mode: String = "car",
        /**
         * Overland only. On by default, as on the web: overlanding is driving
         * the tracks a car route avoids; the switch keeps to graded roads.
         */
        val allow4x4: Boolean = true,
        val results: Map<String, ModeResult> = emptyMap(),
        /** The step marked on the line, from a tap on the turn list. */
        val focus: Int? = null,
        /** Where on the line a finger on the height profile is, `[lng, lat]`. */
        val cursor: List<Double>? = null,
        /** A route sent from the web, waiting for Show or Dismiss. */
        val offer: PhoneRoute? = null,
    ) {
        val ready: Boolean get() = stops.size >= 2 && stops.all { it != null }
        val chosen: ModeResult? get() = results[mode]
        val answer: PhoneDirections.Answer? get() = (chosen as? ModeResult.Done)?.answer
    }

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state

    private var routing: Job? = null

    init {
        // The web's "Open on phone": offered when it arrives with a sync.
        viewModelScope.launch {
            container.sources.version.collect {
                val offer = runCatching { container.sources.phoneRoute() }.getOrNull()
                _state.update { it.copy(offer = offer) }
            }
        }
        viewModelScope.launch { runCatching { container.directions.refreshPaceSoon() } }
    }

    /**
     * Open the card towards [destination], from [here] when the phone knows
     * where it is; otherwise the start is the next tap on the map.
     */
    fun open(destination: Stop, here: Stop?) {
        _state.update { it.copy(open = true, stops = listOf(here, destination), results = emptyMap(), focus = null, cursor = null) }
        route()
    }

    fun close() {
        routing?.cancel()
        _state.update { State(mode = it.mode, allow4x4 = it.allow4x4, offer = it.offer) }
    }

    /** A tap on the map while the card is open: fills the first empty stop. */
    fun tapped(stop: Stop): Boolean {
        val s = _state.value
        val slot = s.stops.indexOfFirst { it == null }
        if (!s.open || slot < 0) return false
        _state.update { it.copy(stops = it.stops.toMutableList().also { l -> l[slot] = stop }) }
        route()
        return true
    }

    fun addStop() {
        if (_state.value.stops.size >= Navigation.MAX_STOPS) return
        _state.update { it.copy(stops = it.stops + null) }
    }

    fun removeStop(index: Int) {
        _state.update { s ->
            val left = s.stops.toMutableList().also { it.removeAt(index) }
            s.copy(stops = if (left.size < 2) left + null else left)
        }
        route()
    }

    fun clearStop(index: Int) {
        _state.update { s -> s.copy(stops = s.stops.toMutableList().also { it[index] = null }, results = emptyMap()) }
        routing?.cancel()
    }

    fun reverse() {
        _state.update { it.copy(stops = it.stops.reversed()) }
        route()
    }

    fun setMode(mode: String) {
        _state.update { it.copy(mode = mode, focus = null, cursor = null) }
        // Asked for already, or being asked for; a failed one is asked again.
        if (_state.value.results[mode] !is ModeResult.Done) route(keepDone = true)
    }

    fun setAllow4x4(on: Boolean) {
        _state.update { it.copy(allow4x4 = on, results = it.results - "overland") }
        route(keepDone = true)
    }

    fun focus(step: Int?) = _state.update { it.copy(focus = step, cursor = null) }

    fun scrub(at: List<Double>?) = _state.update { it.copy(cursor = at) }

    /** Show the web's route, and clear the offer: it is offered once. */
    fun takeOffer() {
        val offer = _state.value.offer ?: return
        _state.update {
            it.copy(
                open = true,
                stops = offer.stops.mapIndexed { i, s ->
                    Stop(s.lng, s.lat, s.name?.takeIf { n -> n.isNotBlank() } ?: "Stop ${letter(i)}")
                },
                mode = offer.mode,
                allow4x4 = offer.allow4x4,
                results = emptyMap(),
                focus = null,
                offer = null,
            )
        }
        clearOffer()
        route()
    }

    fun dismissOffer() {
        _state.update { it.copy(offer = null) }
        clearOffer()
    }

    private fun clearOffer() {
        viewModelScope.launch { runCatching { container.sources.writeSetting("phone_route", null) } }
    }

    /**
     * Ask for the chosen mode, then the rest, cancelling any asking before.
     * [keepDone] keeps the routes already made, when only the mode or an
     * option changed and the stops did not.
     */
    private fun route(keepDone: Boolean = false) {
        routing?.cancel()
        val s = _state.value
        if (!s.ready) {
            _state.update { it.copy(results = emptyMap()) }
            return
        }
        val stops = s.stops.map { listOf(it!!.lng, it.lat) }
        val order = listOf(s.mode) + Navigation.MODES.filter { it != s.mode }
        val keep = if (keepDone) s.results.filterValues { it is ModeResult.Done } else emptyMap()
        _state.update { it.copy(results = keep, focus = null, cursor = null) }
        routing = viewModelScope.launch {
            for (mode in order) {
                if (_state.value.results[mode] is ModeResult.Done) continue
                _state.update { it.copy(results = it.results + (mode to ModeResult.Loading)) }
                val result = try {
                    ModeResult.Done(container.directions.route(stops, mode, _state.value.allow4x4))
                } catch (e: CancellationException) {
                    throw e
                } catch (r: Navigation.Refused) {
                    ModeResult.Failed(DirectionsWords.refusal(r), r.code)
                } catch (e: Exception) {
                    ModeResult.Failed("Directions failed", "routing_failed")
                }
                _state.update { it.copy(results = it.results + (mode to result)) }
                // A refusal that is the stops' doing holds for every mode;
                // asking the others would only say it four more times.
                if (result is ModeResult.Failed && result.code in STOPS_REFUSALS) {
                    _state.update { st -> st.copy(results = Navigation.MODES.associateWith { result }) }
                    break
                }
            }
        }
    }

    private companion object {
        val STOPS_REFUSALS = setOf("too_far", "outside_areas", "bad_stops")
    }
}

/** A stop's letter: A, B, C… as the map marks them. */
internal fun letter(index: Int): String = ('A' + index.coerceIn(0, 25)).toString()
