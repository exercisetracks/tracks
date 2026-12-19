<!--
SPDX-FileCopyrightText: 2026 Hawk Fugagli
SPDX-License-Identifier: AGPL-3.0-or-later
-->

# How the phone talks to a Garmin

This is the map of the phone's watch sync: what each kind of content travels
over, which code carries it, where that code came from, and how much of it has
been checked on a watch. Read it before you add a sync path. Update the table
in the same change as the code.

## One stack, not two

The phone does **not** run two sync systems side by side, one from
Gadgetbridge and one of Tracks' own. It runs one stack in three layers:

1. **Transport, vendored from Gadgetbridge 0.93.0.** The BLE queue
   (`BtLEQueue`), the two GFDI transports (`CommunicatorV1` for older
   single-channel watches, `CommunicatorV2` plus `MlrCommunicator` for
   multi-link ones), and the GFDI message codec. Everything goes over this,
   and there is only one copy of it.
2. **Protocol handlers, mostly vendored.** Garmin itself has two
   file-transfer protocols, and Gadgetbridge implements both:
   - the legacy one, `FileTransferHandler`: a directory listing, then one file
     at a time, each acknowledged, with `CREATE_FILE` for pushes;
   - the newer one, `FileSyncServiceHandler`: a protobuf listing, with files
     deflated and sent over their own channel.

   These two are the real "two systems". Both are Garmin's, and both are
   needed (see below). The handlers for notifications, music, weather, calls
   and installed apps are also Gadgetbridge's.
3. **Tracks' own code, written from captures of Garmin's apps.**
   `ExploreSession` and `WatchLibrary` (courses and saved places, written
   with no Gadgetbridge code at all), the FIT encoders, and every routing
   decision below. These live in `GarminSupport` (a Tracks-owned replacement
   for Gadgetbridge's own, in `src/compat`), `GarminIntegration` and
   `WatchManager`.

The captures did not add a second stack. What they replaced was
*decisions*: which protocol each kind of content should use, and how the
watch expects it. Gadgetbridge had guessed many of those wrong (see
[garmin-explore-sync.md](garmin-explore-sync.md) and
[garmin-connect-sync.md](garmin-connect-sync.md)).

The long-term direction is to remove Gadgetbridge (licence). New protocol code
is written Gadgetbridge-free in `com.tracks.device.garmin`, the way
`explore/` is. Vendored files change only through recorded patches
(`mobile/device-garmin/SHIMS.md`).

## What goes where

One route per kind of content. Where a fallback exists, the watch's own
handshake picks it, never which class happens to be in use.

| Content | Route | Fallback, and what triggers it | Code | Verified |
|---|---|---|---|---|
| Recordings and health files, pulled | FileSyncService | Directory listing: a V1 (single-channel) watch, or one that never answered a file-list request. That is remembered per watch and cleared once it answers. | `GarminSupport.fetchRecordedData`, `decideSyncProtocol` | fenix 6X, both routes |
| Training calendar + its workouts, the race day among them | Legacy `CREATE_FILE` into `GARMIN/NewFiles`, one batch | none: FileSyncService does not build a calendar (measured) | `WatchManager.pushSchedule` → `GarminIntegration.pushToInbox`; the race day is the race plan's laps (`RaceDayWorkout` → `WorkoutFit.race`, the server's `_race_day_fit`) | fenix 6X for the calendar. The race-day entry is held to the server's bytes by fixtures; it has **not** been run on a watch yet. |
| Settings files (Wi-Fi uploads off, user profile) | Legacy, `GARMIN/NewFiles` | none | `stopWifiUploads`, `pushUserProfileIfDue` → `pushToInbox` | fenix 6X (sent; the watch does not confirm settings) |
| Watch apps (`.prg`) | Legacy (type 255/17 has no file-sync name) | none | `installWatchApp` / `updateWatchApp` (an update beside the old copy, docs/music.md) → `pushFile` | fenix 6X (install; update unverified) |
| Watch apps, listed and deleted (Settings › Music › Watch apps) | Installed-apps service, protobuf | none | `GarminIntegration.listInstalledApps`, `deleteInstalledApp` → `GarminSupport.deleteAppRequest`; the request's layout is vendor patch 19 | Listing on fenix 6X. Deleting **not yet on a watch**: until patch 19 the request failed to build on the phone. |
| Courses and saved places | Explore sync | FIT files over legacy (`CourseFitEncoder`, `LocationsFitEncoder`), if the handshake does not declare `EXPLORE_SYNC` | `ExploreSession`; fallback in `WatchManager.pushMapItems` | Explore on fenix 6X (which declares it, bit 69). The file fallback has **not** been run on an older watch. |
| A race's course, the week its race day is on the calendar | Explore sync, as a course in the default collection | the FIT course file (`RACE<n>.fit`), if the handshake does not declare `EXPLORE_SYNC` | `LocalRacePlans.raceCourses` → `WatchManager.refreshWatchLibrary`; fallback `pushRaceCourseFile`; the server's `_race_course_items` for the cable and the browser | **not yet on a watch**: built on the course route above, which is verified on the fenix 6X |
| Courses/places listed by the server | never pushed from the list: the phone builds its own (avoids duplicates) | none | `pushFromServer` filter | fenix 6X |
| Notifications, calls, weather, music, find-phone | GFDI messages (Gadgetbridge handlers) | none | `GarminSupport`, `GarminIntegration` | fenix 6X |
| Live heart rate, activity status, live track | Realtime service, protobuf; the live track by subscription (`subscribeLivePositions`) | none | patches 0015–0018 | not yet on a watch |

