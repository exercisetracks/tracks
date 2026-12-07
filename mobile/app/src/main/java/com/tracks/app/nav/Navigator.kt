// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.nav

import com.tracks.app.map.PhoneDirections
import com.tracks.app.ui.status.StatusBoard
import com.tracks.app.ui.status.StatusSource
import com.tracks.core.nav.DirectionsDoc
import com.tracks.core.nav.DirectionsWords
import com.tracks.core.nav.Navigation
import com.tracks.core.nav.NavigationSession
import com.tracks.core.nav.PhoneRouteStop
import com.tracks.core.nav.TurnCues
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/**
 * The trip being navigated, for the whole app: the Map tab draws [state], the
 * notification words it, and [NavigationService] feeds it fixes
 * (docs/navigation-plan.md, "The phone").
 *
 * The guidance itself is [NavigationSession]'s; this holds one session at a
 * time, speaks its cues, and makes a new route when the user leaves the old
 * one: from where they are to the stops still ahead, in the same mode, at
 * most once every [REROUTE_GAP_MS]. The phone makes it when it can, as every
 * route is made ([PhoneDirections]); with neither the data nor a signal the
 * old route stays up with the way back to it, and the next try comes when
 * the gap has passed.
 *
 * **A trip ends by itself.** On arrival it ends once "You have arrived" has
 * been said and seen ([ARRIVED_END_MS]); Done ends it sooner. A trip shown in a
 * car also ends when the car goes away while standing still ([carLeft]).
 * Nobody should have to take a phone out of a pocket to end a drive that is
 * over.
 *
 * The route lives only in memory, for as long as the trip. Where someone is
 * going is not kept once they are there.
 */
