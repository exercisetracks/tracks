<!--
SPDX-FileCopyrightText: 2026 Hawk Fugagli
SPDX-License-Identifier: AGPL-3.0-or-later
-->

# Long trails

The map's long-distance trails layer: which trails it shows, how each is cut
into the sections hikers know, and how both clients draw a trail's emblem.

## Where things are

| Piece | File |
|---|---|
| The list of famous trails, their stops and colours | `backend/app/services/trail_registry.py` |
| Cutting a trail at its stops | `backend/app/services/trail_segments.py` |
| The build: fetch, merge, cut, tile, index | `backend/app/services/global_routes.py`, `route_hierarchy.py` |
| A trail's identity in the tiles (`trail_id`, `color`, `abbr`) | `backend/app/services/route_registry.py` |
| Logos, and serving them | `backend/trail_logo_defaults/<id>.png`, `backend/app/routes/trail_logos.py` |
| The detail sheet's data | `backend/app/routes/routes_api.py` (`/api/maps/route/<id>`) |
| Web: emblem expressions, badge drawing, detail sheet | `frontend/src/pages/maps/trailLogos.js`, `trailBadge.js`, `components/RouteDetailPanel.jsx` |
| Phone: badge drawing and logos | `mobile/app/.../ui/map/TrailEmblems.kt` |

## How a build runs

`build_global_routes` fetches every registry trail from Overpass by its
`regex` inside its `bbox`, then sweeps the rest of the US for long national
and regional routes, which keep their OSM names and get no logo. Each trail
is merged into one and cut into sections.

The fetches are spread over the Overpass mirrors (`overpass_client.spread`),
one query at a time on each. A fetch that fails goes to another mirror, and
one left waiting on a slow mirror for 90 s is sent to an idle one too. The
first crawl takes half an hour to an hour, depending on how many mirrors are
healthy.

Each fetch is kept, gzipped, in `.routes-build/` on the map volume, and
reused by any build in the next 30 days. So a build after a code change or
a `ROUTES_FORMAT` bump re-cuts and re-tiles in a minute or two, and a trail
added to the registry is the only one fetched. A fetch older than that is
made again. If it fails, the old copy is used rather than losing the trail.
Changing a trail's `regex` or `bbox` fetches it again, and copies no build
used are dropped. A map-data reset forgets them all. Elevation profiles are
carried over for sections whose line did not change.

The result is `master_routes.pmtiles`, plus one JSON file per trail in
`map-data/routes/` holding its sections for the detail sheet. Those files are
written to `routes.building/` and swapped in only when the archive is, so the
trails on the map can still be opened while the next build runs.

`ROUTES_FORMAT` in `global_routes.py` is written beside the archive. Raise it
when the tiles or index change shape: a server finding an older format
rebuilds at startup.

## Sections

A trail with `stops` in the registry is cut at them. All its mapped ways go
into one graph, gaps of up to 25 km are bridged (and not counted), each stop
snaps to the nearest point of the line, and each section is the shortest walk
between consecutive stops. Relations not named by the trail's `main` pattern
cost three times their length, so an official line is followed where a shorter
alternate runs beside it (the CDT's Gila River route).

What no section walked becomes the trail's alternates. They are named from the
registry's `alternates` points, or else from the OSM relation they came in
(cleaned by `alt_strip`), or else "near <stop>". Spurs of the trail's own
relations shorter than 10 km are dropped.

Every trail is labelled in one style: `<group> <unit> <ref> · <title>`, as in
"California Section A · Campo to Warner Springs", "Segment 5 · Long Gulch to
Kenosha Pass", or "Passage 1 · Huachuca Mountains". A stop with no position
is a section that exists but is not in OpenStreetMap (the Hayduke's first
eight). It is listed, marked unmapped, and not drawn.

A trail without stops lists its OSM relations as sections, chained into trail
order. Relations whose name says they are an alternate, variant, bypass or
diversion are listed after the main line.

### Adding or fixing stops

Stops are public landmarks on the trail: passes, trailheads, and towns it walks
through, taken from GNIS or from the ends of OSM's own segment relations.
Never use anything personal. Give each stop its official length (`mi=`)
where one is published, then run:

    docker exec -e PYTHONPATH=/app -w /app backend \
        python -m app.scripts.trail_cut <trail id>

It prints each section's mapped length against the official one, any stop that
snapped far from the line, and the alternates. A section under 3/4 or over 4/3
of its official length usually means a boundary is on the wrong side of a
junction. The build logs the same warning.

## Adding a trail

1. Check that OSM has it, and under what name: the names its relations use
   decide the regex. Avoid patterns that catch other routes: `GR ?5([^0-9]|$)`,
   not `GR ?5`.
2. Add a `Trail(...)` to `TRAILS` in its region. The `id` is permanent: it
   names the trail's index file, its logo and its identity in the tiles. A
   name that also belongs to another trail somewhere else (Foothills, Highline)
   is told apart by `bbox`.
3. `tests/test_services/test_trail_registry.py` checks that the id is a slug,
   that the trail is found by its own name, and that no other trail's pattern
   takes it first.

## Logos

`backend/trail_logo_defaults/<id>.png` holds 96 px squares, one per trail
that has an emblem. They are served straight from the image. A file in
`map-data/trail_logos/` overrides or adds one without a release. Most are the
trail organisations' own marks, used by the maintainer's decision to name each
trail on a non-commercial map. REUSE.toml names each holder, and
`LICENSES/LicenseRef-TrailMark.txt` says how a holder has one removed. Where
a trail is waymarked by a convention rather than a logo, the convention is
drawn instead: the GR's white-over-red bar, or the National Trail acorn
(public domain).

To add a logo, fit it into a transparent 96 px square with the emblem
filling about 88 px, name it for the trail's id, and add its holder to
REUSE.toml. `test_every_bundled_logo_belongs_to_a_trail` fails on a file
named for no trail.

Both clients draw the emblem the same way. The style names an icon that no
sprite holds: `traillogo-<id>|<color>|<abbr>` for a registry trail, and
`tlbadge|<color>|<abbr>` for any other. The missing-image handler draws a
lettered shield in the trail's colour at once. If the server's
`/api/maps/trail-logos` manifest lists the trail, it then fetches the logo
and swaps it in. A phone without a server keeps the shields.
