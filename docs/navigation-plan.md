<!--
SPDX-FileCopyrightText: 2026 Hawk Fugagli
SPDX-License-Identifier: AGPL-3.0-or-later
-->

# Navigation

> **Plan of record, 2026-12-02. Being built: see Status at the end.**
>
> This covers turn-by-turn navigation on the phone and directions on the web, in five modes: car, cycling, mountain bike, hiking and overland. The maintainer's decisions are recorded first.

## What the maintainer decided

- **Five modes:** Car, Cycling, MTB, Hiking and Overland.
  - Cycling and MTB replace the single bike mode. `trekking` is a touring compromise and is right for neither.
  - MTB prefers singletrack, and only singletrack that bikes are allowed on.
  - The walking mode is **Hiking**. It does not leave out difficult alpine paths.
- **Routes are capped at 500 km for now** (the sum of the straight-line legs between stops). BRouter's limits on long trips are dealt with later; see [Long trips](#long-trips).
- **Routing, names and corners only inside downloaded areas.** Every stop must lie in an area downloaded at full detail: on the server, an installed area; on the phone offline, one of its own. Names come from those areas' tiles only, never from the remote basemap source.
- **Overland strongly prefers dirt, but never refuses a route because it is paved.** When the only way from A to B is a paved road, it takes it. Surface only changes the cost, never whether a road can be used.
- **Street names are in the first release**, not a later stage.
- **Corner search:** "Intersection of High St and Monroe Ave" finds that corner and opens it on the map.
- **Turn-by-turn is the core of the work.** An Android Auto app may follow some day. Tracks will not be on Google Play soon, so there is no Android Auto work now, but guidance is built so that a car screen could drive it. (December 2026: the car screen has since been built; see [android-auto-plan.md](android-auto-plan.md).)
- **The web is for planning only.** Both the web and the phone show the expected travel time for every route.
- **Spoken turns, re-routing and arrival are kept as first proposed.**
- **Travel times come from the user's own activities where there are enough**, allowing for climb and terrain, with a generic estimate otherwise.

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
  - **As built:** the mode is the track's sport (hiking and walking price as hiking; cycling; mountain biking as MTB). Other sports, running included, show no time rather than a wrong one.
  - It is priced from the track's height profile, not its line. The profile is DEM-checked where an imported line's heights are often noise, and it is what the phone holds of every track, so the server (`GET /maps/courses/{id}`, `expected`) and the phone price the same input.
  - The ground is unknown, so it is priced as even ground of each grade. Without activities, hikes fall back to Tobler and rides to the generic rider (`typical`).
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
| Car | `tracks-car.brf`, from `car-fast` | The fastest legal road route. Dirt roads are timed at the speed they are driven, with a surcharge per metre keeping a car off them unless the paved way round is several times as long. (The release prices dirt at 2 km/h, which steered well but made a 38 km drive with 5 km of dirt take 3 h 11 min.) |
| Cycling | `tracks-cycling.brf`, from `trekking` | Prefers paved roads, cycleways and bike lanes. Avoids busy roads with no room for a bike, using BRouter's `estimated_traffic_class`. In town it keeps to the bike network even at a small time cost: a residential street with no bike lane or route costs 1.5 against a cycleway's 1.0, and a path signed for bikes with no surface tag counts as a cycleway (2026-12-03: 47% → 62% of city distance on the bike network, for 1.2% more time). |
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
- **US designated wilderness is closed to bikes by law, and OSM rarely says so trail by trail.** Tracks already holds wilderness boundaries in its public-lands parcels. An MTB route passes them to BRouter as no-go polygons (`app/services/navigation/closed_areas.py`):
  - on the server, from the parcel files, simplified to about 20 m and clipped to the route's corridor;
  - on the phone, from the `master_publiclands` z12 tiles already in its packs (`com.tracks.core.nav.ClosedAreas`): wilderness, and parks whose `land_type` is National Park. Two differences from the server, both erring towards a longer route rather than an illegal one: the corridor is 0.1° rather than 0.3° (BRouter on a phone checks every polygon against every way it looks at), and a `bicycle=yes` parcel is not exempt, because the tiles do not carry the tag. Offline MTB directions need the public lands to cover the stops' box; without them the server is asked.

  **National parks are closed whole, roads included.** A BRouter polygon bars every way inside it and cannot spare a park's roads, which bikes may ride, so the first plan (close only the trails) cannot be expressed. Closing the whole park keeps every MTB route legal at the cost of a longer way round; a ride through a park on its road is the Cycling mode's.

  **Stops inside:** BRouter drops any polygon holding a stop. That is right for a park (a ride to a visitor centre), but would open a whole wilderness, so a stop inside wilderness is refused by name (`closed_to_bikes`). A route with no way around closed land is refused with the same code.

  In testing on real ground, unrestricted MTB routes ran up to half their length through closed land; with the polygons none did.

