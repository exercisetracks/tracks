# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What a long trail entry is: the fields of `Trail`, and how stops are written.

The region files beside this one (north_america.py, europe.py, …) hold the
trails themselves; README.md beside them is the step-by-step for adding one.
This file only describes the shape every entry takes, field by field, so a
contributor can fill one in without reading the build.

Segments
--------
A trail with `stops` is cut at them (trail_segments), so its sections are the
ones hikers plan by rather than however OSM's mappers split it. Each stop is
where a segment begins; the last is where the trail ends. Positions are public
landmarks on the trail (passes, trailheads, towns it walks through), taken
from GNIS or from the ends of OSM's own segment relations, then checked by
cutting the fetched trail and comparing each segment with its official
length: the build logs any that comes out under 3/4 or over 4/3 of it. A
stop with no position is a segment known by name but not mapped in OSM —
listed, not drawn.

Where a trail has no published segments with fixed ends (the CDT, the AT), its
stops are the towns and passes hikers resupply at, grouped by state, which is
how guidebooks divide them.

Trails without stops keep OSM's relations as sections, put in trail order.
Most trails need none: stops are worth adding only where hikers plan by
official segments that OSM's relations do not follow.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.services.trail_segments import Stop

MI = 1.609344


@dataclass(frozen=True)
class Alt:
    """A named alternate: the unused mapped piece that passes `lat, lng`."""
    title: str
    lat: float
    lng: float


@dataclass(frozen=True)
class Trail:
    """One famous trail. Only the first four fields are needed; most entries
    give five (`abbr` too) and stop there."""

    # Permanent. A lowercase slug (letters, digits, hyphens) that names the
    # trail's index file, its logo (backend/trail_logo_defaults/<id>.png) and
    # its identity in every tile. Renaming one orphans all three on every
    # install, so pick it once: the trail's usual short name ("pct",
    # "gr20", "west-highland" style).
    id: str
    # As hikers know it, shown in the trail's detail sheet.
    name: str
    # Matched (case ignored) against the names of OSM's route relations, so it
    # must catch the trail's relations and nothing else. Anchor it with `^`
    # where the name starts the relation's, and end a number with
    # `([^0-9]|$)` so "GR 5" does not also catch "GR 51". The tests check
    # that every trail is found by its own `name`, and that no trail earlier
    # in the list takes it first.
    regex: str
    # The box the trail lies in: (west, south, east, north), in degrees —
    # longitude first, as GeoJSON has it. Only relations inside it count, so
    # a name shared with a trail elsewhere ("Foothills", "Highline") is told
    # apart by it. A little margin is fine; a whole continent is not.
    bbox: tuple[float, float, float, float]
    # The letters on the trail's badge when it has no logo: two to five
    # capitals or digits, and `&` or `-` between them ("PCT", "GR20", "88",
    # "D&L"). The badge's text shrinks at four, so more than five no longer
    # reads. Left empty, they are made from the name.
    abbr: str = ""
    # The trail's line and badge colour, as "#rrggbb". Left empty, one is made
    # from the name, stable from build to build.
    color: str = ""
    # The word before each segment's number in its name, for a trail with
    # `stops`: "Segment" gives "Segment 5 · Kenosha Pass to Gold Hill"; ""
    # leaves the group and number alone ("Colorado 3 · …").
    unit: str = "Section"
    # Where each official segment begins, written with `stop()` below; see
    # Segments above. Leave empty unless the trail has published segments.
    stops: tuple[Stop, ...] = ()
    # Relations whose name matches `main` are the official route; others
    # fetched with it (alternates, old routes) cost more to walk, so the cut
    # follows the official line where both go.
    main: str | None = None
    # Relations to leave out altogether: superseded routes, not alternates.
    exclude: str | None = None
    # Taken off the front of an alternate's relation name ("CDT jrbSC
    # Alternate to Silver City" → "Alternate to Silver City").
    alt_strip: str | None = None
    # Named alternates, each found by a point it passes (`Alt`).
    alternates: tuple[Alt, ...] = ()


def stop(ref, place, lat=None, lng=None, title=None, mi=None, group=None, via=()):
    """Where one official segment begins.

    `ref` is the segment's number or letter ("12", "A"; None for the final
    stop, which only marks where the trail ends), `place` the landmark at its
    start, `lat, lng` that landmark's position (left out for a segment that
    is known but not mapped), `title` the segment's own name if it has one,
    `mi` its official length in miles (checked against the cut, not used to
    draw), `group` the state or province it is listed under, and `via`
    (lat, lng) points the cut must pass between this stop and the next,
    where the trail has two ways round and the official one is the longer.
    """
    return Stop(ref=ref, place=place, lat=lat, lng=lng, title=title,
                km=round(mi * MI, 1) if mi else None, group=group, via=tuple(via))
