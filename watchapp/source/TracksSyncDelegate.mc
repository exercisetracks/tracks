// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later

using Toybox.Communications;
using Toybox.Media;

// The two ways into a sync, and why there are two.
//
// Connect IQ has two SyncDelegate classes that its documentation presents as
// the same thing: Media.SyncDelegate, deprecated ("may be removed after
// System 9", SDK 9.2.0), and Communications.SyncDelegate, which replaces it.
// On a watch they are not the same. Hand the system a Communications delegate
// for a sync it started by itself — the one it runs while the watch charges
// on Wi-Fi — and the sync screen never moves off 0%: not when the sync
// reports progress, not when it reports that it has finished. The watch sits
// on that screen for as long as it is on the charger, with charging held back
// while it does.
//
// That was reported on Garmin's forum in January 2021 against the fēnix 6 Pro,
// fēnix 6X Pro, Forerunner 945 and others, and never answered:
// forums.garmin.com/developer/connect-iq/i/bug-reports/bug-media-communications-syncdelegate-blocks-charging
// It is also what this app did on a fēnix 6X Pro left on the charger for more
// than twelve hours in December 2026 — 0%, never 1%, though 1% is the first
// thing a sync here reports. The simulator does not have the bug: a sync it starts by itself
// completes and says so.
//
// The deprecated pair is what the charger's sync is heard through. It has a
// limit of its own, in the same report: with a Media.SyncDelegate,
// Media.startSync() opens the sync-configuration screen instead of syncing.
// So a sync the user pressed for gets the Communications delegate, any other
// gets the Media one, and each reports through its own module's notify calls.
// SubMusic, an open-source provider for Subsonic servers, makes the same
// split (getSyncDelegate in its SubMusicApp.mc: the deprecated delegate
// unless the sync was started from its menu).
//
// Both are thin. The sync itself is TracksSync, told which notify calls its
// system will hear; TracksMusicApp.getSyncDelegate picks the delegate.

//! For a sync the user pressed for: "Sync now", or a typed account checked
//! over Wi-Fi. Started with Communications.startSync, which only this kind
//! answers by syncing.
class TracksSyncDelegate extends Communications.SyncDelegate {

    private var _sync as TracksSync;

    function initialize() {
        SyncDelegate.initialize();
        _sync = new TracksSync(false);
    }

    function isSyncNeeded() {
        return _sync.isSyncNeeded();
    }

    function onStartSync() {
        _sync.onStartSync();
    }

    function onStopSync() {
        _sync.onStopSync();
    }
}

//! For a sync the system started by itself, on the charger.
class TracksChargerSyncDelegate extends Media.SyncDelegate {

    private var _sync as TracksSync;

    function initialize() {
        SyncDelegate.initialize();
        _sync = new TracksSync(true);
    }

    function isSyncNeeded() {
        return _sync.isSyncNeeded();
    }

    function onStartSync() {
        _sync.onStartSync();
    }

    function onStopSync() {
        _sync.onStopSync();
    }
}
