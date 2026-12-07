// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.nav

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.os.Build
import android.os.IBinder
import android.util.Log
import androidx.car.app.notification.CarAppExtender
import androidx.car.app.notification.CarPendingIntent
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import com.tracks.app.MainActivity
import com.tracks.app.R
import com.tracks.app.TracksApplication
import com.tracks.app.car.TracksCarAppService
import com.tracks.app.ui.map.ManeuverGlyph
import com.tracks.app.run.RunCues
import com.tracks.core.nav.DirectionsDoc
import com.tracks.core.nav.DirectionsWords
import com.tracks.core.nav.NavigationSession
import com.tracks.core.nav.TurnCues
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.launch

/**
 * Keeps a trip guided with the screen off: one GPS fix a second into the
 * [Navigator], its cues spoken, and the next turn in the notification
 * (docs/navigation-plan.md, "The phone").
 *
 * A location-typed foreground service like [com.tracks.app.run.RunService],
 * for the same reason: Android gives an app location with the screen off only
 * while it says so in a notification that cannot be swiped away. It asks for
 * fixes only while a trip is being guided, and stops on arrival or End.
 *
 * **Alongside a run.** A run being recorded asks the GPS for the same fixes at
 * the same rate. Both listeners are served from the one GPS session the
 * platform runs for the app, so navigating during a run costs a second
 * callback a second, not a second receiver; sharing a listener between the
 * two services would tie their lifetimes together for nothing.
 *
 * GPS rather than fused, as for a run: guidance in the hills is where a
 * fused fix falling back to cell towers would send a hiker the wrong way.
 *
 * **In a car.** The same notification is the car's navigation notification
 * (docs/android-auto-plan.md, NF-3): ongoing, in the navigation category,
 * and extended for the car, so while another app fills the car's screen
 * its rail shows the next turn, with the arrow, and each turn pops up once
 * as it comes close. On the phone it stays silent: the channel is low
 * importance, and the turns are spoken.
 */
class NavigationService : Service() {

    private val scope = CoroutineScope(Dispatchers.Main)
    private var watching: Job? = null
    private var cues: RunCues? = null
    private var listening = false
    private var foreground = false
    private val arrows = HashMap<Pair<String, Boolean?>, android.graphics.Bitmap>()
    private fun arrow(type: String, clockwise: Boolean?) = arrows.getOrPut(type to clockwise) {
        ManeuverGlyph.bitmap(type, clockwise, CAR_ICON_PX, android.graphics.Color.WHITE)
    }

    /** What the notification last showed; a fix that changes none of it posts nothing. */
    private var shown: Any? = null
    private val headsUp = TurnHeadsUp()

    private val navigator: Navigator
        get() = (applicationContext as TracksApplication).container.navigator

    private val listener = LocationListener { l: Location ->
        navigator.onFix(
            NavigationSession.Fix(
                lng = l.longitude,
                lat = l.latitude,
                accuracyM = if (l.hasAccuracy()) l.accuracy.toDouble() else null,
                speedMps = if (l.hasSpeed()) l.speed.toDouble() else null,
            ),
        )
    }

