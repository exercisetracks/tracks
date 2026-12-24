# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Server version and the API contract version clients negotiate against.

Two separate numbers, deliberately:

`SERVER_VERSION` is the human-facing release string. It changes whenever
anything ships and carries no promises.

`API_VERSION` is the machine-facing contract, and it only moves when the
REST surface changes in a way a client can observe. `MIN_CLIENT_API_VERSION`
is the oldest contract this server still answers correctly — a client
declaring less than that should be told to update rather than allowed to
fail one endpoint at a time.

This matters because of how the mobile app is distributed. The web frontend
is served by the same deployment as the backend, so the two can never
disagree. An installed Android app can be arbitrarily older or newer than
the server it points at, and once it ships through a store the update timing
isn't ours to control. `GET /capabilities` is how the two sides find that
out before anything breaks.

Bump `API_VERSION` when you add, remove, or change the shape of an endpoint.
Bump `MIN_CLIENT_API_VERSION` only when you remove something old clients
depend on — that's a deliberate act of dropping support, not a side effect.
"""

SERVER_VERSION = "1.11.0-experimental.6"

# 2: /sync/push + /sync/pull replace /sync/delta and the old offline write
# paths outright (docs/offline-first.md: no backwards compatibility), so a
# client built against 1 is told to update rather than half-working.
#
# Not moved for 1.5.0's collections (waypoints gain folder_uid, folders report
# place_count): both are additive, and a phone's CLIENT_API_VERSION must equal
# this, so a bump would have every 1.5.0 phone refuse every older server as
# "too old". Against an older server a place's collection is simply refused
# as an unknown field and the rest of the row syncs.
#
# Nor for 1.7.0's map packs (/maps/packs/*) and the queued region status:
# additive too. A 1.7.0 phone against an older server finds no manifest and
# saves no packs; nothing else changes.
#
# Nor for 1.8.3's /sprite/version: only the web map asks for it, and the web
# map is served by the server it asks.
#
# Nor for the activity list's `hidden` filter and field: the phone lists from
# its own replica, and the web is served by the server it asks.
#
# Nor for 1.9.0's race plans: the new race_plan and fuel_product sync fields
# (potassium, the homemade mix, triathlon leg courses and transitions, the
# climb target) are additive — an older server refuses each as an unknown
# field and keeps the rest of the row — and the dropped fueling_plan was
# never written by a phone. The race-plan REST changes (?leg=, new response
# fields) are read by the web alone; the phone plans races from its replica.
#
# Nor for 1.9.2's race-plan intensity: one more additive race_plan field,
# refused by an older server as unknown, and a response field the web reads.
#
# Nor for the race day on the watch: /device-sync/upload-list stops offering
# `race_plan` files, because the race now rides the training calendar as its
# race-day workout, which every client encodes itself. An older phone simply
# finds no race file to push (it never had one without a server); the cable
# and the browser read the race day from the calendar as before. The race
# plan's new `projection` response field is read by the web alone.
#
# Nor for the race's course beside it, or the wider race intensity
# (0.80–1.20): the course rides the upload lists as one more course item,
# under a negative id that no track mark matches, and the phone builds its
# own; an older server takes a synced intensity past its 0.90–1.10 and
# plans it at the end of its own range, as it clamps any value.
#
# Nor for 1.10.0 dropping `publiclands` from /tiles/version: only the web map
# reads that endpoint, and it is served by the server it asks.
#
# Nor for dropping /api/maps/trail-logos (1.10.0-experimental.4): trail
# emblems moved into the sprite. An earlier phone asking for the manifest
# gets a 404 and keeps its plain shields; nothing else depends on it.
#
# Nor for the map's sign-in, the admin's maps and the docs going dark: no
# endpoint changed shape. Tiles, glyphs, the icon sheet and the style need a
# sign-in now, which a phone from before never sends with its map requests:
# against such a server its map is blank wherever no pack on it holds the
# ground, until it is updated. Raising MIN_CLIENT_API_VERSION would tell it
# so, but by locking it out of everything, sync included, for a map that
# updating brings back. A member's map switch and new map areas are refused
# (403), and `maps_on` is additive: a newer phone reads its absence as an
# older server's rule, each account's own switch. /auth/check is Caddy's
# alone, and no client read /openapi.json (the phone's contract test reads
# spec/openapi.json).
#
# Nor for search packs: the manifest offers them only to a phone that says
# which layout it reads (`search=<format>`), so an older phone's manifests
# are as they were, and /maps/poi/offline, which it still reads, stays. A
# newer phone against an older server is offered none: it has its maps,
# and searches offline only once that server is updated.
#
# Nor for /maps/import (the whole-file GPX import): only the web calls it,
# served by the server it asks; the phone reads GPX itself. The notes it
# files ride the notes fields tracks and places already synced.
#
# Nor for the swim speed in /users/me/settings (css_mode, css_manual,
# css_auto): additive fields the web reads; the phone syncs them already.
API_VERSION = 2
MIN_CLIENT_API_VERSION = 2