### Overland: strongly dirt, never stuck

- **Costs per metre:**
  - unpaved (`surface` gravel, dirt, ground or compacted; `tracktype` grade2–4) costs 1.0;
  - minor paved roads cost about 3.0;
  - primary roads cost about 6.0;
  - motorways cost about 10.0.
  
  As built, the kinematic model's time cost (about 1.0 per metre at 90 km/h, 1.4–1.8 on dirt at 30–40 km/h) plus a surcharge on pavement of 4 (minor), 9 (primary and secondary) and 15 (trunk and motorway) per metre. Dirt is driven at real speeds (gravel 45 km/h, dirt 35, grade3 25, grade4 15); the release priced it at 1–5 km/h to keep road cars off it.
- **Nothing is excluded for being paved**, so a route always exists where a car route does.
- **Only access excludes a way:**
  - `access` or `motor_vehicle` of `no` or `private`;
  - path, footway and bridleway.
- **`4wd_only=yes`, `tracktype=grade5` and rough `smoothness`** are used only with the **4×4 tracks** toggle beside the mode, which is off by default.
- **Fords cost more, but are allowed.**

## Expected travel time

Every route shows an expected time, on the web and the phone. Each mode answers it from the best source it has:

- **Car and Overland:** BRouter's own kinematic model. It uses road class, speed limits, curves and stops, and is reported as the route's `total-time`.
- **Cycling, MTB and Hiking:** the user's own pace when they have one (`app/services/navigation/pace.py`, `pace_model.py`). A stretch's time is its length × a generic pace for its grade × the user's ratio at that grade ÷ a terrain factor from its way tags.
  - The generic curves are Tobler's for hiking and a 150 W power balance for cycling and MTB (tarmac and dirt rolling resistance). A bike is never priced below a pushing pace of 2.5 km/h.
  - The ratio is the user's moving pace over the generic one in 2 % grade bins, from their most recent 40 activities of the mode's sports in three years: hiking and mountaineering; mountain rides for MTB; every other outdoor ride for cycling. Only moving time counts, and grades are measured over 100 m in the data and on the route alike.
  - Terrain factors (SAC scale for hiking; surface, track type and MTB scale for bikes) are mild, because the user's ratio already holds part of the cost of the ground they usually ride, which the server cannot see.
  - With too little history (3 activities and 10/30/20 km of hiking, cycling and MTB), hiking falls back to Tobler with terrain (`duration_source: "tobler"`), and cycling and MTB to BRouter's own times (`"brouter"`). The user's own is `"your_pace"`.
  - The phone gets the user's models from `GET /maps/route/pace` and prices offline routes with a port of the same arithmetic, held to `spec/fixtures/navigation.json` (which uses invented models, never a user's).
- **During navigation**, the remaining time is recomputed from the same model and the user's speed over the last few minutes.

The race plan's pace curves were not reused: they are running's (Minetti) and price a course for a race effort, where a route wants the moving pace of an ordinary day out.

## Long trips

**For now, a route request is refused above 500 km.** The measure is the sum of the straight-line legs between stops, checked before BRouter is asked, so the road distance of a route that passes can be longer (a 460 km straight line was 572 km by car in testing). Stops must also lie in downloaded areas. Any routing cell the stops need that the server lacks is fetched first: an installed area does not hold every cell its routes cross into.

**Later**, long car trips are revisited. The server's BRouter has `-Xmx256M`, and BRouter is not a hierarchical router. The plan then is:
- measure 200 to 2,500 km car routes on a 4 GB server;
- either raise BRouter's memory, or give car mode a hierarchical router (Valhalla, or a highway backbone joined to BRouter at each end).

**On the phone:**
- A route is kept, whole, on the phone, so guidance continues through dead zones.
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

Steps are built from BRouter's voice hints (asked for with `timode`) and the way tags it reports (`app/services/navigation/steps.py`). A name is attached to each step as described next.

**The phone builds the same document from its own BRouter** when offline. The step builder therefore exists in Python and in Kotlin. Golden fixtures in `spec/fixtures/navigation.json` (recorded and rebuilt by `spec/make_navigation_fixtures.py`) hold the two together and are run by both suites. The fixture ground is invented or public, never the maintainer's areas: the recorded routes are in the Dolomites.

## Street names

