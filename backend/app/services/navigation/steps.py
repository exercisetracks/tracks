# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""BRouter's answer → the directions document (docs/navigation-plan.md).

Two producers make this document: the server, from its BRouter, and the phone,
from its own copy of the same engine when it has no signal. The phone's port
(com.tracks.core.nav.DirectionSteps) is held to this one by
spec/fixtures/navigation.json, so everything here is plain arithmetic on the
BRouter JSON, with no tuning a port could drift from:

- **Steps** come from BRouter's voice hints (`voicehints`, asked for with
  `timode`), each `[geometry index, command, roundabout exit, distance,
  angle]`. The command codes are btools.router.VoiceHint's. A step's maneuver
  is named in the vocabulary of Android's Car App Library (`Maneuver`), so a
  car screen can draw it without a second mapping later.
- **Distances** are measured on the geometry, not taken from the hints,
  which round to the metre and leave the last leg out.
- **Roads** (class and surface) come from BRouter's `messages`: one row per
  stretch of identical way tags, ending at the row's point. Names are not in
  BRouter's data at all; they are added afterwards from the map's tiles.
- **Times** are BRouter's own (`times`, seconds from the start at each point),
  which the travel-time pass may replace for the modes a person powers.
- **A roundabout's angle** is measured on the geometry ([roundabout_turn]),
  not taken from the hint. BRouter's number there is the turning summed
  round the ring (measured 2026-12-24 on 30 roundabouts: straight-on exits
  came back as -107 to -207), so an icon drawn from it sent a driver going
  straight on off to the left. Its exit number is signed as well, negative
  for a ring driven clockwise; the document keeps it positive.
"""

from __future__ import annotations

import math

# btools.router.VoiceHint command → Car App Library maneuver type.
_MANEUVERS = {
    1: "straight",
    2: "turn_left",
    3: "turn_slight_left",
    4: "turn_sharp_left",
    5: "turn_right",
    6: "turn_slight_right",
    7: "turn_sharp_right",
    8: "keep_left",
    9: "keep_right",
    10: "u_turn_left",
    11: "u_turn_right",
    13: "roundabout",
    14: "roundabout",
    15: "u_turn_left",
    17: "off_ramp_left",
    18: "off_ramp_right",
}
# Roundabout left (14) is the one driven clockwise: left-hand traffic.
_CLOCKWISE = {14}
# Off route (12) and beeline (16) are BRouter's own states, not directions;
# end (100) is the arrival this builder adds itself.
_SKIPPED = {12, 16, 100}

_EARTH_M = 6371000.0

# The tag that marks a ring's ways, and how far along each road its heading
# is taken: far enough to step off the curve of the entry and the flare of
# the exit, near enough to be the road the driver is on.
_RING = {"roundabout", "circular"}
_APPROACH_M = 20.0


def haversine_m(a: list[float], b: list[float]) -> float:
    """Metres between two [lng, lat] points. The phone uses this same formula
    and radius, so the two producers' distances agree to the centimetre."""
    lat1, lat2 = math.radians(a[1]), math.radians(b[1])
    dlat = lat2 - lat1
    dlng = math.radians(b[0] - a[0])
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlng / 2) ** 2
    return 2 * _EARTH_M * math.asin(min(1.0, math.sqrt(h)))


def build_document(brouter: dict, mode: str) -> dict:
    """The directions document for one BRouter answer (a FeatureCollection)."""
    feature = brouter["features"][0]
    props = feature.get("properties") or {}
    coords = [list(c) for c in feature["geometry"]["coordinates"]]
    n = len(coords)

    along = [0.0] * n
    for i in range(1, n):
        along[i] = along[i - 1] + haversine_m(coords[i - 1], coords[i])

    times = [float(t) for t in props.get("times") or []]
    if len(times) != n:
        times = []
    roads = _roads(props.get("messages") or [], coords)
    tags = tags_per_point(props.get("messages") or [], coords)

    marks = [(0, {"type": "depart"})]
    for hint in props.get("voicehints") or []:
        at, command, exit_number = int(hint[0]), int(hint[1]), int(hint[2])
        if command in _SKIPPED or command not in _MANEUVERS or not 0 < at < n - 1:
            continue
        maneuver = {"type": _MANEUVERS[command]}
        if command in (13, 14):
            maneuver["exit"] = abs(exit_number)
            maneuver["clockwise"] = command in _CLOCKWISE
            turn = roundabout_turn(coords, tags, at)
            if turn is not None:
                maneuver["angle"] = turn
        elif len(hint) > 4:
            maneuver["angle"] = round(float(hint[4]))
        marks.append((at, maneuver))
    marks.append((n - 1, {"type": "arrive"}))

    steps = []
    for k, (at, maneuver) in enumerate(marks):
        end = marks[k + 1][0] if k + 1 < len(marks) else at
        step = {
            "maneuver": maneuver,
            "at": at,
            "distance_m": round(along[end] - along[at], 1),
            # A copy each: names are added per step afterwards.
            "road": dict(roads[at]) if roads[at] and maneuver["type"] != "arrive" else None,
        }
        if times:
            step["duration_s"] = round(times[end] - times[at], 1)
        steps.append(step)

    eles = [c[2] for c in coords if len(c) > 2]
    ascent = _int(props.get("filtered ascend"))
    if ascent is None:
        ascent = round(sum(max(0.0, b - a) for a, b in zip(eles, eles[1:])))
    # BRouter reports only the filtered climb; the filtered descent is the
    # same climb less the net rise, which is exact for any filter that does
    # not depend on direction.
    descent = round(ascent - (eles[-1] - eles[0])) if len(eles) >= 2 else 0

    total_time = times[-1] if times else _float(props.get("total-time"))
    return {
        "mode": mode,
        "geometry": {"type": "LineString", "coordinates": coords},
        "summary": {
            "distance_m": round(along[-1], 1) if n else 0.0,
            "duration_s": round(total_time, 1) if total_time is not None else None,
            "duration_source": "brouter",
            "ascent_m": ascent,
            "descent_m": max(0, descent),
        },
        "steps": steps,
    }


