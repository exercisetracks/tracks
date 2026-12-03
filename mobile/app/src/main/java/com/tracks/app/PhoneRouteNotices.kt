// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.Build
import androidx.core.app.NotificationCompat
import com.tracks.core.nav.PhoneRoute

/**
 * Says so when a route sent from the web ("Open on phone") arrives: once in
 * the notification shade, which is how someone at their desk learns the phone
 * has it, and once on the status pill for someone already in the app. The map
 * offers the route itself (DirectionsViewModel.offer); this is only the news.
 *
 * Whatever brought the route (LiveSync, the six-hourly sync, pull to sync),
 * the replica changed, and [seen] is called with what is there now. A route
 * is news once: its `at` (when the web sent it) is remembered, so a restart,
 * or the next of many syncs, does not announce it again, and a second send of
 * the same stops does. When the route is taken or put away on the phone, or
 * cleared anywhere, the notification goes with it.
 */
class PhoneRouteNotices(
    private val lastAt: () -> Long,
    private val remember: (Long) -> Unit,
    private val notify: (PhoneRoute) -> Unit,
    private val cancel: () -> Unit,
    private val post: (String) -> Unit,
) {
    fun seen(route: PhoneRoute?) {
        if (route == null) {
            cancel()
            return
        }
        if (route.at <= lastAt()) return
        remember(route.at)
        notify(route)
        post(MESSAGE)
    }

    companion object {
        /** A result, in the pill's voice (docs/mobile-status-ui.md): the fact, then where. */
        const val MESSAGE = "A route from the web is on the map"

        const val CHANNEL_ID = "phone_route"
        const val NOTIFICATION_ID = 1201

        /** "Cycling to Hut · 3 stops": what was sent, so it can be told apart from the last one. */
        fun describe(route: PhoneRoute): String {
            val mode = when (route.mode) {
                "car" -> "Driving"
                "cycling" -> "Cycling"
                "mtb" -> "Mountain biking"
                "hiking" -> "Hiking"
                "overland" -> "Overlanding"
                else -> "Directions"
            }
            val to = route.stops.lastOrNull()?.name?.takeIf { it.isNotBlank() }
            val stops = if (route.stops.size > 2) " · ${route.stops.size} stops" else ""
            return (if (to != null) "$mode to $to" else mode) + stops
        }

        /** The tray half, on Android's notification manager. */
        fun show(context: Context, route: PhoneRoute) {
            val manager = context.getSystemService(NotificationManager::class.java) ?: return
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                // Default importance, not low: unlike sync progress, this is
                // something the person asked for a moment ago and is waiting on.
                manager.createNotificationChannel(
                    NotificationChannel(
                        CHANNEL_ID,
                        context.getString(R.string.phone_route_channel_name),
                        NotificationManager.IMPORTANCE_DEFAULT,
                    ).apply { description = context.getString(R.string.phone_route_channel_description) },
                )
            }
            // Straight to the route on the map, not to the offer: the tap is
            // the person saying yes to it.
            val open = PendingIntent.getActivity(
                context, NOTIFICATION_ID,
                Intent(context, MainActivity::class.java)
                    .putExtra(MainActivity.EXTRA_OPEN, MainActivity.OPEN_PHONE_ROUTE)
                    .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
            )
            val notification = NotificationCompat.Builder(context, CHANNEL_ID)
                .setSmallIcon(android.R.drawable.ic_dialog_map)
                .setContentTitle(context.getString(R.string.phone_route_title))
                .setContentText(describe(route))
                .setContentIntent(open)
                .setAutoCancel(true)
                .setCategory(NotificationCompat.CATEGORY_NAVIGATION)
                .build()
            // Without the notification permission this does nothing, and the
            // pill and the map's offer still say it.
            runCatching { manager.notify(NOTIFICATION_ID, notification) }
        }

        fun hide(context: Context) {
            context.getSystemService(NotificationManager::class.java)?.cancel(NOTIFICATION_ID)
        }
    }
}
