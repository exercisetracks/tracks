// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.viewmodel.compose.viewModel
import com.tracks.app.device.BluetoothPermissions
import com.tracks.app.device.CompanionDevicePicker
import com.tracks.app.device.WatchLinkPreference
import com.tracks.app.feeds.FeedPermissions
import com.tracks.app.feeds.WeatherReceiver
import com.tracks.app.ui.TracksNavHost
import com.tracks.app.ui.onboarding.OnboardingScreen
import com.tracks.app.ui.screens.FeedStatus
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.tracks.app.ui.theme.TracksTheme
import com.tracks.device.CompanionPairing
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.launch

/**
 * Hosts the Compose tree and the two things only an Activity can provide: the
 * companion-device dialog and the runtime permission prompt.
 *
 * Everything else lives under `ui/` — this file deliberately holds no layout,
 * so that the screens can be reasoned about (and eventually previewed and
 * tested) without an Activity in the picture.
 */
class MainActivity : ComponentActivity() {

    /**
     * Built here, and it has to be: `registerForActivityResult` refuses once the
     * Activity has started, so constructing this lazily — at the moment the user
     * taps "pair" — would throw. Cheap enough to hold unconditionally.
     */
    private lateinit var picker: CompanionDevicePicker
    private lateinit var permissions: BluetoothPermissions
    private lateinit var feedPermissions: FeedPermissions

    override fun onNewIntent(intent: android.content.Intent) {
        super.onNewIntent(intent)
        routeFrom(intent)
        takeFiles(intent)
    }