BRouter's data has no names (`lookups.dat` has no `name` or `ref`). The map does:
- the basemap's `roads` layer carries road names and refs;
- Tracks' trail overlay carries track and path names (its `trails` layer).

**A step is named from the z14 tiles under it** (`app/services/navigation/names.py`):
- Up to four samples are taken along the step's first stretch, from 8 m past the junction, 12 m apart. At the junction itself the crossing street is as near as the one turned onto.
- Each sample takes the nearest line within 20 m whose bearing agrees with the route's to within 35°. Unnamed lines take part, so a service road beside a named street is not given its name. Railways, which share the basemap's roads layer, do not.
- The step takes the result most samples agree on, with its ref; a motorway with a ref and no name keeps the ref.
- **Then a step that only goes straight on along the road it is already on is folded into the one before** (`drop_continuations`). BRouter hints "straight" wherever a junction offers other ways, before names are known; "Turn right onto Main Street" then "Continue straight onto Main Street" 230 m later was a second instruction that changed nothing. Only named or numbered roads fold: two unnamed tracks in a row may be two tracks. Golden: `continuations` in the fixture file.

There is no preference for trail lines in MTB and Hiking, as first planned: a path is in both layers under the same name, and the nearest line already picks it.

Where the tiles come from:
- **On the server**, from the installed areas' basemap and trail overlay (areas keep the basemap to z15). The remote basemap source is never read for names.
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

**Offline:** an area's corners go to the phone with its places, in each cell's search pack (`search_packs.py`). The phone's offline search answers corners as the server does, so "High and Monroe" works with no signal inside downloaded areas.

**Addresses** (December 2026) follow the same path. A third slim beside each extract keeps everything carrying `addr:housenumber` (`osmium_runner.ensure_addresses`). `street_addresses.build_for_area` stores each house as a point, with a building placed at the middle of its outline, in `street_addresses`.
- "123 Maple St, Fairview" finds the mapped house (`routes/poi/addresses.py`).
- A number nobody mapped is estimated between its nearest neighbours on the same side of the street. The estimate is labelled "≈" and `approximate`.
- A town after the street, with or without a comma, picks between streets of the same name.
- The phone receives the houses in the offline export and answers the same way (`OfflineAddresses`, a port held to the same cases).

**Every area index** is listed in `map_builds.AREA_INDEXES` (places, corners, addresses), each with a version marker in the area's directory. An area that lacks one, or has an old version, is backfilled one index per pass after the build queue empties. Places come from the detail master's deepest zoom (`poi_indexer.index_area`), since an area keeps no tiles of its own. The startup reindex used to read per-area archives that no longer exist, and in doing so emptied the cafes, parks and fuel from search on every restart.

## The phone

- **Guidance is an engine of its own**, `NavigationSession`, with no UI.
  - It takes a route and a stream of fixes, and gives out state: the current step, the distance to it, the remaining time and distance, whether the user is off route, and arrival.
  - The phone's Map tab draws that state, and so will a future car screen.
  - Android Auto navigation apps use the Car App Library's `NavigationTemplate`, which takes exactly this state (maneuvers, distances, an arrival estimate). So the session is built to that shape from the start, and the car screen is a second view of it rather than a second navigator.
- **`NavigationService`** is a foreground service with `foregroundServiceType="location"` like `RunService`.
  - It asks for 1 Hz high-accuracy locations, and stops asking on arrival or when navigation ends.
  - A run in progress keeps its own listener. Both are served from the one GPS session the platform runs for the app, so the second costs a callback, not a receiver; one listener shared by the two services would tie their lifetimes together.
- **Spoken turns follow `RunCues`**, with a buzz as well.
  - There are three cues, scaled by speed: early (2 km in a car, 500 m on foot), near (300 m or 50 m), and at the turn.
  - They name the road: "In 300 metres, turn left onto Monroe Avenue".
- **Leaving the route:**
  - more than 40 m off for three fixes in a row, with a margin that grows with speed and with GPS inaccuracy;
  - a new route from the phone when it holds the data, otherwise from the server (see "As built" below: the phone goes first);
  - at most one new route every 10 s.
- **Status goes through `StatusBoard`.**
- **The Map tab in a navigation state, not a new screen.** The banner is at the top and the summary at the bottom. It follows with heading, which is already built, as is the still-phone fix.

