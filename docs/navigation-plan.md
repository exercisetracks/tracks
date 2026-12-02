<!--
SPDX-FileCopyrightText: 2026 Hawk Fugagli
SPDX-License-Identifier: AGPL-3.0-or-later
-->

# Navigation

> **Proposal, 2026-12-02 — not built, awaiting the maintainer's review.**
>
> This covers turn-by-turn navigation on the phone and directions on the web, in four modes: car, bike, walking, and overland. Overland strongly prefers dirt roads. The decisions the maintainer has to make are listed at the end. Nothing here is fixed until they are made.

## What a user gets

- **Directions, from anywhere a place is opened.**
  - Each place card has a **Directions** button. This covers a search result, a pin, a tapped point and a saved place.
  - On the phone, a long-press on the map offers **Directions to here**.
  - The route starts from the user's location on the phone, and from a chosen place on the web. Stops can be added between the two ends.
- **Four modes, chosen with one row of chips:** Car, Bike, Walk and Overland. Each chip shows that mode's time once it has been computed. The last mode used is remembered.
- **A route preview:**
  - the line on the map, with its time, distance and climb;
  - a list of the turns;
  - a height profile, drawn with the same chart as tracks.
- **On the phone, Start opens navigation:**
  - a banner with the next turn and the distance to it;
  - the time and distance remaining, and the arrival time;
  - the map following the user, heading up;
  - spoken turns;
  - a new route when the user leaves this one;
  - an arrival message.
  
  Navigation keeps going with the screen off, as a run does, and the next turn is shown in its notification.
- **On the web, directions are for planning.** The preview can be saved as a track, which reaches the watch as a course the same way every track does, or opened on the phone. The web has no live guidance, because a desktop has no position worth following.
- **Without a connection, the phone navigates on its own** inside its downloaded areas. It uses the same engine and the same profiles as the server (see below).

### Not in the first version

- **No live traffic, and no traffic-aware arrival times.** Tracks has no traffic source, and buying one is not in keeping with the project.
- **No lane guidance and no public transport.**
- **Arrival times come from the profiles' own speed models.** For a car, that is the road class and the speed limit. They will be optimistic in towns.

## The engine: BRouter, with four profiles

BRouter is already in the stack.
- **On the server**, it runs in the `brouter` container.
- **On the phone**, it is vendored as `:routing-brouter` and run by `OfflineRouter`.
- **Both run the same version, 1.7.10.** A route planned in a valley and the same route planned at home therefore agree. That property is the reason to keep BRouter rather than add a second engine.

| Mode | Profile | Where it comes from |
|---|---|---|
| Car | `car-fast.brf` | BRouter's release |
| Bike | `trekking.brf` | BRouter's release. Already the profile used for snapping. |
| Walk | `tracks-walk.brf` | Tracks' own profile, based on `hiking-mountain.brf`. Difficult alpine paths are left out by default (`sac_scale` above T3). |
| Overland | `tracks-overland.brf` | Tracks' own profile (below) |

**Every profile is the same file on both ends.**
- The server's image copies them into `/opt/brouter/profiles`.
- `brouter_downloader.OFFLINE_PROFILES` gives them to the phone with each area's routing data.
- Each profile is a few KB. Because `routingVersion` was added to the area record on 2026-12-02, adding profiles is a version bump, and every saved area fetches them once.

**Tracks' own profiles live in `brouter/profiles/`, in the repo.**
- They are tested the same way on both ends. Fixed origin/destination pairs over a fixture rd5 are routed by the server's BRouter and by the phone's, and the resulting lines are compared with goldens in `spec/navigation/`.
- The fixture's ground is invented or public. None of the maintainer's areas are used.

### Overland

The design goal: given the choice, take the dirt.

- **Cost by surface and track grade:**
  - unpaved (`surface` gravel, dirt, ground, compacted; `tracktype` grade2–grade4) costs 1.0 per metre;
  - minor paved roads cost about 3.0;
  - primary roads cost about 6.0;
  - motorways are avoided, with a large penalty rather than a ban, so that a route still exists where no other way does.
  
  The ratios are the dial that sets "strongly". They are a decision listed at the end.
- **It obeys access.**
  - It leaves out roads whose `access` or `motor_vehicle` is `no` or `private`.
  - It leaves out ways whose `highway` is path, footway or bridleway.
  - It leaves out `tracktype` grade5 unless 4×4 tracks are allowed.
  - BRouter's data carries all of these tags.
- **`4wd_only=yes` and rough `smoothness`** (`very_bad` and worse) are allowed only when the user turns on **4×4 tracks**. This is a toggle beside the mode, off by default.
- **Fords are penalised, not banned.**

## One contract, two producers

**A new server endpoint, `POST /maps/route/directions`.**
- It takes `{stops: [[lng,lat]…], mode, options}`.
- It answers with:
  - `geometry` (a LineString with elevation);
  - `summary` (distance, time, ascent, descent);
  - `steps`.
  
  A step is `{at: index into geometry, kind: left|right|slight-left|…|roundabout|arrive, exit?, distance_to_next, road: {class, surface, name?}}`.
- **Steps are built from BRouter's voice hints** (`turnInstructionMode`), together with the way tags it reports along the route.
- **The phone builds the same document from its own BRouter** when the server cannot be reached. `/route/snap` and `OfflineRouter.snap` already share a document in the same way.
- **The step builder exists twice, once in Python and once in Kotlin**, because the phone has to build steps with no server. The two are held together by golden fixtures in `spec/navigation/`, which both suites run, as `spec/merged-tiles/` does for tiles.