    /**
     * A GPX file opened with Tracks, or shared to it, from a file manager,
     * an email or another map app: read here, where the permission to read
     * it was granted, and handed to the map to import (MapScreen,
     * MapToolsViewModel.importTrack), as if picked with Import.
     *
     * Safe to accept from any app. The worst another app can do is file a
     * track or places in the library — which the import notice reports and
     * which can be deleted — since the file is only parsed, by the strict
     * reader that refuses a DOCTYPE (core gpx/Xml). Only content: links are
     * read: a file: link would have Tracks open a path of the sender's
     * choosing with Tracks' own access, its private files included. And a
     * file is read only up to [MAX_INCOMING] — a GPX of a long trail is a few
     * megabytes; a stream that never ends must not fill the phone's memory.
     */
    private fun takeFiles(intent: android.content.Intent?) {
        intent ?: return
        val uris: List<android.net.Uri> = when (intent.action) {
            android.content.Intent.ACTION_VIEW -> listOfNotNull(intent.data)
            android.content.Intent.ACTION_SEND ->
                listOfNotNull(androidx.core.content.IntentCompat.getParcelableExtra(
                    intent, android.content.Intent.EXTRA_STREAM, android.net.Uri::class.java))
            android.content.Intent.ACTION_SEND_MULTIPLE ->
                androidx.core.content.IntentCompat.getParcelableArrayListExtra(
                    intent, android.content.Intent.EXTRA_STREAM, android.net.Uri::class.java).orEmpty()
            else -> emptyList()
        }.filter { it.scheme == android.content.ContentResolver.SCHEME_CONTENT }
        if (uris.isEmpty()) return
        // Taken once: a rotation re-creates the activity with the same intent.
        intent.action = null
        val container = (application as TracksApplication).container
        lifecycleScope.launch {
            val files = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
                uris.mapNotNull { uri -> runCatching { readIncoming(uri) }.getOrNull() }
            }
            if (files.isEmpty()) return@launch
            container.incomingFiles.value = container.incomingFiles.value + files
            container.pendingRoute.value = com.tracks.app.ui.Destination.Map.route
        }
    }

    private fun readIncoming(uri: android.net.Uri): IncomingFile? {
        val name = contentResolver.query(uri, arrayOf(android.provider.OpenableColumns.DISPLAY_NAME), null, null, null)
            ?.use { c -> if (c.moveToFirst()) c.getString(0) else null }
            ?: uri.lastPathSegment?.substringAfterLast('/')
            ?: "track.gpx"
        val bytes = contentResolver.openInputStream(uri)?.use { input ->
            val out = java.io.ByteArrayOutputStream()
            val buf = ByteArray(64 * 1024)
            while (true) {
                val n = input.read(buf)
                if (n < 0) break
                if (out.size() + n > MAX_INCOMING) return null
                out.write(buf, 0, n)
            }
            out.toByteArray()
        } ?: return null
        return IncomingFile(name, bytes)
    }

    /** A notification asked for a particular page; the nav host picks it up. */
    private fun routeFrom(intent: android.content.Intent?) {
        val open = intent?.getStringExtra(EXTRA_OPEN) ?: return
        intent.removeExtra(EXTRA_OPEN)
        (application as TracksApplication).container.pendingRoute.value = open
    }

    companion object {
        /** The largest file another app may hand over (see takeFiles). */
        const val MAX_INCOMING = 64 * 1024 * 1024
        const val EXTRA_OPEN = "open"
        /** Settings, where the backup section is. */
        const val OPEN_BACKUP = "backup"
        /** The dashboard, where today's planned session is started. */
        const val OPEN_TODAY = "today"
        /**
         * Training, with the new-goal form open — where a first run lands once
         * setup is done, since a plan is what the rest of the app is built on.
         */
        const val OPEN_NEW_PLAN = "new-plan"
        /** The map, showing the route the web sent (PhoneRouteNotices). */
        const val OPEN_PHONE_ROUTE = "phone-route"
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        picker = CompanionDevicePicker(this)
        permissions = BluetoothPermissions(this)
        feedPermissions = FeedPermissions(this)
        val container = (application as TracksApplication).container
        routeFrom(intent)
        if (savedInstanceState == null) takeFiles(intent)
        setContent {
            // Collected here rather than inside the theme so a change repaints
            // the whole app, chrome included, in one recomposition.
            val themeMode by container.themeMode.collectAsStateWithLifecycle()
            val accent by container.accent.collectAsStateWithLifecycle()

            TracksTheme(mode = themeMode, accent = accent) {
                Surface(modifier = Modifier.fillMaxSize()) {
                    androidx.compose.foundation.layout.Box(Modifier.fillMaxSize()) {
                        TracksApp(container, picker, permissions, feedPermissions)
                        val locked by keyguardLocked.collectAsStateWithLifecycle()
                        if (locked) com.tracks.app.ui.workout.LockedOverlay(onUnlock = ::askToUnlock)
                    }
                }
            }
        }
        showOverLockDuringWorkouts()
    }

    /**
     * Whether this activity is showing over a locked keyguard: it then shows a
     * workout to look at but takes no input (LockedOverlay).
     */
    private val keyguardLocked = kotlinx.coroutines.flow.MutableStateFlow(false)

    private val keyguard: android.app.KeyguardManager
        get() = getSystemService(android.app.KeyguardManager::class.java)

    private fun refreshLocked() {
        keyguardLocked.value = keyguard.isKeyguardLocked && sessionRunning()
    }

    private fun sessionRunning(): Boolean =
        com.tracks.app.ui.workout.ActiveWorkout.current.value != null ||
            com.tracks.app.ui.flexibility.FlowPlayback.state.value != null

    /**
     * A workout in progress shows over the lock screen, so a glance at the
     * phone mid-run shows the current stage without unlocking it -- but only
     * when Tracks was what was in front when the screen went off, which is
     * what showWhenLocked means for an activity that is not on top. The
     * controls and everything else need the phone unlocked (LockedOverlay).
     */
    private fun showOverLockDuringWorkouts() {
        lifecycleScope.launch {
            kotlinx.coroutines.flow.combine(
                com.tracks.app.ui.workout.ActiveWorkout.current,
                com.tracks.app.ui.flexibility.FlowPlayback.state,
            ) { guided, flow -> guided != null || flow != null }
                .collect { active ->
                    if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.O_MR1) {
                        setShowWhenLocked(active)
                    } else {
                        @Suppress("DEPRECATION")
                        if (active) window.addFlags(android.view.WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED)
                        else window.clearFlags(android.view.WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED)
                    }
                    refreshLocked()
                }
        }
        val screenEvents = object : android.content.BroadcastReceiver() {
            override fun onReceive(context: android.content.Context?, intent: android.content.Intent?) = refreshLocked()
        }
        val filter = android.content.IntentFilter().apply {
            addAction(android.content.Intent.ACTION_USER_PRESENT)
            addAction(android.content.Intent.ACTION_SCREEN_ON)
            addAction(android.content.Intent.ACTION_SCREEN_OFF)
        }
        androidx.core.content.ContextCompat.registerReceiver(
            this, screenEvents, filter, androidx.core.content.ContextCompat.RECEIVER_NOT_EXPORTED,
        )
        lifecycle.addObserver(object : androidx.lifecycle.DefaultLifecycleObserver {
            override fun onResume(owner: androidx.lifecycle.LifecycleOwner) = refreshLocked()
            override fun onDestroy(owner: androidx.lifecycle.LifecycleOwner) {
                runCatching { unregisterReceiver(screenEvents) }
            }
        })
    }

    private fun askToUnlock() {
        if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.O) {
            keyguard.requestDismissKeyguard(this, object : android.app.KeyguardManager.KeyguardDismissCallback() {
                override fun onDismissSucceeded() = refreshLocked()
            })
        }
    }

    /**
     * Bring the watch link up from here, not from `Application.onCreate`.
     *
     * That was where it started, and Android refused it every time:
     *
     * ```
     * ForegroundServiceStartNotAllowedException: startForegroundService() not
     * allowed: service com.tracks.app/.WatchLinkService
     * ```
     *
     * `Application.onCreate` runs before any Activity exists, so the process is
     * still cached (`uidState: CEM`) and the start counts as a background one,
     * which Android 12+ forbids. The companion exemption does not cover it
     * either — that applies to an app with an *active* association acting on the
     * device, not to a process that has only just begun to exist.
     *
     * `onStart` is unambiguously foreground, where the start is always allowed.
     * The restriction is on *starting* a foreground service, not on one
     * continuing to run, so the link survives the app being backgrounded
     * afterwards — which is the whole point of it.
     *
     * The other route in is [WatchSyncService], which starts the link when a
     * scheduled sync finishes. That covers the case this cannot: a phone
     * rebooted and never opened.
     */
    override fun onStart() {
        super.onStart()
        WatchLinkPreference.start(this)
        (application as TracksApplication).container.smartWatchSync.appVisible(true)
        (application as TracksApplication).container.liveSync.appVisible(true)
    }

    override fun onStop() {
        (application as TracksApplication).container.smartWatchSync.appVisible(false)
        (application as TracksApplication).container.liveSync.appVisible(false)
        super.onStop()
    }

    /**
     * Back in the foreground: the phone may have crossed a time zone while the
     * process was gone, when no broadcast could reach it (TimezoneSync), and
     * may be somewhere else — the one moment Android lets this app read where
     * it is, since it asks for no background location (WeatherLocationSync).
     */
    override fun onResume() {
        super.onResume()
        val container = (application as TracksApplication).container
        container.syncTimezoneSoon()
        container.syncWeatherLocationSoon()
    }
}