**As built, navigation** (`com.tracks.core.nav.NavigationSession` and `TurnCues`, `com.tracks.app.nav.Navigator` and `NavigationService`, `ui/map/NavigationView.kt`):
- **Start** on the directions card asks for precise location if it is missing, then starts guidance on the route shown and turns the map heading-up.
- **Matching** projects each fix onto the line in a window around the last match. A candidate further along costs a little, so on an out-and-back the leg being travelled wins over the one beside it.
- **Cues** come early, near and at each turn, by mode and speed: car 500–2000 m and 100–300 m, bikes 250–1000 m and 40–150 m, on foot 200–500 m and 25–50 m. A cue reached already inside a later one's distance is skipped, never said late. The opening names the destination and the first turn. A turn close behind another is said with it ("…, then …").
- **A new route** goes from the user's position to the stops not yet reached. It is asked for at most every 10 s, made on the phone when it can be. With no route to be had, the banner shows the way back ("The route is 120 m northwest") and one failure is posted to `StatusBoard` (source `Directions`). It clears when the user is back on the line.
- **Arrival** is within 25 m of the end, more with a vague fix. A drive (car, overland) also arrives when it leaves the line within 150 m of the end, with the last point it matched on the line that near too: a car park's entrance is often short of where the route meets the road, and a car turning into it has arrived, not left the route. On foot and by bike the strict rule stays. The voice gets 8 s to say so before the service stops.
- **A trip ends by itself** 30 s after arriving (`Navigator.ARRIVED_END_MS`), on the Map tab and the car alike; Done ends it sooner. A trip shown in a car also ends when the car goes away (the engine off, the phone unplugged) within 300 m of the destination, as the crow flies (`Navigator.CAR_LEFT_NEAR_M`). Anywhere else, a stop for fuel, a stop on the way, a dropped link, the trip goes on, spoken from the phone, and the car shows it again when it reconnects. Before December 2026 a trip stayed at "You have arrived", or "Off the route" in a car park, until someone ended it on the phone.
- **The route lives only in memory.** A trip does not survive the app's process; the service stops itself when restarted with nothing to guide.
- **No way-back arrow.** The map turns with the user's heading, so an arrow drawn to the compass would point the wrong way; the words carry the direction.

**As built, the preview** (`com.tracks.app.map.PhoneDirections`, `ui/map/DirectionsViewModel.kt`, `DirectionsSheet.kt`, wording in `com.tracks.core.nav.DirectionsWords`):
- **The phone routes first whenever it holds the data**, as route drawing does: a stop inside one of its areas, the mode's profile, the segments, and (for MTB) the public lands. Only then is the server asked. This reverses the earlier "server within 3 s, otherwise the phone": waiting on a weak signal before using what is on disk is the very case offline routing exists for, and both producers run the same engine, profiles and goldens, so the answer does not depend on which made it. The summary says "made on this phone" when it was.
- **The pace model** is fetched from `GET /maps/route/pace`, kept in `nav/pace.json` and refreshed at most every 6 hours. A phone that never fetched it prices hikes with Tobler and keeps BRouter's times for bikes.
- **The card** opens from **Directions** on a point's sheet, from the phone's location when it has one; otherwise the first tap fills the start. Taps and search picks fill empty stops while it is open.
- **Tapping a stop opens its field**, as in a map app: suggestions from the map's search (the server, otherwise the areas saved on the phone), **Your location**, and **Choose on map**. A map tap while a field is open moves that stop. Your location uses the dot's fix. If there is none, it turns location on, asking first if needed, and fills the stop with the first fix. After 20 s without one, the card says so. The modes, the 4x4 switch, the summary with arrival, the height profile (scrubbed along the line) and the turn list are the web's.
- **Open on phone** is offered once at the top of the Map tab ("Route from the web to …"); Show or dismiss clears the setting.
- **How fast it arrives** (2026-12-03): the phone long-polls `/sync/wait` and pulls the moment the setting changes (`LiveSync`), while the app is open, or in the background while the watch link runs, on Wi-Fi with the battery saver off. Otherwise it arrives when the app is next opened. Each new route is announced once in the notification shade ("Route from the web", whose tap shows it on the map) and on the status pill (`PhoneRouteNotices`). The notification goes away when the route is shown or dismissed.
- **The turn list is collapsed** under "Turn-by-turn · N steps", here and on the web, so the summary, the profile and Start come first.
- **Allow 4×4 tracks is on by default**, here and on the web: overlanding is driving the tracks a car route avoids.

## The web

**As built** (`pages/maps/hooks/useDirections.js`, `components/DirectionsPanel.jsx`, wording in `utils/directions.js`):
- **The directions card** takes the place card's slot. It opens from **Directions** under Draw, or from a place card (that place becomes the destination).
- **Stops** are lettered and draggable on the map. While the card is open, a map click or a searched place (corners included) fills the next empty stop, instead of opening the place card. Stops can be added, removed and reversed.
- **Each stop is a search field** (`StopField.jsx`) using the map's own search near the view: addresses, places, categories, corners and coordinates.
  - Typed text stays a draft until a suggestion is picked.
  - Emptying a field empties its stop, so the next click fills it.
  - A picked stop that is off screen is brought into view.