A race plan was a server-built file of its own until 2026-11, pushed over
FileSyncService from the server's upload list. Only a visit to the race
plan's page ever built it, so most races never had one, a phone with no
server never did, and the calendar's race day went out as an empty workout.
The race is now that calendar entry. It is encoded from the race plan's
laps under the race session's id and timestamp, so the schedule binds it,
and it travels in the calendar's batch on every transport: Bluetooth here,
and the cable's `schedule-bundle` and the browser's `upload-list` on the
server. A `RACE_*.fit` already on a watch is queued for deletion; only a
cable can remove it.

A workout file has no field for a course, so the race's course cannot ride
inside the race day. It goes to the watch's course list beside it instead,
for the days the race day is on the calendar (today and four days on), so
the map shows it once it is followed: on race day, start the race workout
and then the course from the navigation menu. It is derived, not stored:
the phone keys it in the watch library under a negative number, which no
track's local id can be, and Explore sync takes it off as an item the
library no longer wants once the race is past. One deleted on the watch is
not sent again. The cable and the browser rewrite it on each sync in race
week, under a negative id their course marks pass by, and leave it after
the race, since nothing records that it arrived.

Every path needs a reason in its own comment, and every fallback needs a
trigger the phone can detect. A path that is "probably needed by some watch" is
not in the table, and should not be in the code.

## The connection's lifetime

Per-connection state lives on `GarminSupport` and the handlers under it:
transfer queues, the protobuf reassembly map, the Explore session, MLR
windows. It is all discarded with the connection. When the phone and watch
disagree about a session, the cure is a **new connection**, not an in-place
repair:

- The watch starting a new GFDI session on a live link drops the link
  ([garmin-ble-protocol.md](garmin-ble-protocol.md), "A session restarted
  under a live link").
- A failed pull, and the first failed Explore session in a row, each rebuild
  the link and try once more.
- `BtLEQueue`'s action deadline and a dead dispatch thread drop the link.

`WatchLink` then reconnects. If you add per-connection state, put it where
`dispose()` throws it away. If a failure leaves the link wedged, rebuild the
link rather than adding a reset for one field.

## Rules for changing it

1. **Route by what the watch declares**: a `GarminCapability` from its
   handshake, the transport it offered, or a refusal it actually returned.
   Never route by `is GarminIntegration`. `WatchManager` holds the one cast,
   `garmin`, and uses it only for features no other vendor has.
2. **Pass the route with the call.** No process-wide mode flags that callers
   set and clear around a push. That is how `forceLegacyPush` worked until
   2026-10-20, and any push from elsewhere during that window went the forced
   way.
3. **A new route replaces the old one in the same change.** Delete the path
   it supersedes, or turn it into a fallback with a detectable trigger and add
   it to the table. The FIT course push sat unreachable for months because
   Explore was put in front of it and nothing said which watches still needed
   it.
4. **New protocol code comes from a capture, and is Gadgetbridge-free.**
   Write what the capture showed into the docs first (what was sent, what the
   watch did). Then write the code in `com.tracks.device.garmin`. Edit a
   vendored file only through a recorded patch; `VendoredLockTest` fails
   otherwise.
5. **Say what was verified.** Code that has only been written, not run on a
   watch, says so in its comment and in the table above.
