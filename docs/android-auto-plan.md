<!--
SPDX-FileCopyrightText: 2026 Hawk Fugagli
SPDX-License-Identifier: AGPL-3.0-or-later
-->
# Android Auto: the plan of record

Tracks on a car's screen. It follows the navigation plan
([navigation-plan.md](navigation-plan.md)), whose guidance was built so that a
car screen would be a second view of it rather than a second navigator.

## Status

Built on the `experimental` branch, December 2026, and covered by unit
tests. Nothing here has run in a car yet; see Verification and "As built".

- [x] Plan (this file)
- [x] The car app: service, session, host allowlist, the map on the car's screen
- [x] Map controls: north up or heading up, zoom, pan, recentre
- [x] Navigation screens: the turn card, the arrival estimate, re-routing, arrival, End
- [x] The trip reported to the car (`NavigationManager`), for an instrument cluster and the host
- [ ] A night map: a dark style, built on the server like the day one
- [ ] Before a Play listing: what Google's review asks of a navigation app (below)

## What the maintainer asked for

- **Gearslip and AARE first; stock Android Auto must also work.** Tracks is
  not on Google Play, so for now it runs under Gearslip or AARE, the open
  phone-side replacements for Android Auto. The same build must work under
  Google's Android Auto once Tracks is on Play.
- **Only the map on the car screen**, and almost nothing else:
  - the map;
  - north up, or heading up and tilted, "first person" like Google Maps;
  - zoom buttons;
  - the navigation screens, modelled on Google Maps.
- **No other features.** There is no search, no library, no places list, no
  settings. A trip is started on the phone, from the directions card, and the
  car shows it.

## How it fits together

All three hosts (Google's Android Auto, Gearslip, AARE) speak the AndroidX Car
App Library protocol. Tracks writes one templated navigation app, and each host
draws it. Gearslip and AARE both host every template, including the navigation
template and the map surface.

```
Navigator.state ──► CarMapScreen (NavigationTemplate: turn card, estimate, buttons)
        │       └─► CarNavigation (NavigationManager: trip, started/ended)
        │
Navigator.state ──► CarMapRenderer (MapLibre on the car's Surface: route, puck, camera)
LocationManager ──┘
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

## The car screen

**The map buttons**, along the map's edge:
- pan (the host's own button);
- zoom in and zoom out;
- **recentre**, once the map has been panned away from the puck.

**The top-right strip:**
- the view button, switching between north up and heading up;
- **End** during a trip.

**The view:**
- **North up:** flat (no tilt). The puck is centred in the visible area.
- **Heading up:** tilted 55°. The map turns with the direction of travel, and
  the puck sits low in the visible area so more of the road ahead shows.
- **Zoom** while following depends on speed:
  - closer at walking and town speeds;
  - wider on a highway.
  - The zoom buttons shift that zoom, and the shift holds until recentre.

**Navigating:**
- **The turn card:** the next maneuver's icon, its distance and its words
  (the same `stepText` the phone banner and voice use).
- **A "then" chip** when the turn after it comes close behind, using the same
  distance bands by mode as the spoken "…, then …".
- **The bottom estimate:** time left, distance left and arrival time.
- **Off the route:** the card shows "Finding a new route" while one is asked
  for, then "Off the route" with which way the line is, if none can be made.
- **At the end:** "You have arrived" and the destination.
- **The trip** is also reported to `NavigationManager`, so the host knows
  Tracks is navigating and a car with an instrument cluster can show the
  turn. The host's "stop navigation" ends the trip.

**What is left out, deliberately:**
- **Destination entry.** Search, saved places and recents are features the
  maintainer does not want on the car screen.
- **Lane guidance.** The routing data has no lanes.
- **Speed limits.** The tiles carry no speed limits Tracks trusts.
- **Car hardware.** Gearslip answers every car-hardware request with
  "unsupported", so nothing may depend on it.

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

## Before a Play listing

None of this is needed for Gearslip or AARE, and none of it is done.

- **Google's review of navigation apps.**
  - The car app quality guidelines expect a navigation app to handle
    navigation intents from the car (`CarContext.ACTION_NAVIGATE` with a
    `geo:` URI, as Assistant sends them).
  - That means making a route on the phone to that point and starting it.
  - The pieces exist (`PhoneDirections`, `Navigator.start`); only the intent
    handling is missing.
  - Check the current guidelines before submitting. They change.
- **A night map** (see Status). The car's host asks for dark mode at night,
  and a white map at night is a glare problem, not a style choice.

## As built

The code is in `mobile/app/src/main/java/com/tracks/app/car/`:

| File | What it does |
|---|---|
| `TracksCarAppService` | The exported entry point and its host allowlist. |
| `TracksCarSession` | One car connection: wires the phone's `Navigator` and the cached map style to the rest. |
| `CarMapRenderer` | The map on the car's surface (a `VirtualDisplay` holding a `MapView`), the follow camera, gestures, and the car's own GPS listener. |
| `CarMapScreen` | The one `NavigationTemplate`: buttons, the turn card, the arrival estimate. |
| `CarGuidance` | `Navigator.State` in the library's terms, the distance rounding, and when to rebuild. |
| `CarNavigation` | Tells the host navigation started or ended, and sends the trip. |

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

## Verification

- **Unit tests** (Robolectric with `androidx.car.app:app-testing`;
  `app/src/test/.../car/`, and `TurnCuesThenTest` in the core):
  - the templates built for each state: idle, first fix pending, guiding,
    re-routing, off the route, arrived;
  - the maneuver mapping;
  - the distances.
- **Not yet on hardware.** To try it:
  1. Install a release build.
  2. Install Gearslip or AARE from their GitHub releases, or Android Auto
     with "Unknown sources" turned on in its developer settings.
  3. Connect to a car or to the Desktop Head Unit.
  4. Tracks appears among the navigation apps. Start a trip on the phone, and
     the car shows it.
