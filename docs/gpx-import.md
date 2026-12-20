<!--
SPDX-FileCopyrightText: 2026 Hawk Fugagli
SPDX-License-Identifier: AGPL-3.0-or-later
-->

# GPX import

What Tracks makes of a GPX file, on the web and on the phone, and what it
leaves behind. The phone reads GPX itself, offline, so the same file has to
give the same tracks and places on both sides. That rule shapes everything
below.

## Where the code is

| Piece | Where |
|---|---|
| Server reader and planner | `backend/app/services/gpx_import.py` |
| Server route (web import) | `POST /api/maps/import` in `backend/app/routes/courses_api/tracks.py` |
| Phone reader and planner | `mobile/core/.../gpx/GpxImport.kt`, with its own XML reader `gpx/Xml.kt` |
| Phone filing | `LocalMapItems.importPlan`, called from `MapToolsViewModel.importTrack` |
| Words a file may use (icons, symbols, colours, turn cues, limits) | `spec/gpx_import.yaml`, generated into both by `spec/codegen.py` |
| Shared goldens | `spec/fixtures/gpx_import.json`, written by `spec/make_gpx_import_fixtures.py` |

The fixture records the server's plan for each synthetic file. The phone's
`GpxImportFixtureTest` must produce the same plan, and `test_gpx_import.py`
re-runs the server against the fixture. To change behaviour:

1. Change both readers.
2. Regenerate the fixture
   (`docker exec backend python /spec/make_gpx_import_fixtures.py > spec/fixtures/gpx_import.json`).
3. Check that both suites pass.

The old `POST /api/courses/import` still accepts a GPX and keeps its first
track. It uses the same reader.

## What a file becomes

- **Tracks.** Each `<trk>` with at least two readable points becomes a track,
  with its segments joined into one line. A file's `<rte>` routes are used
  only when it has no such track: a file with both usually holds the same way
  twice, as the plan and as the recording.
- **Places.** Each `<wpt>` becomes a place, with one exception: when the file
  also has a line, waypoints whose `sym` or `type` is a turn cue (Left,
  Right, Straight, U-turn…, listed under `cues` in the yaml) are dropped.
  Course exporters write a waypoint at every turn, and those turns are part
  of the line, not places. A file made only of waypoints keeps them all,
  whatever they are called.
- **A single point.** A file whose only content is one track point becomes a
  place.
- **Collections.** If a file produces more than one item, everything goes into a
  new collection named after the file: its `<metadata><name>`, or the root
  `<name>` in GPX 1.0, or else the file name without its extension.
- **Names.** An unnamed item takes the file's name. When several items are
  unnamed, they are numbered (`Weekend 1`, `Weekend 2`). Names are cut to 80
  characters.

## Fields that are kept

| GPX | Becomes |
|---|---|
| `name` | name |
| `desc`, `cmt` | notes: desc first, then cmt. A part that only repeats the name or the other part is skipped. HTML is reduced to plain text (`<br>` and `</p>` become line breaks; other tags are removed). |
| `link` (1.1), `url` + `urlname` (1.0) | notes, one line each: `text: href` |
| metadata `desc` | the notes of a file's only track, if that track has none of its own |
| `ele` | elevation, per point and per place |
| track `type` | sport, through the activity sport classifier (`Ride` → cycling, `trail_running` → running). Unknown types become hiking. |
| `sym`; OsmAnd `<osmand:icon>` | place icon (see the next section) |
| Garmin `<gpxx:DisplayColor>`; any `<…:color>` hex (gpx_style, OsmAnd, `#AARRGGBB`) | colour; the first one in the file wins. Garmin colour names are converted to the map's own tones. `Transparent` has no colour, so the next one is used. |

Notes are cut to 4000 characters: the limit for notes on any track or place.

Symbols are matched loosely. A symbol is lowercased, and every run of
characters that aren't letters or digits becomes a single space. The result is
looked up as a whole (`drinking water`), then again without its first word.
That second lookup is how OsmAnd's `amenity_toilets` and `tourism_viewpoint`
are recognised. Anything not recognised gets the plain marker.

## What is left behind

- **Time, heart rate, cadence, power, temperature, speed** and every other
  per-point extension. A track in Tracks is a line to follow, not a record
  of an outing. A recorded activity comes in through activity upload
  (FIT), not this route.
- **Route-point detail** such as Garmin `<gpxx:rpt>` shaping points and
  per-point names and symbols.
- **Every other extension.** Only colour and OsmAnd's icon are read.
- **Turn cues** in a file that has a line (see "What a file becomes").
- **Items past the limits**: 200 tracks and 2000 places per file. The
  import reports how many were dropped.

## Export

Tracks writes back what it reads, so a file exported from Tracks and imported
again keeps:

- notes, as `desc`;
- sport, as `type`;
- a track's colour, as gpx_style's line colour;
- a place's icon, as `sym` (omitted for the plain marker);
- a place's colour, as `osmand:color`.

The exporters are `frontend/src/pages/maps/utils/gpx.js`, `mapItems.js` and
the phone's `ui/map/Gpx.kt`.

## Reading untrusted files

GPX files come from anywhere: downloads, email, other apps sharing into
Tracks. Both readers:

- **Refuse any file with a DOCTYPE.** Without one, no entity can be declared,
  so neither external entities nor nested expansion ("billion laughs") can
  happen. GPX never needs a DTD. An undeclared entity is an error.
- **Refuse malformed XML**: mismatched or unclosed tags, a bare `&`, or text
  outside the root element. The phone's reader is strict on purpose. If it
  were lenient, it would make tracks on the phone from files the server
  refuses.
- **Decode as XML does.** A byte order mark comes first (UTF-8, UTF-16),
  then the declared encoding (UTF-8, ASCII, Latin-1, Windows-1252),
  otherwise UTF-8. Malformed UTF-8 and other encodings are refused, rather
  than producing replacement characters in place names.
- **Skip unreadable points rather than guessing.** A coordinate is read only in
  plain decimal or exponent form (no `NaN`, `Infinity` or `1_000`) and inside
  the valid range. Elevation follows the same rule. Python and Kotlin each
  accept more than this by default, and the two don't agree on what.

On Android, Tracks appears in "Open with" and "Share" for GPX files
(`AndroidManifest.xml`, `MainActivity.takeFiles`). Any app can therefore hand
Tracks a file. The worst it can do is add items to the library, and the import
notice reports them. Tracks reads only `content:` links, never `file:` paths.
It reads at most 64 MB per file, and sends nothing to the server except a
`.fit` course, which it cannot read itself.
