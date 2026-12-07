<!--
SPDX-FileCopyrightText: 2026 Hawk Fugagli
SPDX-License-Identifier: AGPL-3.0-or-later
-->
# Android Auto: the plan of record

Tracks on a car's screen. It follows the navigation plan
([navigation-plan.md](navigation-plan.md)), whose guidance was built so that a
car screen would be a second view of it rather than a second navigator.

## Status

Built on the `experimental` branch, December 2026, now on `main`, and
covered by unit tests. The maintainer first drove with it in December 2026; what that drive
found is under "From the first drive". The rest is unverified in a car; see
Verification and "As built".

- [x] Plan (this file)
- [x] The car app: service, session, host allowlist, the map on the car's screen
- [x] Map controls: three views (heading up, north up, the whole route), each with its own zoom kept, pan, recentre
- [x] Navigation screens: the turn card, the arrival estimate, re-routing, arrival, End
- [x] The trip reported to the car (`NavigationManager`), for an instrument cluster and the host
- [x] What the host says: the stable and visible areas, a new surface, day and night
- [x] A night map, derived on the phone from the day style (`NightStyle`): **off** since December 2026 (see "A night map")
- [x] Google's quality guidelines for navigation apps, as far as code can meet them (below), but for MR-1, the dark map, off by choice
- [x] Performance and security audit (below)
- [ ] A hand-built night style on the server, to replace the derived one
- [ ] The Play listing itself: the maintainer's decision, not started

## What the maintainer asked for

- **Gearslip first; AARE and stock Android Auto must also work.** Tracks is
  not on Google Play, so for now it runs under Gearslip or AARE, the open
  phone-side replacements for Android Auto, and Gearslip is the one it is
  built for (December 2026; see "Gearslip"). The same build must work under
  Google's Android Auto once Tracks is on Play.
- **Only the map on the car screen**, and almost nothing else:
  - the map;
  - one view button with Google Maps' three views: heading up and tilted
    ("first person"), north up, and north up showing the whole route;
  - zoom buttons in every view, each view's zoom remembered between drives
    (which Google Maps does not do);
  - the navigation screens, modelled on Google Maps.
- **No other features.** There is no search, no library, no places list, no
  settings. A trip is started on the phone, from the directions card, and the
  car shows it.
- **Google-compliant and polished** (December 2026): meet the quality
  guidelines a Play listing is reviewed against, and do what the host asks,
  such as moving the car out from under a media card in a split screen.
  The one addition this brings is a destination spoken to the car's
  assistant, which Google requires of every navigation app; it adds no
  button or screen of its own.

## How it fits together

