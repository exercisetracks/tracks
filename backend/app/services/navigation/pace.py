# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Expected travel time for the modes a person powers: hiking, cycling, MTB.

BRouter's own times assume one rider and one walker for everybody. Tracks has
the person's own activities, so a route's time is priced from those where
there are enough of them (docs/navigation-plan.md, "Expected travel time"):

    time of a stretch = length × generic pace(grade) × your ratio(grade)
                        ÷ terrain factor(way tags)

- **The generic pace** is a curve of grade alone. Hiking's is Tobler's
  hiking function, the standard for trail times. Cycling's and MTB's come
  from the power balance of a rider holding 150 W, with the rolling
  resistance of tarmac and of dirt; only the curve's shape matters once the
  person's own ratio is applied.
- **The person's ratio** is their moving pace over the generic one, per 2 %
  grade bin, from recent activities of the mode's sports (`pace_model`).
  A bin with little data leans on the ratio over all grades, so one steep
  scramble does not set the pace of every 30 % slope; grades with none take
  their neighbours'.
- **The terrain factor** is the speed on this ground relative to the ground
  the mode's activities are mostly on: tarmac for cycling, dirt for MTB,
  maintained trail for hiking. It comes from the way tags BRouter reports
  for each stretch. A bike is never priced slower than it is pushed.

Without enough activities, hiking falls back to Tobler with terrain
(`tobler`), and cycling and MTB keep BRouter's own times (`brouter`), whose
bike model already prices surfaces. Car and overland always do.

