// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.device

import android.content.Context

/**
 * Keeping Tracks Music on the watch at the build this phone carries.
 *
 * ## Never by deleting it
 *
 * Deleting a Connect IQ app deletes its media store with it, so an update
 * that removes the old copy first costs the person every song the watch
 * downloaded. That was tried and taken out (2026-09): the phone sends the new
 * build beside the old one and lets the watch replace it, as it does with a
 * build copied over USB (verified: same storage, account and songs kept). A
 * remove-and-send is offered only when the watch would not take the update,
 * and only as the person's choice, with the cost said (Music › Watch apps).
 *
 * ## Knowing which build the watch has
 *
 * The watch lists a version for each app, but that is the Connect IQ Store's,
 * and this app never goes through the Store. So the app says which build it
 * is (watchapp/source/BuildId.mc) whenever it asks the phone for its
 * settings, which is when it opens and before each sync, and the bundle says
 * which build it carries. Equal means current.
 *
 * Until the app has said anything, the size the watch lists for its file is
 * compared with the bundle's build instead: a copy too old to report its
 * build would otherwise be sent an update on every sync, or never.
 *
 * ## Once per build
 *
 * A build is sent to a watch once. Then the phone waits for the app to say
 * which build it is running: the new one, and the update took; anything
 * else, and the watch kept its old copy, which is when the person is told.
 * Sending it again on every sync would be minutes of Bluetooth each time for
 * a result already known. A size is never taken as proof the watch refused:
 * what the watch counts as an app's size has not been checked against the
 * file, and a wrong "refused" would ask someone to delete their songs.
 */
object MusicAppUpdates {

    /** What the app last said about itself: [build] null for a copy that names none. */
    data class Report(val build: String?)

    /** What the phone knows about one watch's copy. */
    data class Known(
        /** Heard since the last send (or ever, with none sent); null if not. */
        val report: Report?,
        /** The bundle build this phone last sent to the watch. */
        val sent: String?,
    )

    enum class Plan {
        /** The watch runs the build this phone carries. */
        Current,
        /** The watch's copy is older: send the new build. */
        Send,
        /** Sent; the app has not said since whether it took. */
        Waiting,
        /** Sent, and the app still reports another build: the watch kept its copy. */
        Refused,
    }

    /**
     * What to do about one watch's copy of Tracks Music.
     *
     * [bundled] is the build id this phone carries (null: a bundle from before
     * ids, which nothing can be compared with); [bundledSize] its size for
     * this watch's model; [installedSize] the size the watch lists for its
     * copy, when it lists one.
     */
    fun plan(bundled: String?, bundledSize: Int?, known: Known, installedSize: Long?): Plan {
        if (bundled == null) return Plan.Current
        val report = known.report
        if (report != null) {
            if (report.build == bundled) return Plan.Current
            return if (known.sent == bundled) Plan.Refused else Plan.Send
        }
        if (known.sent == bundled) return Plan.Waiting
        if (installedSize != null && bundledSize != null) {
            return if (installedSize == bundledSize.toLong()) Plan.Current else Plan.Send
        }
        return Plan.Send
    }

    // ── per-watch record ────────────────────────────────────────────────────

    /** Kept per watch: a phone may be paired to more than one over its life. */
    class Store(context: Context) {
        private val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

        fun known(watch: String): Known {
            val report = if (prefs.contains(REPORT + watch)) {
                Report(prefs.getString(REPORT + watch, null)?.ifEmpty { null })
            } else {
                null
            }
            return Known(report, prefs.getString(SENT + watch, null))
        }

        /** The app named [build] (or nothing, as null) in a request. */
        fun reported(watch: String, build: String?) {
            prefs.edit().putString(REPORT + watch, build ?: "").apply()
        }

        /**
         * [build] went to the watch. What the app said before is about the old
         * copy, so it is forgotten: only what it says next shows whether the
         * new one took.
         */
        fun sent(watch: String, build: String?) {
            prefs.edit().putString(SENT + watch, build).remove(REPORT + watch).apply()
        }

        /** The build sent has been seen running: nothing is waited for any more. */
        fun confirmed(watch: String) {
            prefs.edit().remove(SENT + watch).apply()
        }

        /** The person has been told [build] was refused, so the next sync does not repeat it. */
        fun toldRefused(watch: String, build: String) {
            prefs.edit().putString(TOLD + watch, build).apply()
        }

        fun wasToldRefused(watch: String, build: String): Boolean = prefs.getString(TOLD + watch, null) == build

        private companion object {
            const val PREFS = "watch_music_app"
            const val REPORT = "report_"
            const val SENT = "sent_"
            const val TOLD = "told_refused_"
        }
    }
}