All three hosts (Google's Android Auto, Gearslip, AARE) speak the AndroidX Car
App Library protocol. Tracks writes one templated navigation app, and each host
draws it. Gearslip and AARE both host every template, including the navigation
template and the map surface.

```
Navigator.state ──► CarMapScreen (NavigationTemplate: turn card, estimate, buttons)
        │       └─► CarNavigation (NavigationManager: trip, started/ended, test drive)
        │
Navigator.state ──► CarMapRenderer (MapLibre on the car's Surface: route, puck, camera)
LocationManager ──┘        ▲
                           │ stable/visible area, surface, day/night, gestures
                        the host

"navigate to …" ──► TracksCarSession ──► GeoRequest ──► CarDestinations ──► Navigator.start
NavigationService ──► the phone's notification, with a CarAppExtender for the car
```

- **One navigator.** The car draws `Navigator.state`, as the Map tab, the
  notification and the voice already do. Ending the trip on the car calls
  `Navigator.end()`, exactly like the phone's End button. Re-routing, the
  voice and the GPS stay with `NavigationService`, so they behave the same
  whichever screen is showing.
- **The map** is MapLibre, drawn into the `Surface` the host lends the app.
  - MapLibre has no surface-only renderer, so the car's `Surface` becomes a
    private `VirtualDisplay`. A `Presentation` on that display holds an
    ordinary `MapView`, so the car's map is the same view, style and layers
    the phone's is.
  - The style is the phone's cached copy of the server's style, so the car
    works offline in the downloaded areas, as the phone does.
  - The route is drawn with the directions card's own layers.
- **Location** comes from the phone's GPS while the car screen is open, at
  1 Hz. While a trip is guided and on the route, the puck is drawn at the
  matched point on the line, pointing along it, as Google Maps does. This
  keeps the arrow from wandering off the road between fixes.
- **The puck** is a navigation arrow (`car_puck.xml`), drawn above the route
  line. At a standstill, when a fix has no bearing, it keeps the way the car
  last went.

## The car screen

**The map buttons**, along the map's edge:
- pan (the host's own button);
- zoom in and zoom out;
- **recentre**, once the map has been panned away from the puck.

**The top-right strip:**
- the view button, which steps through the views as Google Maps' does:
  heading up, north up, the whole route, and back. Its icon is the view a
  tap turns to. With no trip there is no route to show, so it steps
  between the first two;
- **End** during a trip.

**The views:**
- **Heading up:** tilted 55°. The map turns with the direction of travel, and
  the puck sits low in the stable area so more of the road ahead shows.
- **North up:** flat (no tilt). The puck is centred in the stable area,
  less the turn card's third while a trip is up (see "What the host says").
- **The whole route:** north up and flat, framing the part of the route
  still ahead and the car, inside the same room the other views keep clear.
  It is framed again when the route changes and every 30 s as the drive
  eats into it, not on every fix, so the map holds still to be read. Chosen
  with no trip up, it shows north up until the next trip.
- **Choosing a view always takes the map back to it**, panned or not.
- **The view is kept** between drives.

**Zoom:**
- While following in heading up or north up, the zoom depends on speed:
  closer at walking and town speeds, wider on a highway.
- The zoom buttons shift that zoom, and **each view keeps its own shift**,
  between drives too: a closer heading up stays closer next time, without
  making north up closer. Recentre keeps it. In the whole-route view the
  shift is added to the zoom that fits the route.
- On a panned map the buttons zoom that map alone and change no view's
  shift.

**Navigating:**
- **The turn card:** the next maneuver's arrow, its distance, and the road
  it turns onto (`DirectionsWords.cardText`), as Google Maps' card shows it.
  The phone banner and the voice keep the whole sentence (`stepText`); on
  the card it wrapped and shrank. A roundabout keeps its exit and an
  unnamed way its sentence, which no arrow can show. The arrow is the
  phone's drawing, its ink centred in the bitmap (`ManeuverGlyph`).
- **A "then" chip** when the turn after it comes close behind, using the same
  distance bands by mode as the spoken "…, then …".
- **The bottom estimate:** time left, distance left and arrival time.
- **Off the route:** the card shows "Finding a new route" while one is asked
  for, then "Off the route" with which way the line is, if none can be made.
- **At the end:** "You have arrived" and the destination. The trip ends by
  itself 30 s later, on the car and the phone; Done ends it sooner. The car
  going away (the engine off) within 300 m of the destination ends the trip;
  anywhere else the trip goes on from the phone and is back on the car when
  it reconnects. A car park short of the destination counts as arriving ([navigation-plan.md](navigation-plan.md),
  "As built, navigation").
- **The trip** is also reported to `NavigationManager`, so the host knows
  Tracks is navigating and a car with an instrument cluster can show the
  turn. The host's "stop navigation" ends the trip.

**What is left out, deliberately:**
- **Destination entry on the screen.** Search, saved places and recents are
  features the maintainer does not want on the car screen. A destination can
  be spoken to the car's assistant (see "Destinations from the assistant").
- **Lane guidance.** The routing data has no lanes.
- **Speed limits.** The tiles carry no speed limits Tracks trusts.
- **Car hardware.** Gearslip answers every car-hardware request with
  "unsupported", so nothing may depend on it.

## What the host says

The host decides how the car's screen is laid out and tells the app; the app
must follow. These are the messages and what the map does with each.

- **The stable area** is the part of the screen nothing will cover: not the
  turn card, not the arrival strip, not a media card beside the map in a
  split screen. The puck is centred in it, animated, so when the host says
  "the left third is now the music player", the map slides and the car
  stays in view. Not following, the point that was in the middle stays in
  the middle of what can be seen.
- **The turn card** keeps the left third (`CARD_SHARE`, 35 %) clear while a
  trip is up on a landscape screen, so the puck sits in the middle of the
  map beside the card. The host is not trusted to have left the card out of
  the stable area. If it already keeps that much clear on either side, the
  card is taken to be there (the right, in a right-hand-drive layout), and
  nothing is added. `CarMap` logs each stable area the host reports, in
  screen pixels, to show what a given host does.
- **The visible area** is larger, and changes whenever the map buttons fade
  out and back. Centring on it would make the map lurch each time, so it only
  places the map's credit (OpenStreetMap's licence asks for it), in its
  bottom corner.
- **A new surface** comes when the car's layout changes or the app returns
  to the front. The same map moves onto it: the virtual display is resized
  and pointed at the new surface, and a new `Presentation` takes the same
  views. Style, tiles and camera survive, with no blank screen. A change of
  density builds the map again, since every line would be sized wrongly. A
  map left without a surface is parked, and released after two minutes.
- **Day and night** arrive as a configuration change
  (`Session.onCarConfigurationChanged`, `CarContext.isDarkMode`). The map
  would swap to the night style, which is off for now (see "A night map");
  the host's own cards and buttons follow its day and night either way.
- **Gestures:** drag, fling, pinch, the host's double tap, and the rotary
  controller in pan mode. Entering pan mode stops following at once.
- **Gearslip** reports the same rectangle as both areas for a
  `NavigationTemplate`; Android Auto reports them apart. Both are handled.

## A night map

**Off since December 2026.** The maintainer did not like it, so the car shows the day map at every hour (`CarMapRenderer.NIGHT_MAP`).
That gives up Google's dark-map guideline (MR-1), so Tracks does not qualify
for a Play listing on Android Auto while it is off. The code below stays,
with its tests, for a night style worth turning back on; a hand-built one on
the server is the likely way.

The server builds one style, the day one. `core/.../nav/NightStyle` derives a
night style from it on the phone, so it needs no server change and works
offline from the cached copy. Inverting every colour does not work: roads,
white by day, would turn darker than the land. Each paint colour is mapped
by what it draws instead:

- **Areas** (land, water, woods, halos) are inverted into the dark end.
- **Lines and points** (roads, rail, contours) keep their order, darkened,
  so a road stays lighter than the ground and a casing keeps its place.
- **Text** is inverted, light but not white.
- **Hillshade** keeps its shadows; its highlight sinks into the ground.
- **Imagery** is dimmed and desaturated.

It is computed once per drive, off the main thread. A night style drawn by
hand on the server would still be better; this makes the car usable after
dark today.

## Destinations from the assistant

Google requires a navigation app to take "navigate to …" from the car's
assistant (NF-6, VC-1). With no keyboard on a car screen, it is how a trip
starts from the car.

- **How it arrives:** the host finds Tracks by an intent filter on
  `MainActivity` (`androidx.car.app.action.NAVIGATE`, scheme `geo`) and
  delivers the link to the car session, at start (`onCreateScreen`) or later
  (`onNewIntent`).
- **What is read** (`GeoRequest`): a point (`geo:lat,lng`), a search
  (`geo:0,0?q=…`), a point inside the query (`q=lat,lng(Label)`), the travel
  mode (`d`, `b`, `w`, `l` to car, cycling, hiking, car) and the intent
  (`navigation`, `directions`, or `add_a_stop`).
- **What happens** (`CarDestinations`): a point is routed to from the car's
  fix. A name is searched as the phone's map searches (the server, then the
  downloaded gazetteer). A category with several places is offered as a
  short list, nearest first (`CarPlaceChoice`, at most six); anything else
  goes to the best match. "Add a stop" puts the place before the stops still
  ahead, in the trip's own mode. The trip is started exactly as the phone
  starts one (`Navigator.start`, then `NavigationService`).
