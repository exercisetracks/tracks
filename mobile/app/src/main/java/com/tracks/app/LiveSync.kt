// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app

import com.tracks.core.api.NotAuthenticatedException
import com.tracks.core.api.SyncHttpException
import com.tracks.core.api.VaultLockedException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.launch

/**
 * Hears about a change on the server within seconds of it being made, for as
 * long as someone could act on it: the web's "Open on phone" reaching the
 * phone while the person is still at the desk, instead of at the next
 * six-hourly sync ([SyncWorker]).
 *
 * There is no push service to lean on: no Firebase on a phone that may have no
 * Google services, talking to a server its owner runs. So the phone asks the
 * server to tell it (`/sync/wait`, a request the server holds until there is
 * something to pull) and runs an ordinary pull when it answers. Nothing about
 * the sync changes: the wait only says *when* to pull, and the pull is the
 * same merge every other sync runs (docs/offline-first.md).
 *
 * ## When it waits
 *
 * - **The app is on screen**: for any change, so what is edited on the web
 *   shows up on the open phone.
 * - **The app is not on screen, but the watch link holds the process**
 *   ([WatchLinkService], a foreground service): for settings only, which is
 *   where a sent route lands, so ordinary edits on the web do not cost the
 *   phone a pull each. And only on an unmetered network with the battery
 *   saver off: every wait that ends is a request, and on a mobile network each
 *   one wakes the radio. That is the one resource SyncWorker's six hours are
 *   chosen to spare, and someone sending a route from their desk is almost
 *   always on their own Wi-Fi.
 * - **Otherwise not at all.** Without a foreground service Android cuts a
 *   backgrounded app off the network in Doze, and keeping one alive just to
 *   listen would be a permanent notification for a rare event. The route is
 *   picked up the moment the app is opened instead (the first wait answers at
 *   once), or at the next sync.
 */
class LiveSync(
    private val scope: CoroutineScope,
    private val linked: suspend () -> Boolean,
    private val cursor: suspend () -> Long,
    private val wait: suspend (since: Long, entities: List<String>?, holdSeconds: Int) -> Boolean,
    private val pull: suspend () -> Unit,
    /** Whether a phone not in use may wait now: unmetered, not saving power. */
    private val backgroundAllowed: () -> Boolean,
) {
    enum class Mode(val entities: List<String>?, val holdSeconds: Int) {
        Off(null, 0),
        /**
         * Everything, and the server's default hold: under a minute, below
         * the idle timeout of any proxy or NAT a request is likely to cross.
         */
        Foreground(null, 55),
        /**
         * Settings only, held longer: on Wi-Fi a home router's NAT keeps an
         * idle connection for minutes, and each wait that ends is a wake-up.
         */
        Background(listOf("settings"), 170),
    }

    private val visible = MutableStateFlow(false)
    private val held = MutableStateFlow(false)

    /** The app came on screen or left it (MainActivity's onStart and onStop). */
    fun appVisible(on: Boolean) {
        visible.value = on
    }

    /** A foreground service is keeping the process alive (the watch link). */
    fun processHeld(on: Boolean) {
        held.value = on
    }

    @OptIn(ExperimentalCoroutinesApi::class)
    fun start() {
        scope.launch {
            combine(visible, held) { v, h ->
                when {
                    v -> Mode.Foreground
                    h -> Mode.Background
                    else -> Mode.Off
                }
            }.distinctUntilChanged().collectLatest { mode -> if (mode != Mode.Off) listen(mode) }
        }
    }

    private suspend fun listen(mode: Mode) {
        var failures = 0
        while (true) {
            if (!linked()) {
                // Standalone, or signed out: nothing to listen to. Linking
                // happens on screen, and the next onStart starts this again.
                return
            }
            if (mode == Mode.Background && !backgroundAllowed()) {
                // Checking costs nothing (no radio), so a phone that walks in
                // the door and joins its Wi-Fi starts listening within this.
                delay(RECHECK_MS)
                continue
            }
            try {
                val since = cursor()
                if (wait(since, mode.entities, mode.holdSeconds)) {
                    pull()
                    // A wake that left the cursor where it was (a pull that
                    // failed quietly, a row the pull cannot take) would
                    // otherwise come straight back: wait answers at once.
                    // And a burst of changes on the server is one pull, not
                    // one each.
                    delay(if (cursor() == since) STALLED_MS else BETWEEN_PULLS_MS)
                }
                failures = 0
            } catch (e: CancellationException) {
                throw e
            } catch (e: NotAuthenticatedException) {
                return // no amount of waiting produces credentials (SyncWorker's rule)
            } catch (e: VaultLockedException) {
                return // the pull needs the vault, which needs the person
            } catch (e: SyncHttpException) {
                // A server older than /sync/wait: it will not grow one while
                // the app is open. Asked again on the next onStart.
                if (e.status == 404) return
                failures++
                delay(backoffMs(failures))
            } catch (e: Exception) {
                // No network, a server restarting: the expected failures.
                failures++
                delay(backoffMs(failures))
            }
        }
    }

    companion object {
        const val RECHECK_MS = 60_000L
        const val BETWEEN_PULLS_MS = 3_000L
        const val STALLED_MS = 60_000L
        const val MAX_BACKOFF_MS = 5 * 60_000L

        /** 15 s, 30 s, 1 min… up to five minutes between tries. */
        fun backoffMs(failures: Int): Long =
            (15_000L shl (failures - 1).coerceIn(0, 5)).coerceAtMost(MAX_BACKOFF_MS)
    }
}