@Composable
private fun TracksApp(
    container: AppContainer,
    picker: CompanionPairing.DevicePicker,
    permissions: BluetoothPermissions,
    feedPermissions: FeedPermissions,
) {
    val vm: MainViewModel = viewModel(
        factory = object : ViewModelProvider.Factory {
            @Suppress("UNCHECKED_CAST")
            override fun <T : ViewModel> create(modelClass: Class<T>): T =
                MainViewModel(container) as T
        },
    )
    val scope = rememberCoroutineScope()
    val context = LocalContext.current

    // Three states, not two: null means "not yet known". Rendering the nav host
    // while the answer is outstanding would flash the main UI at a first-run
    // user for a frame before replacing it with the wizard, and rendering the
    // wizard would do the same to everyone else — worse, since a stray tap
    // during that frame lands on a text field. A blank frame is the only
    // honest thing to show while a disk read is in flight.
    var onboarded by remember { mutableStateOf<Boolean?>(null) }
    LaunchedEffect(Unit) { onboarded = container.onboardingComplete() }

    when (onboarded) {
        null -> return
        false -> {
            OnboardingScreen(
                vm = vm,
                container = container,
                bluetooth = permissions,
                feeds = feedPermissions,
                onPair = { scope.launch { if (permissions.ensure()) vm.pairWatch(picker) } },
                onHasDevice = container::setHasDevice,
                onFinished = {
                    container.completeOnboarding()
                    // Straight on to making a plan: a new user's dashboard is
                    // empty, and the plan is what fills it — today's workout
                    // is how the phone records an activity at all.
                    container.pendingRoute.value = MainActivity.OPEN_NEW_PLAN
                    onboarded = true
                },
            )
            // The first sign-in happens in here, so the refusal has to be
            // visible here too — see AccountConflictDialog.
            com.tracks.app.ui.AccountConflictDialog(vm)
            return
        }
        else -> Unit
    }

    // Recomputed whenever the app returns to the foreground: all three of
    // these are changed *outside* Tracks — in system settings, or in Breezy —
    // so the only reliable moment to re-read them is on resume. Without this
    // the user grants notification access, comes back, and Settings still
    // says it is off.
    val lifecycleOwner = LocalLifecycleOwner.current
    var feedsNonce by remember { mutableIntStateOf(0) }
    DisposableEffect(lifecycleOwner) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_RESUME) feedsNonce++
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose { lifecycleOwner.lifecycle.removeObserver(observer) }
    }

    val feeds = remember(feedsNonce) {
        buildFeedStatuses(context, feedPermissions, scope)
    }

    TracksNavHost(
        vm = vm,
        container = container,
        feeds = feeds,
        // The permission prompt has to precede both actions, not just pairing:
        // a phone that was granted the permission, then had it revoked in
        // Settings, still has a stored association — so "Sync" is reachable
        // with no permission at all.
        onPair = { scope.launch { if (permissions.ensure()) vm.pairWatch(picker) } },
        onSync = { scope.launch { if (permissions.ensure()) vm.syncWatch() } },
    )
}