class Navigator(
    /** [PhoneDirections.route]: a route between stops, made wherever it can be. */
    private val route: suspend (stops: List<List<Double>>, mode: String, allow4x4: Boolean) -> PhoneDirections.Answer,
    private val status: StatusBoard,
    private val scope: CoroutineScope,
    private val now: () -> Long = System::currentTimeMillis,
) {

    data class State(
        val doc: DirectionsDoc,
        /** The stops of the route on screen; the first is where it started. */
        val stops: List<PhoneRouteStop>,
        val mode: String,
        val guidance: NavigationSession.Guidance? = null,
        /** A new route is being asked for. */
        val rerouting: Boolean = false,
        /** The route on screen was made on this phone. */
        val onPhone: Boolean,
    ) {
        val destination: String get() = stops.lastOrNull()?.name.orEmpty()
        val arrived: Boolean get() = guidance?.arrived == true
    }

    /** Speech and a buzz; the service's [com.tracks.app.run.RunCues]. */
    interface Voice {
        fun say(text: String, buzz: Boolean)
        fun hush()
    }

    private val _state = MutableStateFlow<State?>(null)
    val state: StateFlow<State?> = _state

    private var session: NavigationSession? = null
    private var cues: TurnCues? = null
    private var allow4x4 = false
    private var opening: String? = null
    /** When a new route was last asked for; null before the first. */
    private var lastReroute: Long? = null
    private var rerouting: Job? = null
    /** A failure to re-route has been posted this time off the route. */
    private var told = false
    /** Ends the trip a while after arriving. */
    private var ending: Job? = null
    /** The last fix's speed and when it came: whether the car was moving when it went. */
    private var lastSpeedMps: Double? = null
    private var lastFixAt: Long? = null

    var voice: Voice? = null
        set(value) {
            field = value
            // The opening waits for the voice: the service that owns it
            // starts a moment after the trip does.
            opening?.let { line -> value?.let { it.say(line, true); opening = null } }
        }

    val active: Boolean get() = _state.value != null

    /** Start guidance along [answer], made for [stops] in [mode]. */
    fun start(answer: PhoneDirections.Answer, stops: List<PhoneRouteStop>, mode: String, allow4x4: Boolean) {
        rerouting?.cancel()
        this.allow4x4 = allow4x4
        told = false
        lastReroute = null
        ending?.cancel()
        lastSpeedMps = null
        lastFixAt = null
        begin(answer, stops, mode)
        opening = cues!!.opening(answer.doc)
        voice?.let { v -> opening?.let { v.say(it, true) }; opening = null }
    }

    private fun begin(answer: PhoneDirections.Answer, stops: List<PhoneRouteStop>, mode: String) {
        session = NavigationSession(answer.doc, stops.map { listOf(it.lng, it.lat) })
        cues = TurnCues(mode, arriveAt = stops.last().name.orEmpty())
        _state.value = State(answer.doc, stops, mode, onPhone = answer.onPhone)
    }

    /**
     * The car host's test drive is guiding this trip with invented fixes
     * (car/CarAutoDrive). While it does, the phone's real fixes are ignored,
     * or the two would pull the trip between the road and the desk it is
     * being tested at. Cleared when the trip ends.
     */
    @Volatile
    var simulated: Boolean = false

    /**
     * The next fix, from [NavigationService], or from the test drive with
     * [fromSimulation]. A fix from the source not in charge is dropped.
     */
    fun onFix(fix: NavigationSession.Fix, fromSimulation: Boolean = false) {
        if (fromSimulation != simulated) return
        val s = session ?: return
        val st = _state.value ?: return
        lastSpeedMps = fix.speedMps
        lastFixAt = now()
        val g = s.update(fix) ?: return
        _state.update { it?.copy(guidance = g) }
        cues?.next(s.doc, g, fix.speedMps)?.let { cue -> voice?.say(cue.text, cue.buzz) }
        if (g.arrived && !st.arrived) endLater(s)
        if (g.offRoute) {
            reroute(fix, s, st)
        } else if (told) {
            // Back on the old route by themselves: the failure no longer applies.
            told = false
            status.resolve(StatusSource.Directions)
        }
    }

    private fun reroute(fix: NavigationSession.Fix, s: NavigationSession, st: State) {
        if (rerouting?.isActive == true) return
        lastReroute?.let { if (now() - it < REROUTE_GAP_MS) return }
        lastReroute = now()
        val here = PhoneRouteStop(fix.lng, fix.lat, null)
        val ahead = s.stopsAhead().map { st.stops[it] }
        val stops = listOf(here) + ahead
        _state.update { it?.copy(rerouting = true) }
        status.setJob(StatusSource.Directions, com.tracks.app.ui.status.StatusJob("Finding a new route"))
        rerouting = scope.launch {
            try {
                val answer = route(stops.map { listOf(it.lng, it.lat) }, st.mode, allow4x4)
                if (session !== s) return@launch
                begin(answer, stops, st.mode)
                if (told) status.resolve(StatusSource.Directions)
                told = false
                voice?.say("New route", false)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                if (!told && session === s) {
                    told = true
                    val why = (e as? Navigation.Refused)?.let(DirectionsWords::refusal) ?: "Directions failed"
                    status.post("Could not find a new route. $why", StatusSource.Directions, failed = true)
                }
            } finally {
                status.setJob(StatusSource.Directions, null)
                _state.update { it?.copy(rerouting = false) }
            }
        }
    }

    /**
     * Arrived: the trip ends by itself once the arrival has been spoken and
     * shown on every screen, the phone's Map tab and the car's turn card
     * alike. Not at once, as that would cut the voice off and clear the card
     * before a driver pulling up has glanced at it.
     */
    private fun endLater(s: NavigationSession) {
        ending?.cancel()
        ending = scope.launch {
            delay(ARRIVED_END_MS)
            if (session === s) end()
        }
    }

    /**
     * The car this trip was shown on went away: its engine was turned off,
     * or the phone was unplugged (`car/CarNavigation`).
     *
     * If the car had stopped, or the trip had arrived, the drive is over
     * wherever it stopped, and the trip ends. A car park short of the
     * destination may never count as arriving, and a trip left running would
     * keep guiding a phone in a pocket. If the car was moving, the link
     * dropped mid-drive: the trip goes on, spoken from the phone, and the car
     * shows it again when it reconnects. Unplugging at a red light therefore
     * ends the trip, which a spoken destination starts again. A drive that
     * kept guiding a parked car was the worse mistake.
     */
    fun carLeft() {
        val st = _state.value ?: return
        if (st.arrived || !moving()) end()
    }

    /** The last fix was recent and faster than a car park crawl. A fix with no speed is no evidence of moving. */
    private fun moving(): Boolean {
        val at = lastFixAt ?: return false
        val speed = lastSpeedMps ?: return false
        return speed >= MOVING_MPS && now() - at <= FRESH_FIX_MS
    }

    /**
     * The stops not yet reached, the destination last: what a stop added
     * from the car goes in front of. Empty with no trip.
     */
    fun stopsAhead(): List<PhoneRouteStop> {
        val st = _state.value ?: return emptyList()
        val s = session ?: return st.stops.drop(1)
        return s.stopsAhead().map { st.stops[it] }
    }

    /** Stop guiding: the End button, the notification's, Done, or the trip ending by itself. */
    fun end() {
        simulated = false
        rerouting?.cancel()
        rerouting = null
        ending?.cancel()
        ending = null
        lastSpeedMps = null
        lastFixAt = null
        session = null
        cues = null
        opening = null
        voice?.hush()
        _state.value = null
        status.setJob(StatusSource.Directions, null)
        if (told) status.resolve(StatusSource.Directions)
        told = false
    }

    companion object {
        /** At most one new route this often: each is a search, and a phone's battery. */
        const val REROUTE_GAP_MS = 10_000L

        /**
         * How long "You have arrived" stays before the trip ends by itself:
         * long enough to hear it, and to read the destination on the car's
         * card while pulling up.
         */
        const val ARRIVED_END_MS = 30_000L

        /** Below this (about 5 km/h) a car is standing or crawling in a car park. */
        const val MOVING_MPS = 1.5

        /** A fix older than this says nothing about whether the car is moving now. */
        const val FRESH_FIX_MS = 10_000L
    }
}
