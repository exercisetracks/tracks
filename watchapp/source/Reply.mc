// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later

using Toybox.Lang;
using Toybox.PersistedContent;

//! A web request's response callback with the caller's own callback carried
//! along: what makeWebRequest's `:context` option is for, without the option.
//!
//! Nothing in this app passes `:context`, because a cancelled request does
//! not deliver it. Communications.cancelAllRequests() calls each pending
//! callback back on the spot, from inside the cancel, with REQUEST_CANCELLED
//! and only the two usual arguments. A callback declared to take the context
//! as a third cannot be called with two, and the app ends: "Not Enough
//! Arguments Error". The sync's watchdog cancels whatever is in flight, so a
//! sync that stalled on a list page crashed rather than reporting the stall.
//! That is the simulator (SDK 9.2.0); a watch is untested, and this way is
//! right whichever it does. Bound to one of these, the callback takes two
//! arguments however its request ends.
class Reply {

    private var _handler as Lang.Method;
    private var _callback;

    //! `handler` takes (responseCode, data, callback), as a `:context`
    //! callback would; `callback` is what it gets as the third.
    function initialize(handler as Lang.Method, callback) {
        _handler = handler;
        _callback = callback;
    }

    //! The request's callback: `new Reply(handler, callback).method(:onResponse)`.
    function onResponse(responseCode as Lang.Number, data as Null or Lang.Dictionary or Lang.String or PersistedContent.Iterator) as Void {
        _handler.invoke(responseCode, data, _callback);
    }
}