/**
 * The three phone feeds, and what is stopping each one.
 *
 * All three shipped wired and silent — see [FeedPermissions] for how that
 * happened. The point of listing them here is that a feed which is merely
 * ungranted is indistinguishable from one that is broken, and only one of
 * those is the user's to fix.
 */
private fun buildFeedStatuses(
    context: android.content.Context,
    feedPermissions: FeedPermissions,
    scope: kotlinx.coroutines.CoroutineScope,
): List<FeedStatus> {
    val notificationsOn = FeedPermissions.notificationAccessGranted(context)
    val weather = com.tracks.app.feeds.WeatherSources.let { sources ->
        sources.status(sources.installed(context), sources.history(context), System.currentTimeMillis()) {
            android.text.format.DateFormat.getTimeFormat(context).format(java.util.Date(it))
        }
    }

    return listOf(
        FeedStatus(
            name = "Notifications",
            description = if (notificationsOn) {
                "Phone notifications are relayed to your watch."
            } else {
                "Off. Tracks needs notification access — find Tracks in the " +
                    "list Android opens and turn it on."
            },
            enabled = notificationsOn,
            actionLabel = "Grant notification access",
            onAction = { context.startActivity(FeedPermissions.notificationAccessIntent()) },
        ),
        FeedStatus(
            name = "Calendar",
            description = if (feedPermissions.calendarGranted) {
                "Your agenda is available when the watch asks for it."
            } else {
                "Off. Only event title, time, and location ever leave the phone."
            },
            enabled = feedPermissions.calendarGranted,
            actionLabel = "Allow calendar access",
            onAction = { scope.launch { feedPermissions.ensureCalendar() } },
        ),
        FeedStatus(
            name = "Weather",
            // From what actually arrived, persisted across restarts — not from
            // the in-memory forecast, which every process restart cleared.
            description = weather.text,
            enabled = weather.ok,
            actionLabel = weather.provider?.let { "Open ${it.name}" } ?: "Get Breezy Weather",
            onAction = {
                val provider = weather.provider
                if (provider != null) {
                    com.tracks.app.feeds.WeatherSources.open(context, provider)
                } else {
                    com.tracks.app.feeds.WeatherSources.openLink(
                        context, com.tracks.app.feeds.WeatherSources.PROVIDERS.first().downloads.first().second,
                    )
                }
            },
        ),
    )
}