- **What the driver is told:** with no trip, one line where the turn card
  goes ("Searching for …", "No places found for …", "Waiting for your
  location"), cleared after eight seconds. During a trip, the voice says it.
- **Security:** see the audit below.

## Google's quality guidelines

Google reviews a navigation app on Play against its car app quality
guidelines. The ones that apply, and where each is met. Check the current
list before submitting; it changes.

| Guideline | What it asks | Where |
|---|---|---|
| NF-1 | Turn-by-turn directions | `CarMapScreen`, `CarGuidance` |
| NF-2 | Only map content on the surface | `CarMapRenderer`: map, route, puck and the map's credit |
| NF-3 | Turn-by-turn notifications | `NavigationService`: ongoing, `CATEGORY_NAVIGATION`, a `CarAppExtender` with the turn's arrow, popping up once per turn as it comes near (`TurnHeadsUp`) |
| NF-4 | Next-turn information for the cluster | `CarNavigation` sends `updateTrip` on each visible change |
| NF-5 | Stop when the host says stop | `onStopNavigation` ends the trip, voice included |
| NF-6, VC-1 | Navigation intents from the assistant | `GeoRequest`, `CarDestinations` |
| NF-7 | A simulated drive on request | `CarAutoDrive` |
| (audio) | Audio focus for guidance, ducking other audio | `RunCues(guidanceFocus = true)`: transient, ducking, `USAGE_ASSISTANCE_NAVIGATION_GUIDANCE`, released after each cue |
| MR-1 | A dark map at night | **Not met, by choice:** `NightStyle` exists but is off (`CarMapRenderer.NIGHT_MAP`; see "A night map") |
| VI-1 | Tell the driver to use the phone only when safe | The location prompt on the car |
| DR-1, DR-2, DR-3 | Respond in 2 s, show content within 10 s | The style waits 8 s at most, then a plain ground; retried every 30 s |
| EP-2 | Remember the user's state | The view, and each view's zoom, are kept |
| SA-1 | No animation but the map's own | The puck's pulsing ring is off |

**The test drive:** `adb shell dumpsys activity service
com.exercisetracks.app/com.tracks.app.car.TracksCarAppService AUTO_DRIVE`
(Android Auto's developer settings have the same switch). The next trip, or
the current one, is driven along its line at the speeds its steps were priced
at. The phone's GPS is ignored meanwhile (`Navigator.simulated`), and
nothing it invents is recorded.

## From the first drive

The maintainer drove with it in December 2026, through Android Auto:

- *The trip did not end when the drive did*; it had to be ended on the
  phone. Arrival left the trip at "You have arrived" until Done, and a car
  park short of the route's end never counted as arriving at all. Now a
  trip ends by itself after arriving, a drive arrives in a car park beside
  the end, and the car going away within 300 m of the end ends the drive.
  (A first fix ended it whenever the car went away standing still; the
  maintainer wanted a stop for fuel to keep the trip, so it resumes.)
- *Following put the puck in the middle of the screen*, under the turn card.
  MapLibre's location component refuses padding, tilt and zoom while it flies
  the camera to the puck after a mode change, and the renderer set them in
  that window, so on recentre and on the map's first load they were lost.
  They are now set when the flight ends, falling back to the camera itself
  if still refused. The card's third is kept clear as well (above).
- *The puck drew under the route line, as a dot.* MapLibre puts each new
  layer on top, and the route was drawn after the puck; its GPS-mode puck
  is also a pale arrow in a white disc. The route now goes under the puck's
  layers, and the puck is an arrow of its own, with the disc blanked.
- *The turn card looked uneven*: its spacing and text size changed from
  turn to turn, and it was larger than it needed to be. Two causes on
  Tracks' side. Every arrow was drawn from the middle of its bitmap, so a
  left turn's ink sat a fifth of the box to the left and an eighth low, a
  right turn's to the right, and every arrow's tail was cut flat at the
  bottom edge. Now each arrow's ink is centred. The card's words were the
  whole spoken sentence, which wrapped to two or three lines that hosts
  shrink to fit. Now they are the road. The arrival estimate below the card
  (time, distance, arrival) is laid out by the host from those three values
  alone; nothing Tracks sends makes it larger.

- *The view button did not always work.* Pressed on a map that had been
  panned, it changed only its icon: the camera stayed where the pan left
  it until recentre. Now choosing a view always takes the camera back to
  it. The button also became Google Maps' three views, and the zoom
  buttons' shift, which recentre used to drop, is kept for each view.

## Audit, December 2026

**Performance:**
- *A new surface rebuilt the whole map* (style, tiles, GL context), a blank
  car screen for seconds on every split-screen change. Now the map moves to
  the new surface (see "What the host says").
- *The notification was posted on every fix*, once a second for a whole
  drive, each post a binder call and a host update. Now only when its words
  change.
- *The map drew as fast as the phone could*; a car screen is a 30 fps video
  stream. Capped at 30 (`MapView.setMaximumFps`), as the puck already was.
- *The arrow's bearing scanned the whole line* on every fix. Now a binary
  search (`bearingSpan`).
- *The location puck was activated again on every style load.* Now once.
- *A server that did not answer* left the car's screen blank indefinitely.
  Now 8 s, then a plain ground, retried.
- *The centring used the visible area*, so the map lurched each time the
  buttons faded. Now the stable area.

**Security:**
- *The exported service* lets in only known hosts, by package and signing
  digest (see "Host validation"). Debug builds accept any host and are never
  published.
- *The `geo:` link is untrusted*: coordinates must be finite and on the
  Earth, the query is cut to 200 characters, control characters dropped, and
  over-long links refused. Only the car session acts on it; opened on the
  phone it only opens the app, since `MainActivity` reads no intent data, so
  no other app can start a trip.
- *The test drive's fixes* reach only the navigator and the car's map: never
  the phone's location services, a run, or anything stored.
- *Nothing is logged with a position in it.* Failures are logged by kind.
- *The car's `PendingIntent`* (opening the car app from the notification) is
  immutable, and names its component.
- *The virtual display* is private (`OWN_CONTENT_ONLY`): nothing else on the
  phone can draw into or read it.
- *The route* still lives only in memory, as on the phone.

**Known, not changed:**
- *A run's voice cues* use the navigation audio usage too, and so are mixed
  as guidance on a car (DD-1 reserves that channel for navigation). Runs and
  drives do not overlap in practice; worth changing if runs ever reach the
  car.

## Host validation

A car app must say which hosts may bind to it. Otherwise any app on the phone
could act as a "car" and read the route.

- **Google's hosts:** the library's own allowlist (`hosts_allowlist_sample`).
- **Gearslip:**
  - package `app.seb3thehacker.gearslip`;
  - release certificate SHA-256 `4cc56ebdd13a54d260eca9b7e2b2ae6b30e2f225bfda8f508f0709edf084948b`.
- **AARE:**
  - package `net.prototux.aare`;
  - release certificate SHA-256 `63ef0de1db2c09bb7fb25ce7ea4adc3538af423b885278b59df2889c7f18286f`.
- **How the two digests were checked:** both were read with
  `apksigner verify --print-certs` from the release APKs on each project's
  GitHub releases (Gearslip 0.4.0-alpha, AARE 1.6.0). Both match what each
  project publishes.
- **Why Gearslip and AARE are named explicitly:**
  - Car App Library 1.8.0-rc01 and later accept a host on a phone only if the
    app's allowlist names it.
  - Before that, any app holding `android.car.permission.TEMPLATE_RENDERER`
    was accepted.
  - Naming them keeps Tracks working when the library is next updated. That
    is the failure Gearslip reports for Spotify and Waze.
- **A self-built Gearslip or AARE** is signed with someone else's key and is
  refused.
- **Debug builds** accept any host, so the Desktop Head Unit and test hosts
  work.

**Car API level:**
- **Minimum 2:** the map action strip, pan and the surface gestures need it.
- **Gearslip** offers level 8 and refuses apps whose minimum is above it.

## Gearslip

Gearslip is the host Tracks is built for first. It hosts templated car
apps as Android Auto does, so Tracks is the same app under all three hosts.
What its guide for app developers (`docs/BUILDING_APPS.md` in the Gearslip
repository) says, and what came of it:

- **The Gearslip SDK** is for apps that are not templated: lists, grids and
  panes described to Gearslip and drawn by it in its own style. Its first
  version lends no surface, and the guide says to write a templated app to
  draw a map. So Tracks stays templated, and uses nothing from the SDK.
- **"Works with Gearslip":** the manifest says so
  (`app.seb3thehacker.gearslip.works_with`), with one sentence about the app
  in the car (`app.seb3thehacker.gearslip.about`, `@string/gearslip_about`). Gearslip lists
  such an app at the top of its recommended apps and marks it on the app's
  page. The guide also offers a badge for the README; adding one is the
  maintainer's call.
- **What it already matched:**
  - the API level: Gearslip offers 8, and Tracks asks for 2 (see "Car API
    level");
  - the areas: under the navigation template, the stable area is the visible
    area less a strip along the bottom for the trip estimate, and the turn
    card floats over the map, as in Android Auto. Tracks centres on the
    stable area and keeps the card's third clear;
  - gestures: click, scroll, fling and scale, never raw touches, all handled
    by the renderer;
  - day and night arrive as a configuration change. The car map is day only
    for now (see "A night map");
  - car hardware is always "unsupported", and nothing depends on it;
  - a navigation app opens by itself on the car's home screen when it was the
    last one used. Nothing to do.
- **What only Gearslip can change:** the size of the trip estimate. Gearslip
  draws it from the three values Tracks sends (time, distance, arrival), and
  in 0.5.0-alpha it draws them large, in a strip of its own.

## Before a Play listing

The code side is above ("Google's quality guidelines"). What is left is the
listing itself (the store entry, screenshots, the review), which is the
maintainer's decision (`mobile/RELEASE.md`), and a night map the maintainer
is happy to turn back on (MR-1 is not met while it is off).

## As built

The code is in `mobile/app/src/main/java/com/tracks/app/car/`:

| File | What it does |
|---|---|
| `TracksCarAppService` | The exported entry point and its host allowlist. |
| `TracksCarSession` | One car connection: wires the phone's `Navigator` and the cached map style to the rest. |
| `CarMapRenderer` | The map on the car's surface (a `VirtualDisplay` holding a `MapView`), the three views and each one's zoom, gestures, and the car's own GPS listener. |
| `CarMapScreen` | The one `NavigationTemplate`: buttons, the turn card, the arrival estimate. |
| `CarGuidance` | `Navigator.State` in the library's terms, the distance rounding, and when to rebuild. |
| `CarNavigation` | Tells the host navigation started or ended, sends the trip, and hears the host's stop and test drive. |
| `CarDestinations`, `GeoRequest` | A destination from the assistant: the link read, searched, routed to, started. |
| `CarPlaceChoice` | The short list a spoken category offers. |
| `CarAutoDrive` | The host's test drive. |
| `core/.../nav/NightStyle` | The night map, from the day style. |
| `nav/NavigationService` | The phone's notification, with the car's extender and `TurnHeadsUp`. |

The turn arrows are the phone's, drawn by `ui/map/ManeuverGlyph` for both
screens, so the phone and the car cannot draw a turn differently.

Open questions that only hardware can answer:

- **Location with the phone locked.** The renderer asks for GPS while the car
  has a map, but the app holds no foreground location service until a trip
  starts (`NavigationService`). Android Auto binds car apps so that they
  count as in use; whether Gearslip and AARE do the same is unknown. If the
  idle map's puck freezes with the phone locked, that is the cause.
- **The map's density and frame rate** on a car screen through a virtual
  display.
- **The hosts' gestures.** Gearslip documents scroll, fling and scale; AARE
  is assumed to send the same.
- **Moving the map to a new surface** (resize, then a new `Presentation`).
  MapLibre's GL view recreates its context when reattached, which should keep
  the style and tiles; if a split screen leaves the map black, the fallback
  is to build it again (one line: always take the rebuild path).
- **Starting guidance from the car** with the phone locked: Android limits
  starting a foreground service from the background. The car's binding
  should allow it; if it does not, the car says "Open Tracks on your phone".
- **The heads-up turn notification** on each host, and how Gearslip and
  AARE draw a `CarAppExtender`.
- **The night style** on a real map, in a dark car, if it is turned back on.

## Verification

- **Unit tests** (Robolectric with `androidx.car.app:app-testing`;
  `app/src/test/.../car/`, `TurnHeadsUpTest`, and `TurnCuesThenTest` and
  `NightStyleTest` in the core):
  - the templates built for each state: idle, first fix pending, guiding,
    re-routing, off the route, arrived, location not allowed, a message;
  - the maneuver mapping and the distances;
  - the card's short words (`DirectionsWordsTest`) and each arrow's ink
    centred in its bitmap, measured on its pixels (`ManeuverGlyphTest`);
  - the camera's padding for a split screen, heading up, odd areas, and the
    turn card's room;
  - the arrow's heading kept at a standstill;
  - the view button's three steps (two with no trip), a view chosen on a
    panned map taking the camera back, each view's zoom kept between drives
    and through recentre, and the whole-route frame (`CarScreenTest`,
    `CarMapRendererTest`);
  - a trip ending by itself after arriving, and when the car goes away near
    the end but not elsewhere (`NavigatorTest`), and arriving in a car park
    (`NavigationSessionTest`);
  - every `geo:` form, and the links refused;
  - a spoken destination from request to trip, and each failure's words;
  - the test drive's position and speed, and the real GPS ignored meanwhile;
  - the turn notification popping up once per turn;
  - the night style's colours.
- **Not yet on hardware.** To try it:
  1. Install a release build.
  2. Install Gearslip or AARE from their GitHub releases, or Android Auto
     with "Unknown sources" turned on in its developer settings.
  3. Connect to a car or to the Desktop Head Unit.
  4. Tracks appears among the navigation apps. Start a trip on the phone, and
     the car shows it.
