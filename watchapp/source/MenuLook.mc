// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later

using Toybox.Lang;
using Toybox.Time;
using Toybox.WatchUi;

//! What the Play and Download menus share in how they look: a row's icon,
//! and the short sublabels that fit beside one.
//!
//! Beside a 32 px icon a sublabel fits about ten characters on the fenix 6
//! before the round edge cuts it, so everything here is short on purpose.
module MenuLook {

    function icon(id) {
        return new MenuIcon(id);
    }

    //! A downloaded list's icon: the built-ins have their own, every server
    //! playlist shares one.
    function listIcon(id) {
        if (TracksLibrary.RECENT.equals(id)) {
            return icon(Rez.Drawables.MenuClock);
        } else if (TracksLibrary.STARRED.equals(id)) {
            return icon(Rez.Drawables.MenuHeart);
        }
        return icon(Rez.Drawables.MenuList);
    }

    //! What a built-in list is, for its row while it is not ticked (when it
    //! is, the row counts what is on the watch). A server can have its own
    //! playlist called "Recently played", and without this the two rows read
    //! the same; null for anything that is not a built-in.
    function builtinNote(id) {
        if (TracksLibrary.RECENT.equals(id)) {
            return WatchUi.loadResource(Rez.Strings.RecentNote);
        } else if (TracksLibrary.STARRED.equals(id)) {
            return WatchUi.loadResource(Rez.Strings.StarredNote);
        }
        return null;
    }

    //! "5m ago": how long since the last sync that finished. A failed
    //! one does not count, which is the point: it is how a watch that has
    //! been quietly failing to sync shows it.
    function lastSynced() {
        var at = TracksLibrary.lastSync();
        if (at == null) {
            return WatchUi.loadResource(Rez.Strings.NotSyncedYet);
        }
        // A clock set back after a sync would make this negative.
        var age = Time.now().value() - at;
        if (age < 0) {
            age = 0;
        }
        var span;
        if (age < 3600) {
            // "0m ago" reads as a fault; a sync that just ended is a minute old.
            span = Lang.format(WatchUi.loadResource(Rez.Strings.AgoMinutes), [age < 60 ? 1 : age / 60]);
        } else if (age < 2 * 86400) {
            span = Lang.format(WatchUi.loadResource(Rez.Strings.AgoHours), [age / 3600]);
        } else {
            span = Lang.format(WatchUi.loadResource(Rez.Strings.AgoDays), [age / 86400]);
        }
        return Lang.format(WatchUi.loadResource(Rez.Strings.SyncedAgo), [span]);
    }
}

//! A menu row's icon. It has to be a Drawable: handed the bitmap itself, as
//! IconMenuItem's documentation allows, the fenix 6's Menu2 drew nothing and
//! the app died on the next redraw with "Failed invoking <symbol>" and no
//! frames (seen in the simulator, 2026-12). The menu gives the drawable a dc
//! the size of the icon's slot and leaves placement to it, so it centres
//! itself in whatever it is given.
class MenuIcon extends WatchUi.Drawable {

    private var _bitmap;

    function initialize(id) {
        Drawable.initialize({});
        _bitmap = WatchUi.loadResource(id);
    }

    function draw(dc) {
        dc.drawBitmap(
            (dc.getWidth() - _bitmap.getWidth()) / 2,
            (dc.getHeight() - _bitmap.getHeight()) / 2,
            _bitmap
        );
    }
}
