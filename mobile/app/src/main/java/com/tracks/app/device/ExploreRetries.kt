// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.device

/**
 * What to do about a failed Explore session (courses and saved places), by
 * how many have failed in a row.
 *
 * The usual failure is the first session of a connection: the watch says it
 * is ready, and in the same moment it is asked to bond, to list its files for
 * the opening sync and to start an Explore session. A watch that has been out
 * of touch for a while has the most to send, and it ends the Explore session
 * FAILED within a second (sighted 2026-10-19), while a session asked again
 * once the sync is over finishes. Telling the person at the first failure
 * put "couldn't finish syncing" in front of them nearly every time the app
 * was opened, for a trouble the next session would have cleared.
 *
 * So the first failure is retried on the same link, once the watch sync has
 * finished; the second on a link built from nothing (what force-stopping the
 * app used to cure, see WatchManager.retryExploreAfterSync); only the third
 * is reported. Any session that finishes starts the count again.
 */
internal class ExploreRetries {
    enum class Step { SAME_LINK, FRESH_LINK, TELL }

    private var failed = 0

    @Synchronized
    fun onFailure(): Step {
        failed++
        return when (failed) {
            1 -> Step.SAME_LINK
            2 -> Step.FRESH_LINK
            else -> Step.TELL
        }
    }

    @Synchronized
    fun onSuccess() { failed = 0 }

    companion object {
        /** After the watch sync ends, so the watch is not answering two at once. */
        const val SETTLE_MS = 10_000L
        /** A watch sync longer than this is not waited out; the retry goes ahead. */
        const val MAX_WAIT_MS = 10 * 60_000L
    }
}
