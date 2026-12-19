<!--
SPDX-FileCopyrightText: 2026 Hawk Fugagli
SPDX-License-Identifier: AGPL-3.0-or-later
-->

# Adding a long trail

The map's long-trails layer draws the famous trails listed in this folder,
one file per region. Adding one is a single line of Python and one command;
no other code, no database change and no map data in the repository. Each
server fetches the trail from OpenStreetMap itself.

| File | Holds |
|---|---|
| `north_america.py`, `europe.py`, `asia.py`, `oceania.py`, `south_america.py`, `africa.py` | The trails, one `Trail(...)` per trail |
| `model.py` | What each field of `Trail` means |
| `../trail_osm.json` | Each trail's OSM relation ids, written by a script (step 4) |
| `backend/trail_logo_defaults/<id>.png` | Logos, for trails that have one (optional) |

[docs/long-trails.md](../../../../docs/long-trails.md) explains how the build
fetches, cuts and draws trails. You don't need it to add one.

## Is the trail a good fit?

The trail should be one that hikers travel to walk, mapped in OSM as a hiking
route relation (`route=hiking` or `route=foot`) under its own name. Search
for its name on [openstreetmap.org](https://www.openstreetmap.org): the
result should be a *relation* that draws the whole trail, or a few
relations whose names start the same way (one per section).

A trail that OSM maps as dozens of disconnected pieces, or only partly,
draws as dozens of disconnected pieces. Fixing it in OSM first is better
than adding it broken: one trail has already been removed from this list
for that.

## Step by step

1. **Pick the region file** where the trail starts, and add a line at the
   end of its `TRAILS`:

   ```python
   Trail("wicklow", "Wicklow Way", r"^Wicklow Way", (-6.7, 52.6, -6.1, 53.3), "WKW"),
   ```

   That line, from `europe.py`, is all most trails need: id, name,
   pattern, box, badge letters.

2. **Choose the id** (`"wicklow"`). It is permanent: it names the logo
   file, the trail's index file and the trail in every map tile on every
   install, so it can never be renamed. Use lowercase letters, digits and
   hyphens, from the trail's usual short name.

3. **Write the pattern and the box.**
   - The pattern (`regex`) is matched against OSM relation names, case
     ignored. Copy the name exactly as OSM writes it, start it with `^`,
     and replace any character that varies (an apostrophe, a dash) with a
     `.`. If a number ends the name, add `([^0-9]|$)` so `GR 5` does not
     also catch `GR 51`.
   - The box (`bbox`) is `(west, south, east, north)` in degrees, **longitude
     first**. Western longitudes and southern latitudes are negative. Leave
     a little margin around the trail, no more. Its only job is to tell
     apart trails that share a name: there are Foothills Trails in two
     states.

4. **Look up its OSM relations**, with the development stack running:

   ```bash
   docker exec -e PYTHONPATH=/app -w /app backend \
       python -m app.scripts.trail_ids <id>
   ```

   This writes the trail's ids into `trail_osm.json`; commit that change
   with your line. If it prints `nothing found`, the pattern or box does
   not match OSM yet. If it prints more than three top relations, the
   pattern is catching feeder paths: make it narrower, or leave them out
   with `exclude`. A trail with no ids is still built, found by its
   pattern inside its box, only more slowly.

5. **Run the registry tests:**

   ```bash
   docker exec backend pytest tests/test_services/test_trail_registry.py tests/test_services/test_trail_emblems.py
   ```

   They catch the usual slips, and each failure says what to change:
   - a box written latitude first, or a longitude missing its minus sign;
   - a pattern that does not find the trail's own name, or that another
     trail earlier in the list takes first;
   - an id that is not a slug, or is already used;
   - a colour that is not `#rrggbb`;
   - badge letters that don't fit the badge.

6. **Optional: a colour and a logo.** `color="#2f5d34"` sets the trail's
   line and badge colour; without it, a colour is made from the name.
   For a logo, see "Logos" in docs/long-trails.md: a 96 px PNG named
   `<id>.png` in `backend/trail_logo_defaults/`, with its holder added to
   `REUSE.toml`. Without a logo, the badge is a shield in the trail's
   colour with its letters.

Open the pull request with the region file and `trail_osm.json`. Servers
draw the new trail at their next long-trails build, which runs once a month
(or sooner, when a release raises `ROUTES_FORMAT`).

## Official segments (optional)

By default a trail's sections are its OSM relations, in trail order.
Some trails are planned by published segments that OSM's relations don't
follow, such as the Colorado Trail's 28 segments or the Arizona Trail's 43
passages. Those are cut at `stops`: see the curated trails at the top of
`north_america.py` for examples, "Segments" in `model.py` for the rules, and
"Adding or fixing stops" in docs/long-trails.md for checking a cut with
`app.scripts.trail_cut`. Stops are public landmarks (passes, trailheads,
towns on the trail), never anything personal.

## Removing a trail

1. Delete its line from the region file.
2. Delete its entry from `trail_osm.json`. A test fails until you do.
3. Delete its logo, if it has one, and that logo's entry in `REUSE.toml`.
   A test fails on a logo that belongs to no trail.

Each server drops the trail at its next monthly build.
