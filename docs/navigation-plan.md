<!--
SPDX-FileCopyrightText: 2026 Hawk Fugagli
SPDX-License-Identifier: AGPL-3.0-or-later
-->

# Navigation

> **Plan, revised 2026-12-02 after the maintainer's review. Not built.**
>
> This covers turn-by-turn navigation on the phone and directions on the web, in five modes: car, cycling, mountain bike, hiking and overland. The maintainer's decisions are recorded first. The questions still open are at the end.

## What the maintainer decided

- **Five modes:** Car, Cycling, MTB, Hiking and Overland.
  - Cycling and MTB replace the single bike mode. `trekking` is a touring compromise and is right for neither.
  - MTB prefers singletrack, and only singletrack that bikes are allowed on.
  - The walking mode is **Hiking**. It does not leave out difficult alpine paths.
- **No length limit, for car or any other mode.** Long car trips must work. How they are routed is settled by measurement in stage 1 (see [Long trips](#long-trips)).
- **Overland strongly prefers dirt, but never refuses a route because it is paved.** When the only way from A to B is a paved road, it takes it. Surface only changes the cost, never whether a road can be used.
- **Street names are in the first release**, not a later stage.
- **Corner search:** "Intersection of High St and Monroe Ave" finds that corner and opens it on the map.
- **Turn-by-turn is the core of the work.** An Android Auto app for the maps will follow (the maintainer mentioned AARE/Gearslip), so guidance must not be tied to the phone's own screens.
- **The web is for planning only.** Both the web and the phone show the expected travel time for every route.
- **Spoken turns, re-routing and arrival are kept as first proposed.**

## What a user gets

- **Directions from anywhere a place is opened.**
  - Each place card has a **Directions** button. This covers a search result, a pin, a tapped point, a corner and a saved place.
  - On the phone, a long-press on the map offers **Directions to here**.
  - The route starts from the user's location on the phone, and from a chosen place on the web. Stops can be added between the two ends.
- **One row of chips: Car, Cycling, MTB, Hiking and Overland.**
  - Each chip shows its **expected time** once it has been computed, so the modes can be compared at a glance.
  - The last mode used is remembered.
- **A route preview:**
  - the line on the map, with its expected time, distance and climb, and the arrival time;
  - the turn list, with road and trail names;
  - a height profile.
- **On the phone, Start opens navigation:**
  - a banner with the next turn, the road it turns onto and the distance;
  - the time remaining and the arrival time, recomputed as the user goes;
  - the map following the user, heading up;
  - spoken turns, with the road's name;
  - a new route when the user leaves this one;
  - an arrival message.
  
  It keeps going with the screen off, and the next turn is shown in the notification.
- **On the web, directions are for planning.** Save as track (which reaches the watch as a course), or Open on phone.
- **Saved tracks show an expected time too, for the mode chosen.** That is the same number a planned route shows.
- **Offline, the phone routes on its own** inside its downloaded areas. A route planned online is kept on the phone and keeps guiding through areas with no signal.

### Not in the first version

- **No live traffic.** Arrival times come from the speed models below, with no traffic data.
- **No lane guidance and no public transport.**

## Modes and profiles

All five modes are BRouter profiles. The same profile file is used by the server's BRouter and by the phone's (`:routing-brouter`), so a route planned offline and online agree.

**Tracks' own profiles:**
- They live in `brouter/profiles/` in the repo, are copied into the server's image, and go to the phone with each area's routing data (`brouter_downloader.OFFLINE_PROFILES`).
- Adding or changing one bumps `PackStore.ROUTING_VERSION`, so every saved area fetches it once. That mechanism was added on 2026-12-02 for the gazetteer.

| Mode | Profile | Character |
|---|---|---|
| Car | `car-fast.brf` (release) | The fastest legal road route. |
| Cycling | `tracks-cycling.brf`, from `trekking` | Prefers paved roads, cycleways and bike lanes. Avoids busy roads with no room for a bike, using BRouter's `estimated_traffic_class`. |
| MTB | `tracks-mtb.brf`, from the release's `mtb.brf` | Prefers singletrack, then doubletrack, then quiet roads to link them. Bikes only where they are allowed (below). |
| Hiking | `tracks-hiking.brf`, from `hiking-mountain` | All trails, whatever the `sac_scale`. Difficulty costs more but is never forbidden. |
| Overland | `tracks-overland.brf`, from `car-vario` | Strongly prefers dirt (below). |

### MTB: singletrack where bikes are allowed

- **Singletrack is preferred.** That is `highway=path` (and `track` grade 3–5) with an unpaved surface, or any `mtb:scale`, or a route that is part of an MTB route relation.
- **Never on a way that excludes bikes:**
  - `bicycle=no`;
  - `bicycle=dismount`;
  - `highway=footway` or `steps`, unless `bicycle=yes` or `designated`.
  
  BRouter's data carries these tags.
- **US designated wilderness is closed to bikes by law, and OSM rarely says so trail by trail.** Tracks already holds wilderness boundaries in its public-lands parcels. An MTB route passes them to BRouter as no-go polygons:
  - on the server, from the parcel files;
  - on the phone, from the public-lands packs.
  
  National park trails are treated the same way unless the trail itself allows bikes (`bicycle=yes` or `designated`).

### Overland: strongly dirt, never stuck

- **Costs per metre:**
  - unpaved (`surface` gravel, dirt, ground or compacted; `tracktype` grade2–4) costs 1.0;
  - minor paved roads cost about 3.0;
  - primary roads cost about 6.0;
  - motorways cost about 10.0.
  
  These are tuned against fixtures in stage 1.
- **Nothing is excluded for being paved**, so a route always exists where a car route does.
- **Only access excludes a way:**
  - `access` or `motor_vehicle` of `no` or `private`;
  - path, footway and bridleway.
- **`4wd_only=yes`, `tracktype=grade5` and rough `smoothness`** are used only with the **4×4 tracks** toggle beside the mode, which is off by default.
- **Fords cost more, but are allowed.**

## Expected travel time

Every route shows an expected time, on the web and the phone. Each mode answers it from the best source it has:

- **Car and Overland:** BRouter's own kinematic model. It uses road class, speed limits, curves and stops, and is reported as the route's `total-time`.
- **Cycling, MTB and Hiking:** the user's own pace when they have one. Tracks already models pace by grade for race plans, using per-sport pace curves from the user's activities. A route's time is its distance priced grade by grade on that curve, as a race plan prices a course.
  - With too little history for the sport, it falls back to BRouter's estimate, and says so.
  - Hiking falls back to a Tobler/Naismith-style estimate, since BRouter's foot timing is crude.
- **During navigation**, the remaining time is recomputed from the same model and the user's speed over the last few minutes.

The pace-curve pricing exists on both the server and the phone (from the race plan work). It needs a function that prices a line rather than a race course, not a new model.

## Long trips

**No cap is allowed, so the engine has to be shown to manage a country-length car route on the server Tracks targets: 4 GB of memory.**

**What BRouter already does for this:**
- It routes cars over the same rd5 data.
- The server fetches the rd5 cells along a route on demand (`ensure_segments`).
- It is not a hierarchical router, so its search grows with distance.
- The server's BRouter has `-Xmx256M` today, which is far too small for long car trips.

**Stage 1 measures it, before anything else is built.** On a 4 GB server, with routes kept clear of the maintainer's own areas:
- car routes of 200, 500, 1,000 and 2,500 km;
- the time, the peak memory at a raised `-Xmx`, and the disk the rd5 cells take.

**The decision rule:**
- **If BRouter routes 2,500 km in under about 20 s within about 1.5 GB, car stays on BRouter.** Everything stays one engine.
- **Otherwise, car (and only car) gets a hierarchical router.** The candidates are:
  - **Valhalla:** tiled, built for small memory at query time, with names and maneuvers built in;
  - **a stitched route:** BRouter for the first and last stretch, plus a motorway/trunk backbone for the middle.

  Each has a real cost. Valhalla needs its own road graph for the whole country, built and stored on the server, which is several GB of disk and a heavy one-off build. The stitched route needs careful joins. Stage 1 ends with the measurements and one recommendation, put to the maintainer before stage 2.

**On the phone:**
- A long route is computed online and kept, whole, on the phone. Guidance continues through dead zones.
- Off the route with no signal, outside downloaded areas, the phone shows the way back to the route (a bearing and a distance) until a new route can be computed.
- Inside downloaded areas it re-routes on its own.

## One contract, two producers

**A new server endpoint, `POST /maps/route/directions`.**
- It takes `{stops: [[lng,lat]…], mode, options}`.
- It answers with:
  - `geometry` (a LineString with elevation);
  - `summary`: distance, expected time and its source, ascent and descent;
  - `steps`.

**Each step is structured for a voice and for a car screen:**
- `maneuver` uses the vocabulary of Android's Car App Library `Maneuver` types: turn, slight, sharp, U-turn, fork, merge, ramp, roundabout with its exit number, depart and arrive;
- `at`, an index into the geometry;
- `distance` to the next step;
- `road`: its name, its ref, its class and its surface.

Steps are built from BRouter's voice hints (`turnInstructionMode`) and the way tags it reports. A name is attached to each step as described next.

**The phone builds the same document from its own BRouter** when offline. The step builder therefore exists in Python and in Kotlin. Golden fixtures in `spec/navigation/` hold the two together and are run by both suites, as `spec/merged-tiles/` is for tiles. The fixture ground is invented or public, never the maintainer's areas.

## Street names

BRouter's data has no names (`lookups.dat` has no `name` or `ref`). The map does:
- the basemap's `roads` layer carries road names and refs;
- Tracks' trail overlay carries trail names (`trails_labels`).

**A step is named from the tile under it:**
- Read the z14 tile at the step.
- Take the named line nearest the next 30 m of route whose bearing agrees, preferring a trail line for MTB and Hiking.
- Carry the name forward until the next step.

Where the tiles come from:
- **On the server**, from the local basemap where an area has it (areas keep it to z15). Elsewhere, from the basemap source by range requests, which are pmtiles' purpose and already how areas are extracted. Long car trips across country with no area downloaded are therefore named too.
- **On the phone**, from its packs. That needs a small MVT reader, which is also what the MTB wilderness no-go polygons need.

Both producers are held to the same goldens.

## Corner search

**The server already answers "Maple and Broadway"** (`split_intersection`, `find_intersections`, the `street_junctions` table). Two things stop it answering "Intersection of High St and Monroe Ave":

1. **The wording.** "Intersection of", "corner of", "the corner of" and "where … meets …" are not stripped, so the first street is read as "intersection of high". This is a small fix in `query_shapes`.
2. **Coverage.** The corner index is built from the trail map's OSM cache, which keeps tertiary and smaller roads and drops residential, secondary and primary. It finds real corners, but almost only rural ones (`street_junctions.py` says so).

**The fix for coverage:**
- When an area's OSM extract is downloaded, `_fetch_and_slim` filters the raw file to the trail set and then deletes it. A second filter at that same moment writes a **named-roads** slim beside it: the road types `street_junctions._NAMED_ROAD_TYPES` lists.
- The corner index is rebuilt from that file, area by area.
- It costs one more streaming osmium pass per extract and a modest file, not a rebuild of any map.

**Offline:** an area's corners go to the phone with its places, in the same `/maps/poi/offline` export and the same chunks. The phone's offline search answers corners as the server does, so "High and Monroe" works with no signal inside downloaded areas.

## The phone

- **Guidance is an engine of its own**, `NavigationSession`, with no UI.
  - It takes a route and a stream of fixes, and gives out state: the current step, the distance to it, the remaining time and distance, whether the user is off route, and arrival.
  - The phone's Map tab draws that state, and so will a future car screen.
  - Android Auto navigation apps use the Car App Library's `NavigationTemplate`, which takes exactly this state (maneuvers, distances, an arrival estimate). So the session is built to that shape from the start, and the car screen is a second view of it rather than a second navigator.
- **`NavigationService`** is a foreground service with `foregroundServiceType="location"` like `RunService`.
  - It asks for 1 Hz high-accuracy locations, and stops asking on arrival or when navigation ends.
  - A run in progress shares its location requests rather than starting a second set.
- **Spoken turns follow `RunCues`**, with a buzz as well.
  - There are three cues, scaled by speed: early (2 km in a car, 500 m on foot), near (300 m or 50 m), and at the turn.
  - They name the road: "In 300 metres, turn left onto Monroe Avenue".
- **Leaving the route:**
  - more than 40 m off for three fixes in a row, with a margin that grows with speed and with GPS inaccuracy;
  - a new route from the server within 3 s, otherwise from the phone;
  - at most one new route every 10 s.
- **Status goes through `StatusBoard`.**
- **The Map tab in a navigation state, not a new screen.** The banner is at the top and the summary at the bottom. It follows with heading, which is already built, as is the still-phone fix.

## The web

- **A directions panel** in the place of the place card:
  - stops, each with search, which includes corners;
  - the mode chips (kit `chip`), each with its expected time;
  - the summary with the arrival time, the turn list and the height profile.
- **Hovering a turn** marks it on the line (`useMapCursor`).
- **Save as track** stores the route as a track. **Open on phone** puts it in the synced state, and the phone offers to start it.

## The watch (later)

A saved route is already a course on the watch. FIT course points made from the steps would give the watch its own turn prompts, with names. This is a small addition to the course encoder, in a stage of its own.

## Stages

1. **Measure and decide.**
   - Long car routes on a 4 GB server (above), which decides the car engine.
   - Overland and MTB cost tuning on fixtures.
   - The corner wording fix, plus the named-roads slim and corner coverage. This part ships on its own.
2. **The contract.**
   - `POST /maps/route/directions` with all five profiles.
   - The step builder in Python, with names from tiles, the wilderness no-go areas, and expected times (BRouter's and the user's pace).
   - Goldens.
3. **Web directions:** the panel, the chips with times, the turn list, Save as track, and expected times on saved tracks.
4. **The phone preview:**
   - the step builder in Kotlin against the same goldens, plus the MVT reader;
   - offline routing with the new profiles;
   - corners in the offline export;
   - expected times on saved tracks.
5. **Phone navigation:** `NavigationSession`, the service, the banner, spoken turns, re-routing, the way back to the route, and arrival.
6. **Watch course points.**
7. **The Android Auto surface** on `NavigationSession`, when the maintainer is ready (see the open questions).

## Open questions

1. **Corner coverage: downloaded areas only?** Proposed: corners anywhere an area is downloaded, online and offline. Covering a whole country would mean holding a named-roads file for every state, which is a few GB.
2. **Expected times from the user's own pace for Cycling, MTB and Hiking.** Proposed: yes, with the fallback named in the preview ("from your rides" / "estimated"). Or should every mode use the routers' generic estimate?
3. **Android Auto distribution.** Android Auto shows only apps installed from Google Play unless its developer settings allow unknown sources. Tracks is not on Play (`mobile/RELEASE.md`). The maintainer has a route in mind (AARE/Gearslip). Stage 7 waits until that is settled. Nothing before it depends on it.

## Verification

- **Goldens in `spec/navigation/`:** routes, steps with names, and corners, run by the backend and the phone suites.
- **Stage 1's measurements** are written into this file with the machine they ran on.
- **On the device:**
  - an offline route and re-route with flight mode on, inside a downloaded area;
  - a long online route followed through a dead zone;
  - spoken turns with names, heard with the screen off;
  - 30 minutes of navigating, its battery use measured against recording a run.
- **Fixtures for the profiles:**
  - Overland takes the dirt road beside a paved one unless the dirt is more than about 3× longer, and still finds a route when only pavement connects.
  - MTB never enters a wilderness polygon or a `bicycle=no` way.
  - Hiking reaches a T5 summit.