def roundabout_turn(coords: list[list[float]], tags: list[dict | None], at: int) -> int | None:
    """The turn a roundabout makes, from the road in to the road out, in
    degrees (negative is left, 0 straight on); None when the ring cannot be
    told from the route.

    The hint sits on the ring's first point (every one of the 30 measured).
    The ring runs on while its ways carry `junction=roundabout`; each road's
    heading is taken over its last (or first) _APPROACH_M. Without the tags,
    or with the route starting or ending on the ring, there is no honest
    number, and the icon spaces the exit by its count instead."""
    n = len(coords)

    def ring(j: int) -> bool:
        t = tags[j] if 0 <= j < n - 1 else None
        return bool(t) and t.get("junction") in _RING

    start = next((j for j in (at, at + 1, at - 1) if ring(j)), None)
    if start is None:
        return None
    while start > 0 and ring(start - 1):
        start -= 1
    end = start
    while end < n - 1 and ring(end):
        end += 1
    if start == 0 or end >= n - 1:
        return None
    i = start
    while i > 0 and haversine_m(coords[i], coords[start]) < _APPROACH_M:
        i -= 1
    k = end
    while k < n - 1 and haversine_m(coords[end], coords[k]) < _APPROACH_M:
        k += 1
    lat = coords[start][1]
    turn = _bearing(coords[end], coords[k], lat) - _bearing(coords[i], coords[start], lat)
    return round((turn + 180.0) % 360.0 - 180.0)


def _bearing(a: list[float], b: list[float], lat: float) -> float:
    """Degrees clockwise from north, on a flat map at [lat]: exact enough
    over the few metres it is used across."""
    c = math.cos(math.radians(lat))
    return math.degrees(math.atan2((b[0] - a[0]) * c, b[1] - a[1]))


def tags_per_point(messages: list, coords: list[list[float]]) -> list[dict | None]:
    """The way tags of the stretch leaving each geometry point, from the
    message row whose stretch contains the segment after it. Points on one
    stretch share one dict."""
    n = len(coords)
    out: list[dict | None] = [None] * n
    if len(messages) < 2 or n == 0:
        return out
    header = messages[0]
    try:
        ilng, ilat, itags = header.index("Longitude"), header.index("Latitude"), header.index("WayTags")
    except ValueError:
        return out
    keys = [(round(c[0] * 1e6), round(c[1] * 1e6)) for c in coords]
    start = 0
    for row in messages[1:]:
        try:
            key = (int(row[ilng]), int(row[ilat]))
        except (ValueError, IndexError):
            continue
        end = next((j for j in range(start + 1, n) if keys[j] == key), None)
        if end is None:
            continue
        tags = dict(t.split("=", 1) for t in (row[itags] or "").split() if "=" in t)
        for i in range(start, end):
            out[i] = tags
        start = end
    # The last point leaves on nothing; anything after the last matched row
    # (none, from a well-formed answer) keeps the last stretch seen.
    for i in range(start, n - 1):
        out[i] = out[i - 1] if i > 0 else None
    return out


def _roads(messages: list, coords: list[list[float]]) -> list[dict | None]:
    """The road (class and surface) leaving each geometry point."""
    made: dict[int, dict] = {}
    out = []
    for tags in tags_per_point(messages, coords):
        if tags is None:
            out.append(None)
            continue
        road = made.get(id(tags))
        if road is None:
            road = made[id(tags)] = _road(tags)
        out.append(road)
    return out


def _road(tags: dict) -> dict:
    return {
        "class": tags.get("highway") or ("ferry" if tags.get("route") == "ferry" else None),
        "surface": tags.get("surface"),
        "name": None,
        "ref": None,
    }


def _int(v) -> int | None:
    try:
        return int(round(float(v)))
    except (TypeError, ValueError):
        return None


def _float(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None