Everything here is plain arithmetic on the BRouter answer and a model, so
the phone (com.tracks.core.nav.RoutePace) prices its offline routes the
same way; spec/fixtures/navigation.json holds the two together. The model
itself is built on the server and sent to the phone.
"""

from __future__ import annotations

import math

from app.services.navigation.steps import haversine_m, tags_per_point

GRADE_BIN = 0.02
# Grades are clamped to these before binning and pricing: steeper ground in
# the data is a barometer glitch, and on a route a cliff edge of the DEM.
MAX_GRADE = {"hiking": 0.6, "cycling": 0.3, "mtb": 0.4}
# Half the window a grade is measured over, on the route and in the data
# alike. Shorter, and the DEM's 30 m cells and a barometer's steps read as
# 40 % ramps.
GRADE_HALF_WINDOW_M = 50.0
PERSONAL_MODES = ("hiking", "cycling", "mtb")

_G = 9.81
_RHO = 1.2
# (watts, kg with bike, rolling resistance, CdA m², top speed m/s, bottom m/s)
_RIDER = {
    "cycling": (150.0, 90.0, 0.006, 0.45, 13.9, 0.8),
    "mtb": (150.0, 95.0, 0.02, 0.55, 10.0, 0.8),
}


def generic_pace(mode: str, grade: float) -> float:
    """Seconds per metre on even ground of this grade."""
    g = max(-MAX_GRADE[mode], min(MAX_GRADE[mode], grade))
    if mode == "hiking":
        # Tobler (1993): 6 e^(-3.5 |g + 0.05|) km/h, fastest a little downhill.
        return 3.6 / (6.0 * math.exp(-3.5 * abs(g + 0.05)))
    watts, mass, crr, cda, top, bottom = _RIDER[mode]
    theta = math.atan(g)
    resist = mass * _G * (crr * math.cos(theta) + math.sin(theta))
    # Power at speed v rises with v wherever v is a solution, so bisection
    # finds the one speed holding `watts`; a fixed count keeps the phone's
    # answer to the bit.
    lo, hi = 0.0, 40.0
    for _ in range(60):
        v = (lo + hi) / 2
        if v * resist + 0.5 * _RHO * cda * v ** 3 > watts:
            hi = v
        else:
            lo = v
    return 1.0 / max(bottom, min(top, (lo + hi) / 2))


def grade_bin(mode: str, grade: float) -> int:
    g = max(-MAX_GRADE[mode], min(MAX_GRADE[mode], grade))
    return int(math.floor(g / GRADE_BIN + 0.5))


_SAC = {"hiking": 1.0, "mountain_hiking": 0.9, "demanding_mountain_hiking": 0.75,
        "alpine_hiking": 0.6, "demanding_alpine_hiking": 0.45, "difficult_alpine_hiking": 0.35}
_PAVED = {"asphalt", "paved", "concrete", "concrete:plates", "concrete:lanes", "chipseal"}
_SETT = {"paving_stones", "sett", "cobblestone", "unhewn_cobblestone", "metal", "wood"}
_FIRM = {"compacted", "fine_gravel"}
_LOOSE = {"gravel", "unpaved", "pebblestone"}
_SOFT = {"dirt", "ground", "earth", "grass", "sand", "mud", "rock", "roots", "grass_paver"}
_TRACKTYPE = {"grade1": 1.0, "grade2": 0.9, "grade3": 0.8, "grade4": 0.7, "grade5": 0.6}
# The slowest a bike is priced at, after every factor: walking it up a slope
# the rider cannot ride. Without it the curve, the ratio and the terrain
# multiply out to 1 km/h on a steep path, slower than anyone pushes.
PUSHING_MPS = 0.7


def terrain_factor(mode: str, tags: dict | None) -> float:
    """Speed on this way relative to the mode's usual ground.

    The factors are mild on purpose. The person's own activities were on
    some mix of ground this cannot see (their positions are encrypted), so
    their ratio already holds part of the surface's cost; strong factors
    would charge a rider for the gravel they ride every week twice over.
    """
    if not tags:
        return 1.0
    highway = tags.get("highway")
    if mode == "hiking":
        return _SAC.get(tags.get("sac_scale"), 1.0)
    surface = tags.get("surface")
    if mode == "cycling":
        if highway == "steps":
            return 0.15
        if surface in _PAVED:
            return 1.0
        if surface in _SETT or surface in _FIRM:
            return 0.9
        if surface in _LOOSE:
            return 0.8
        if surface in _SOFT:
            return 0.7
        if tags.get("tracktype") in _TRACKTYPE:
            return _TRACKTYPE[tags["tracktype"]]
        if highway == "track":
            return 0.8
        if highway in ("path", "footway", "bridleway"):
            return 0.7
        return 1.0
    # MTB: relative to dirt trail, where most of its activities are.
    if highway == "steps":
        return 0.2
    if surface in _PAVED:
        base = 1.3
    elif surface in _SETT or surface in _FIRM:
        base = 1.15
    elif surface in _LOOSE:
        base = 1.05
    elif surface in ("rock", "roots", "mud", "sand"):
        base = 0.8
    else:
        base = 1.0
    scale = tags.get("mtb:scale", "")[:1]
    return base * {"0": 1.0, "1": 0.9, "2": 0.75, "3": 0.55}.get(scale, 0.4 if scale.isdigit() else 1.0)


def route_grades(coords: list[list[float]], along: list[float]) -> list[float]:
    """The grade of each segment, measured over GRADE_HALF_WINDOW_M either
    side of its middle (less at the route's ends)."""
    n = len(coords)
    if n < 2 or any(len(c) < 3 for c in coords):
        return [0.0] * max(0, n - 1)
    total = along[-1]

    def ele_at(s: float, j: int) -> tuple[float, int]:
        # j: a hint, the segment last looked up; s only moves forward per pass.
        while j + 1 < n - 1 and along[j + 1] < s:
            j += 1
        span = along[j + 1] - along[j]
        t = 0.0 if span <= 0 else min(1.0, max(0.0, (s - along[j]) / span))
        return coords[j][2] + (coords[j + 1][2] - coords[j][2]) * t, j

    out = []
    jl = jh = 0
    for i in range(n - 1):
        mid = (along[i] + along[i + 1]) / 2
        lo, hi = max(0.0, mid - GRADE_HALF_WINDOW_M), min(total, mid + GRADE_HALF_WINDOW_M)
        if hi - lo <= 0:
            out.append(0.0)
            continue
        e_lo, jl = ele_at(lo, jl)
        e_hi, jh = ele_at(hi, jh)
        out.append((e_hi - e_lo) / (hi - lo))
    return out


def apply(doc: dict, brouter: dict, model: dict | None) -> None:
    """Replace `doc`'s times with the model's, in place. A model is
    `{"source": "your_pace"|"tobler", "ratio": R, "bins": [[bin, ratio], …]}`;
    None (or a mode the model does not price) keeps BRouter's times."""
    mode = doc["mode"]
    if model is None or mode not in PERSONAL_MODES:
        return
    coords = doc["geometry"]["coordinates"]
    n = len(coords)
    if n < 2:
        return
    props = brouter["features"][0].get("properties") or {}
    tags = tags_per_point(props.get("messages") or [], coords)
    along = [0.0] * n
    for i in range(1, n):
        along[i] = along[i - 1] + haversine_m(coords[i - 1], coords[i])
    grades = route_grades(coords, along)
    times = _times(mode, along, grades, tags, model)

    steps = doc["steps"]
    for k, step in enumerate(steps):
        end = steps[k + 1]["at"] if k + 1 < len(steps) else step["at"]
        step["duration_s"] = round(times[end] - times[step["at"]], 1)
    doc["summary"]["duration_s"] = round(times[-1], 1)
    doc["summary"]["duration_source"] = model["source"]


def _times(mode: str, along: list[float], grades: list[float], tags: list, model: dict) -> list[float]:
    """Seconds to reach each point, segment by segment."""
    ratios = {int(b): float(r) for b, r in model.get("bins") or []}
    overall = float(model.get("ratio") or 1.0)
    times = [0.0] * len(along)
    for i in range(len(along) - 1):
        g = grades[i]
        speed = terrain_factor(mode, tags[i]) / (generic_pace(mode, g) * ratios.get(grade_bin(mode, g), overall))
        if mode != "hiking":
            speed = max(PUSHING_MPS, speed)
        times[i + 1] = times[i] + (along[i + 1] - along[i]) / speed
    return times


# Tobler with terrain: the hiking fallback, needing no activities.
TOBLER = {"source": "tobler", "ratio": 1.0, "bins": []}
# The bikes' fallback for a saved track, which has no BRouter time to keep:
# the generic rider on the generic curve.
TYPICAL = {"source": "typical", "ratio": 1.0, "bins": []}

# A saved track's sport, as the pace modes know it. Sports no model prices
# (running, paddling, "generic") get no expected time rather than a wrong one.
SPORT_MODES = {
    "hiking": "hiking", "walking": "hiking", "mountaineering": "hiking",
    "cycling": "cycling", "road_cycling": "cycling", "gravel_cycling": "cycling", "e_biking": "cycling",
    "mountain_biking": "mtb", "mtb": "mtb",
}


def profile_seconds(points: list[dict], mode: str, model: dict | None) -> float | None:
    """A saved track's expected time, from its height profile
    (route_profile.build_profile's points) rather than its line.

    The profile is resampled and checked against the DEM, where an imported
    line's own heights are often a barometer's noise or missing, and it is
    what the phone holds of every track, so both price the same input. The
    ground under a saved track is unknown, so it is priced as even ground of
    its grade: the person's ratio carries their usual mix of surfaces.
    """
    if mode not in PERSONAL_MODES or len(points) < 2:
        return None
    model = model or (TOBLER if mode == "hiking" else TYPICAL)
    along = [float(p.get("d_km") or 0.0) * 1000 for p in points]
    eles = [p.get("ele_m") for p in points]
    known = [e for e in eles if e is not None]
    if known:
        # Gaps (off the DEM) take the last height seen: flat across them.
        last = known[0]
        filled = []
        for e in eles:
            last = e if e is not None else last
            filled.append([0.0, 0.0, float(last)])
        grades = route_grades(filled, along)
    else:
        grades = [0.0] * (len(points) - 1)
    return round(_times(mode, along, grades, [None] * len(points), model)[-1], 1)


def expected_for_track(db, user_id: int, sport: str | None, profile: dict | None) -> dict | None:
    """`{mode, duration_s, duration_source}` for a saved track, or None when
    its sport has no pace or it has no profile."""
    from app.services.navigation import pace_model
    mode = SPORT_MODES.get(sport or "")
    points = (profile or {}).get("points") or []
    if mode is None or len(points) < 2:
        return None
    model = pace_model.model_for(db, user_id, mode)
    seconds = profile_seconds(points, mode, model)
    if seconds is None:
        return None
    source = (model or (TOBLER if mode == "hiking" else TYPICAL))["source"]
    return {"mode": mode, "duration_s": seconds, "duration_source": source}