    override fun onCreate() {
        super.onCreate()
        ensureChannel(this)
        val c = RunCues(this, guidanceFocus = true)
        cues = c
        navigator.voice = object : Navigator.Voice {
            override fun say(text: String, buzz: Boolean) = if (buzz) c.announceStep(text) else c.speak(text)
            override fun hush() = c.interrupt()
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_END) {
            navigator.end()
            finish()
            return START_NOT_STICKY
        }
        // Restarted by the system after the process died: the trip died with
        // it, and there is nothing to guide.
        if (!navigator.active || !hasLocationPermission()) {
            if (navigator.active) Log.w(TAG, "started without location permission")
            finish()
            return START_NOT_STICKY
        }
        ServiceCompat.startForeground(
            this, NOTIFICATION_ID, buildNotification(navigator.state.value),
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
                ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION
            } else {
                0
            },
        )
        foreground = true
        startListening()
        watching?.cancel()
        watching = scope.launch {
            navigator.state.collectLatest { st ->
                when {
                    st == null -> finish()
                    // Arrived: no more fixes are needed. The Map tab keeps
                    // "You have arrived" up until Done, or until the trip
                    // ends by itself (Navigator.ARRIVED_END_MS). The voice
                    // outlives the fixes long enough to say so: going at
                    // once would cut "You have arrived" off mid-word.
                    st.arrived -> {
                        stopListening()
                        notifyState(st)
                        delay(ARRIVAL_LINGER_MS)
                        finish()
                    }
                    else -> notifyState(st)
                }
            }
        }
        return START_NOT_STICKY
    }

    private fun startListening() {
        if (listening || !hasLocationPermission()) return
        val manager = getSystemService(Context.LOCATION_SERVICE) as? LocationManager ?: return
        runCatching {
            manager.requestLocationUpdates(LocationManager.GPS_PROVIDER, FIX_INTERVAL_MS, 0f, listener, mainLooper)
            listening = true
        }.onFailure { Log.w(TAG, "could not request location updates", it) }
    }

    private fun stopListening() {
        if (!listening) return
        runCatching { (getSystemService(Context.LOCATION_SERVICE) as? LocationManager)?.removeUpdates(listener) }
        listening = false
    }

    private fun finish() {
        stopListening()
        watching?.cancel()
        if (foreground) ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
        foreground = false
        stopSelf()
    }

    private fun hasLocationPermission(): Boolean =
        ContextCompat.checkSelfPermission(this, Manifest.permission.ACCESS_FINE_LOCATION) ==
            PackageManager.PERMISSION_GRANTED

    private fun notifyState(st: Navigator.State) {
        val alert = shouldAlert(st)
        val (title, text) = words(st)
        val now = listOf(title, text, alert, st.guidance?.step)
        if (now == shown) return
        shown = now
        runCatching {
            getSystemService(NotificationManager::class.java)?.notify(NOTIFICATION_ID, buildNotification(st, alert))
        }
    }

    private fun shouldAlert(st: Navigator.State): Boolean = headsUp.due(st)

    /** The next turn as the title, the time and distance left under it. */
    private fun words(st: Navigator.State?): Pair<String, String?> {
        val g = st?.guidance
        val step = g?.let { st.doc.steps.getOrNull(it.step) }
        val title = when {
            st == null -> "Directions"
            st.arrived -> if (st.destination.isNotEmpty()) "Arrived at ${st.destination}" else "Arrived"
            g?.offRoute == true && st.rerouting -> "Finding a new route"
            g?.offRoute == true -> "Off the route"
            step != null -> "${DirectionsWords.leg(g.toStepM)} · ${DirectionsWords.stepText(step, st.destination)}"
            else -> DirectionsWords.stepText(st.doc.steps.first(), st.destination)
        }
        val text = st?.let {
            val left = g?.remainingS ?: it.doc.summary.durationS
            val metres = g?.remainingM ?: it.doc.summary.distanceM
            listOf(DirectionsWords.travel(left), DirectionsWords.leg(metres)).joinToString(" · ")
        }
        return title to text
    }

    private fun buildNotification(st: Navigator.State?, alert: Boolean = false): Notification {
        val (title, text) = words(st)
        val open = PendingIntent.getActivity(
            this, 0, Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val end = PendingIntent.getService(
            this, ACTION_END.hashCode(), Intent(this, NavigationService::class.java).setAction(ACTION_END),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_menu_directions)
            .setContentTitle(title)
            .setContentText(text)
            .setContentIntent(open)
            .setOngoing(true)
            // Silent but for a turn coming up, and then only in the car: the
            // phone's channel is low importance, so it never sounds there.
            .setOnlyAlertOnce(!alert)
            .setSilent(!alert)
            // The turns are spoken; a notification that also sounded each
            // second would be noise over them.
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .setCategory(NotificationCompat.CATEGORY_NAVIGATION)
            .addAction(0, "End", end)
            .extend(carExtender(st, alert))
            .build()
    }

    /**
     * The car's version: the turn as the title and its distance under it,
     * with the turn's arrow, as Android Auto's rail lays out every
     * navigation app's. A tap opens Tracks on the car's screen, not the
     * phone's.
     */
    private fun carExtender(st: Navigator.State?, alert: Boolean): CarAppExtender {
        val g = st?.guidance
        val step = g?.let { st.doc.steps.getOrNull(it.step) }
        val (title, text) = words(st)
        val carOpen = CarPendingIntent.getCarApp(
            this, CAR_OPEN_REQUEST,
            Intent(Intent.ACTION_VIEW).setComponent(ComponentName(this, TracksCarAppService::class.java)),
            0,
        )
        return CarAppExtender.Builder()
            .setSmallIcon(R.drawable.ic_car_heading_up)
            .setContentIntent(carOpen)
            .setImportance(if (alert) NotificationManagerCompat.IMPORTANCE_HIGH else NotificationManagerCompat.IMPORTANCE_LOW)
            .apply {
                if (st != null && g != null && step != null && !st.arrived && !g.offRoute) {
                    setContentTitle(DirectionsWords.stepText(step, st.destination))
                    setContentText(DirectionsWords.leg(g.toStepM))
                    setLargeIcon(arrow(step.maneuver.type, step.maneuver.clockwise))
                } else {
                    setContentTitle(title)
                    text?.let(::setContentText)
                }
            }
            .build()
    }

    override fun onDestroy() {
        stopListening()
        scope.cancel()
        navigator.voice = null
        cues?.release()
        cues = null
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    companion object {
        private const val TAG = "TracksNav"
        private const val CHANNEL_ID = "navigation"
        private const val NOTIFICATION_ID = 4202
        const val ACTION_END = "com.tracks.app.nav.END"

        /** A fix a second: at 30 m/s, a fix every 30 m, enough to call a motorway exit. */
        const val FIX_INTERVAL_MS = 1000L
        private const val ARRIVAL_LINGER_MS = 8_000L
        private const val CAR_OPEN_REQUEST = 4203
        private const val CAR_ICON_PX = 96

        fun start(context: Context) {
            ContextCompat.startForegroundService(context, Intent(context, NavigationService::class.java))
        }

        fun ensureChannel(context: Context) {
            if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
            val manager = context.getSystemService(NotificationManager::class.java) ?: return
            if (manager.getNotificationChannel(CHANNEL_ID) != null) return
            manager.createNotificationChannel(
                NotificationChannel(CHANNEL_ID, "Navigation", NotificationManager.IMPORTANCE_LOW).apply {
                    description = "Shows the next turn while directions are being followed."
                    setShowBadge(false)
                },
            )
        }
    }
}

/**
 * Pop the next turn up in the car once, as it comes within the distance
 * where the voice gives it too. Every update would pop up every second;
 * none would leave a driver on another screen with nothing but the voice.
 * A new route starts the count again.
 */
internal class TurnHeadsUp {
    private var doc: DirectionsDoc? = null
    private var alerted: Int? = null

    fun due(st: Navigator.State): Boolean {
        val g = st.guidance ?: return false
        if (st.arrived || g.offRoute || st.rerouting) return false
        if (doc !== st.doc) {
            doc = st.doc
            alerted = null
        }
        if (g.step == alerted || g.toStepM > TurnCues.thenWithinM(st.mode)) return false
        alerted = g.step
        return true
    }
}