- **Modes** are a segmented control, each with its expected time. The chosen mode is asked for first, so its line draws as soon as it can. The others follow one at a time: BRouter would queue five at once anyway. A refusal that is the stops' doing (outside the areas, too far) is shown for every mode without asking again.
- **The summary** shows time, distance, climb and descent, and where the time came from ("From your recent hikes").
- **The turn list:** collapsed under "Turn-by-turn · N steps" until opened. Clicking a turn marks it on the line and flies there.
- **Save as track** hands the line to the track editor.
- **The arrival time** if it starts now, with the weekday once it crosses midnight.
- **The height profile**, coloured by grade; its pointer marks the spot on the line.
- **Open on phone** writes the stops and options to the synced setting `phone_route` (`{stops: [{lng, lat, name}], mode, allow_4x4, at}`). The phone offers it once and clears it, so the stops are not kept. It sends stops rather than the line, so the phone routes it itself and its re-routing can continue the same route.

## The watch (later)

A saved route is already a course on the watch. FIT course points made from the steps would give the watch its own turn prompts, with names. This is a small addition to the course encoder, in a stage of its own.

## Stages

1. **Corners and profiles.**
   - The corner wording fix, plus the named-roads slim and corner coverage. This part ships on its own.
   - The five profiles, with overland and MTB costs tuned on fixtures.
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
7. **Later:** long trips past 500 km, and an Android Auto surface on `NavigationSession` (built December 2026: [android-auto-plan.md](android-auto-plan.md)).

## Decided after the first review

1. **Corners:** only in downloaded areas, online and offline.
2. **Times:** from the user's own pace for the sport, by grade and terrain, with a generic fallback.
3. **Android Auto:** not now. `NavigationSession` stays free of any UI so that a car screen can be added later. (Since added: [android-auto-plan.md](android-auto-plan.md).)

## Verification

- **Goldens in `spec/fixtures/navigation.json`:** routes, steps with names, and corners, run by the backend and the phone suites.
- **On the device:**
  - an offline route and re-route with flight mode on, inside a downloaded area;
  - an online route followed through a dead zone;
  - spoken turns with names, heard with the screen off;
  - 30 minutes of navigating, its battery use measured against recording a run.
- **Fixtures for the profiles:**
  - Overland takes the dirt road beside a paved one unless the dirt is more than about 3× longer, and still finds a route when only pavement connects.
  - MTB never enters a wilderness polygon or a `bicycle=no` way.
  - Hiking reaches a T5 summit.

## Status

Updated as each part lands.

- [x] Corner search: wording, per-area corners from the named-roads slim, offline corners on the phone
- [x] Profiles: car, cycling, MTB, hiking, overland (`brouter/profiles/`; served to phones, which fetch them in the phone stage)
- [x] `POST /maps/route/directions`: 500 km cap, downloaded areas only, steps from voice hints, goldens
- [x] Directions: street names from the areas' tiles (goldens: invented lines along recorded routes)
- [x] Directions: travel times from the user's own activities (`GET /maps/route/pace` for the phone)
- [x] Directions: MTB no-go areas (wilderness; national parks whole)
- [x] Web directions: card, stops, mode times, turn list, Save as track, arrival time, height profile, Open on phone (the phone's offer comes with its preview)
- [x] Phone core: steps, names, the continuation fold, pace and an MVT reader (`com.tracks.core.nav`), held to the server's goldens
- [x] Phone preview and offline directions: routing per mode on the phone, MTB closed land from the packs, the card, and the web's Open on phone offer
- [x] Expected times on saved tracks, web and phone: priced from the track's height profile for its sport (`pace.profile_seconds`, `RoutePace.profileSeconds`, golden `profiles`)
- [x] Phone navigation: the session, cues, service, banner, re-routing, the way back and arrival (unit-tested; not yet driven on a phone)
- [x] Residential street names on the map (`labels_roads_minor`, z14+)
- [x] Address search, online and offline, with estimates between mapped houses
- [x] Stop fields on both cards: typed stops with suggestions; on the phone also Your location and Choose on map (web driven headlessly; phone not yet on a device)
- [x] Places in search survive a restart (per-area index from the master; `AREA_INDEXES`)
- [x] Search corrects slips and half-typed words, names each result's town, and answers in tens of milliseconds ([search.md](search.md))