**Long routes are the risk.** BRouter is a bike and hiking router that also routes cars. It is not built for continental car trips.
- **Memory.** The server's BRouter has `-Xmx256M`, which is fine for trails but tight for a few hundred kilometres of car route.
- **Disk.** Every 5° rd5 cell a route crosses is downloaded first, at up to about 200 MB each.
- **Stage 1 measures before building.** It measures time and memory for 50, 200 and 500 km car routes on a 4 GB server, and the cap comes from that. A route over the cap is refused with a message that says why.

## Street names

**BRouter's data has no road names**, as `lookups.dat` shows: no `name` and no `ref`. So "turn left onto Elm Street" cannot come from the router.

**The basemap tiles do carry names**, and both ends already hold them:
- the server has the masters;
- the phone has its packs.

**The proposal: name a step from the tiles.**
- Read the z14 tile under the step. Take the named road line nearest the step's next 30 m of route, and accept it only if its bearing agrees.
- The server reads the masters. The phone reads its packs, using a small MVT reader, which it does not have today.
- Both are held to the same golden fixtures.

**Until names exist, a step is spoken by its road's kind:**
- "In 300 metres, turn left onto the gravel road";
- "Continue on the highway".

  For overland and bike, the road's kind is arguably the more useful thing to say. Names can follow in their own stage.

## The phone

- **Navigation runs in a foreground service**, `NavigationService`, with `foregroundServiceType="location"` like `RunService`.
  - It asks for 1 Hz high-accuracy locations, which is the battery cost of navigating, and stops asking on arrival or when navigation is ended.
  - Recording an activity and navigating can run together. Starting navigation from an activity in progress does not start a second GPS request; it shares the run's.
- **Spoken turns follow `RunCues`.**
  - They use the Android voice and the units setting, and fail quietly.
  - There are three cues per step, scaled by speed:
    - early: 2 km for a car, 500 m on foot;
    - near: 300 m for a car, 50 m on foot;
    - at the turn.
  - A buzz accompanies each cue, as a run's cues do.
- **Leaving the route:**
  - The user is off route when more than 40 m from the line for three fixes in a row. That margin rises with speed and with GPS accuracy.
  - A new route is then asked for from the current position: from the server if it answers within 3 s, otherwise from the phone's own BRouter when the area is downloaded.
  - New routes come no more than once every 10 s.
- **Status goes through the one pill, `StatusBoard`.** For example, "No route from here offline".
- **The map is the existing Map tab, in a navigation state.** It is not a new screen.
  - The banner sits at the top and the summary sits at the bottom.
  - Follow-with-heading is already built, and so is the 2026-12-02 still-phone fix.

## The web

- **A directions panel** on the map page, in the place of the place card:
  - a stop list with search on each stop;
  - the mode chips, from the kit (`chip`);
  - the summary, the turn list and the height profile.
- **Hovering a turn** highlights where it is on the line (`useMapCursor`).
- **Save as track** stores the route through the existing items API.
- **Open on phone** puts the route in the user's synced state, where the phone's Map tab offers to start it. This uses the existing sync, not a push channel.

## The watch (later)

- A saved route is already a course on the watch.
- Adding FIT **course points** from the steps would give the watch's own turn prompts. The course encoder already writes course files, so this is a small addition in its own stage.

## Stages

1. **Measure, then the contract.**
   - Car route time and memory on a 4 GB server, which sets the length cap.
   - `POST /maps/route/directions` with the four profiles.
   - The step builder in Python, with goldens.
2. **Web directions:** the panel, the modes, the turn list, and Save as track.
3. **The phone preview:** the same panel, the step builder in Kotlin against the same goldens, offline routing with the new profiles, and the profiles added to each area's routing data.
4. **Phone navigation:** the service, the banner, spoken turns, leaving the route, and arrival.
5. **Street names** from tiles, on both ends.
6. **Watch course points.**

Each stage ships working on its own. Stages 2 and 3 are useful with no live guidance at all.

## Decisions for the maintainer

1. **Length cap for car routes.** Stage 1 measures it. Is refusing long car trips acceptable, given that Tracks is not trying to replace a car's navigation for interstate driving? The alternative, a dedicated car router such as OSRM or Valhalla, needs several GB of memory and its own data for a single state, which a 4 GB server cannot spare.
2. **How strongly overland prefers dirt:**
   - the cost ratios above, unpaved 1 : minor paved 3 : primary 6;
   - whether 4×4-only tracks are a toggle (proposed) or always allowed.
3. **Names in the first release, or later?** Proposed: later. Steps are spoken by road kind until stage 5.
4. **Walking:** should difficult alpine paths be left out by default (sac_scale above T3, proposed), or follow the user's own setting?
5. **The web stays planning-only**, with no live guidance in a browser.

## Verification

- **Goldens.** The routes and steps in `spec/navigation/`, run by the backend and the phone suites.
- **On the device.** An offline route and a re-route with flight mode on, inside a downloaded area. Spoken turns heard with the screen off. Battery measured over 30 minutes of navigating, compared with recording a run.
- **Overland.** On a fixture with a paved road and a parallel graded dirt road, the route takes the dirt unless it is more than about 3× longer.
