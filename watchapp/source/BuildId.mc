// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later

//! Which build of the app this is, so the phone can tell an old copy on the
//! watch from the one it carries and send the new one (WatchManager,
//! MusicAppUpdates on the phone).
//!
//! The version the watch lists for an installed app is the Connect IQ
//! Store's, and this app never goes through the Store, so the app says it
//! itself: it is sent with every request for the phone's settings
//! (TracksPairing), which happen whenever the app opens and before each sync.
//!
//! This file holds the answer for a build that has none: null, which the
//! phone reads as "older than it knows". build.sh replaces it, in the copy it
//! compiles from and never here, with a hash of the app's source -- so two
//! builds of the same source agree, and any change to it is a new build. It is
//! the same hash the phone's bundle records (watchapp/devices.py bundle).
using Toybox.Lang;

module TracksConfig {
    function buildId() as Lang.String or Null {
        return null;
    }
}
