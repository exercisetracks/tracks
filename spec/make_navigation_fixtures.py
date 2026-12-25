# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Baseline the directions documents both producers build from BRouter.

Each case is a BRouter answer (the input) and the document
``app.services.navigation.steps.build_document`` makes of it (the expected
output). The phone's port (com.tracks.core.nav.DirectionSteps) replays
every input and must produce the same document; the backend's suite checks
the Python still does.

The inputs are real BRouter 1.7.10 answers over public ground in the
Dolomites (Cortina d'Ampezzo and the passes above it), never the maintainer's
areas, plus one hand-made answer that reaches the rules real ones rarely do
(a clockwise roundabout, a beeline hint, a hint on the last point, no times).

The `names` section holds street naming (app.services.navigation.names) to
the same standard: invented road lines laid along two of the recorded routes,
and the name and ref each step must get from them. The lines are made here,
not read from tiles, so the fixture names no real street and each one tests
a rule: a crossing street at every turn (wrong bearing), a parallel street
30 m off (out of reach), an unnamed line nearer than a named one (unnamed
wins), and a ref with no name (kept, as a motorway's is).

The `pace` section holds travel times (app.services.navigation.pace): each
recorded route of a mode a person powers, priced with an invented pace model
(never a real person's) and with the hiking fallback, and the times that
come out. `curves` samples the generic pace curves for a port to check
first. `profiles` holds saved tracks' expected times
(pace.profile_seconds): an invented height profile, with a gap, priced per
mode with the invented models and the fallbacks. `tiles` holds the MVT
reading names and closed areas rest on.

Recomputing the expected documents needs only Python:

    python3 spec/make_navigation_fixtures.py

Recording the inputs again needs a BRouter holding the E10_N45 cell and the
profiles in brouter/profiles/ (the release's alongside):

    python3 spec/make_navigation_fixtures.py --fetch http://127.0.0.1:17788
"""

from __future__ import annotations

import copy
import json
import math
import sys
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "backend"))
sys.path.insert(0, "/app")

from app.services.navigation import names, pace  # noqa: E402
from app.services.navigation.steps import build_document  # noqa: E402

OUT = HERE / "fixtures" / "navigation.json"

CORTINA = (12.136, 46.540)
PASSO_GIAU = (12.054, 46.483)
TOFANA_DI_ROZES = (12.0469, 46.5375)

REAL = [
    ("car over a pass, through a roundabout", "car", "tracks-car", [CORTINA, PASSO_GIAU], {}),
    ("cycling off the main road", "cycling", "tracks-cycling", [CORTINA, PASSO_GIAU], {}),
    ("mtb on tracks and paths", "mtb", "tracks-mtb", [CORTINA, PASSO_GIAU], {}),
    ("hiking to an alpine summit", "hiking", "tracks-hiking", [CORTINA, TOFANA_DI_ROZES], {}),
    ("overland with 4x4 tracks open", "overland", "tracks-overland", [CORTINA, PASSO_GIAU],
     {"profile:allow_4x4": "1"}),
]

# Hand-made: four points, hints at the ends (dropped), a beeline (dropped), a
# clockwise roundabout, and no times (no durations).
HANDMADE = {
    "type": "FeatureCollection",
    "features": [{
        "type": "Feature",
        "properties": {
            "track-length": "330", "filtered ascend": "4", "total-time": "60",
            "voicehints": [[0, 2, 0, 10.0, -90], [1, 14, 2, 100.0, 150], [2, 16, 0, 100.0, 0],
                           [3, 5, 0, 0.0, 90]],
            "messages": [
                ["Longitude", "Latitude", "Elevation", "Distance", "CostPerKm", "ElevCost",
                 "TurnCost", "NodeCost", "InitialCost", "WayTags", "NodeTags", "Time", "Energy"],
                ["-150001000", "40000000", "100", "85", "1000", "0", "0", "0", "0",
                 "highway=residential", "", "10", "0"],
                ["-149999000", "40001000", "104", "245", "1000", "0", "0", "0", "0",
                 "highway=track surface=gravel tracktype=grade2", "", "60", "0"],
            ],
        },
        "geometry": {"type": "LineString", "coordinates": [
            [-150.002, 40.0, 100.0], [-150.001, 40.0, 101.0],
            [-149.999, 40.001, 104.0], [-149.998, 40.002, 102.0]]},
    }],
}



def _ring_route(clockwise: bool) -> dict:
    """Straight on through a roundabout, as BRouter answers it: the second
    exit, the hint on the ring's first point, the angle BRouter really gives
    there (the turning round the ring, about -180, not the 0 of the road) and,
    for a ring driven clockwise, the exit number negative. Open ocean."""
    lat0, lng0, r = 40.0, -150.0, 15.0
    m_per_deg = 6371000.0 * math.pi / 180
    cos = math.cos(math.radians(lat0))

    def at(east: float, north: float) -> list[float]:
        return [round(lng0 + east / (m_per_deg * cos), 7), round(lat0 + north / m_per_deg, 7), 100.0]

    road_in = [at(0, -120), at(0, -60), at(0, -r)]
    # From the south point round to the north: anticlockwise (by the east)
    # for traffic on the right, clockwise (by the west) for the left.
    side = -1 if clockwise else 1
    ring = [at(side * r * math.sin(math.radians(a)), -r * math.cos(math.radians(a))) for a in range(30, 181, 30)]
    road_out = [at(0, 60), at(0, 120)]
    coords = road_in + ring + road_out
    entry, leave = len(road_in) - 1, len(road_in) + len(ring) - 1

    def row(i: int, tags: str) -> list[str]:
        c = coords[i]
        return [str(round(c[0] * 1e6)), str(round(c[1] * 1e6)), "100", "0", "1000", "0", "0", "0", "0", tags, "", "0", "0"]

    command, exit_number = (14, -2) if clockwise else (13, 2)
    return {"type": "FeatureCollection", "features": [{
        "type": "Feature",
        "properties": {
            "track-length": "300", "filtered ascend": "0", "total-time": "30",
            "voicehints": [[entry, command, exit_number, 60.0, 180 if clockwise else -180]],
            "messages": [
                ["Longitude", "Latitude", "Elevation", "Distance", "CostPerKm", "ElevCost",
                 "TurnCost", "NodeCost", "InitialCost", "WayTags", "NodeTags", "Time", "Energy"],
                row(entry, "highway=primary"),
                row(leave, "highway=primary junction=roundabout oneway=yes"),
                row(len(coords) - 1, "highway=primary"),
            ],
        },
        "geometry": {"type": "LineString", "coordinates": coords},
    }]}


RINGS = {
    "straight on through a roundabout": _ring_route(clockwise=False),
    "straight on through a roundabout driven clockwise": _ring_route(clockwise=True),
}

NAMED = ("car over a pass, through a roundabout", "cycling off the main road")
M_PER_DEG = 6371000.0 * math.pi / 180


def _shift(coords, east_m: float, north_m: float):
    out = []
    for c in coords:
        cos = math.cos(math.radians(c[1]))
        out.append([round(c[0] + east_m / (M_PER_DEG * cos), 7), round(c[1] + north_m / M_PER_DEG, 7)])
    return out


def _invented_lines(doc: dict) -> list[dict]:
    """Road lines along `doc`'s route, one per step, each kind of step a rule."""
    coords = doc["geometry"]["coordinates"]
    steps = doc["steps"]
    lines = [{"name": "Far Parallel Road", "ref": None, "coords": _shift(coords, 0, 30)}]
    for k, step in enumerate(steps[:-1]):
        stretch = coords[step["at"]:steps[k + 1]["at"] + 1]
        rule = k % 4
        if rule == 0:
            lines.append({"name": f"Invented Road {k}", "ref": f"SR {k}", "coords": _shift(stretch, 0, 3)})
        elif rule == 1:
            lines.append({"name": None, "ref": f"A{k}", "coords": _shift(stretch, 0, -2)})
        elif rule == 2:
            lines.append({"name": None, "ref": None, "coords": _shift(stretch, 0, 1)})
            lines.append({"name": f"Beside Street {k}", "ref": None, "coords": _shift(stretch, 0, 9)})
        else:
            lines.append({"name": f"Invented Lane {k}", "ref": None, "coords": _shift(stretch, 0, 3)})
            lines.append({"name": None, "ref": None, "coords": _shift(stretch, 0, 14)})
        if k > 0:
            # A street crossing the turn, square to the route leaving it.
            a, b = coords[step["at"]], coords[min(step["at"] + 1, len(coords) - 1)]
            cos = math.cos(math.radians(a[1]))
            ex, ny = (b[0] - a[0]) * cos * M_PER_DEG, (b[1] - a[1]) * M_PER_DEG
            norm = math.hypot(ex, ny) or 1.0
            px, py = -ny / norm * 40, ex / norm * 40
            lines.append({"name": f"Crossing Street {k}", "ref": None,
                          "coords": _shift([a], -px, -py) + _shift([a], px, py)})
    return lines


def _named(case: dict) -> dict:
    doc = copy.deepcopy(case["expected"])
    lines = _invented_lines(doc)
    picks = names.samples(doc)
    names.assign(doc, picks, lambda lng, lat: lines)
    return {
        "case": case["name"],
        "lines": lines,
        "samples": [[k, round(x, 7), round(y, 7), round(b, 3)] for k, x, y, b in picks],
        "expected": [None if s["road"] is None else {"name": s["road"]["name"], "ref": s["road"]["ref"]}
                     for s in doc["steps"]],
    }


def _continuations(case: dict) -> dict:
    """A named route whose straight steps half stay on the road before them,
    and half leave it: names.drop_continuations folds the first kind only."""
    doc = copy.deepcopy(case["expected"])
    road = None
    for k, step in enumerate(doc["steps"]):
        if step["road"] is None:
            continue
        stays = step["maneuver"]["type"] == "straight" and k % 2 == 0 and road is not None
        step["road"].update(road if stays else {"name": f"Road {k}", "ref": None if k % 3 else f"R{k}"})
        road = {"name": step["road"]["name"], "ref": step["road"]["ref"]}
    steps = copy.deepcopy(doc["steps"])
    names.drop_continuations(doc)
    return {"case": case["name"], "steps": steps, "expected": doc["steps"]}


# Invented pace models: a ratio per 2 % grade bin, as pace_model builds them.
def _invented_model(mode: str, flat: float, climb: float) -> dict:
    top = pace.grade_bin(mode, pace.MAX_GRADE[mode])
    return {"source": "your_pace", "ratio": flat,
            "bins": [[b, round(flat + climb * max(0, b) / top, 4)] for b in range(-top, top + 1)]}


PACED = [
    ("cycling off the main road", _invented_model("cycling", 1.25, 0.3)),
    ("mtb on tracks and paths", _invented_model("mtb", 1.15, -0.1)),
    ("hiking to an alpine summit", _invented_model("hiking", 1.05, 0.2)),
    ("hiking to an alpine summit", pace.TOBLER),
]


def _paced(case: dict, model: dict) -> dict:
    doc = copy.deepcopy(case["expected"])
    pace.apply(doc, case["brouter"], model)
    return {"case": case["name"], "model": model,
            "expected": {"duration_s": doc["summary"]["duration_s"],
                         "duration_source": doc["summary"]["duration_source"],
                         "steps": [s["duration_s"] for s in doc["steps"]]}}


def _profiles() -> list:
    # Invented: 6 km up 400 m, a 300 m gap off the DEM, and down again.
    pts = []
    for k in range(61):
        d = k * 0.1
        ele = None if 31 <= k <= 33 else round(1200 + 400 * math.sin(math.pi * d / 6.0) + 15 * math.sin(k), 1)
        pts.append({"d_km": round(d, 3), "ele_m": ele})
    out = []
    for mode, model in [("hiking", _invented_model("hiking", 1.05, 0.2)), ("hiking", None),
                        ("cycling", _invented_model("cycling", 1.25, 0.3)), ("cycling", None),
                        ("mtb", _invented_model("mtb", 1.15, -0.1)), ("mtb", None)]:
        out.append({"mode": mode, "model": model, "points": pts,
                    "expected": pace.profile_seconds(pts, mode, model)})
    return out


def _curves() -> list:
    grades = [-0.5, -0.31, -0.2, -0.1, -0.05, -0.011, 0.0, 0.013, 0.05, 0.1, 0.2, 0.33, 0.5]
    return [[mode, g, round(pace.generic_pace(mode, g), 9), pace.grade_bin(mode, g)]
            for mode in pace.PERSONAL_MODES for g in grades]


def _tile() -> dict:
    """A vector tile made here and read back by the server's own decoder: the
    phone's MVT reader (com.tracks.core.nav.VectorTile) must see the same
    lines, names and refs (names._tile_lines) and the same polygon rings.
    Invented geometry, at Cortina's z14 tile: a named line with a ref, an
    unnamed two-part line crossing the tile's edge, a railway (skipped for
    names), a point (not a line), and a polygon with a hole carrying every
    kind of value the format has."""
    import base64

    import mapbox_vector_tile

    z = names.NAME_ZOOM
    x, y = names._tile_of(*CORTINA, z)
    roads = [
        {"geometry": "LINESTRING (100 100, 2000 300, 4000 3900)",
         "properties": {"name": "Invented Way", "ref": "SS 48", "kind": "major_road"}},
        {"geometry": "MULTILINESTRING ((0 4096, 300 3000), (500 500, 600 -20))", "properties": {"kind": "path"}},
        {"geometry": "LINESTRING (10 10, 4000 10)", "properties": {"kind": "rail", "name": "Invented Railway"}},
        {"geometry": "POINT (5 5)", "properties": {"name": "A point"}},
    ]
    landuse = [{
        "geometry": "POLYGON ((0 0, 4096 0, 4096 2000, 0 2000, 0 0), "
                    "(100 100, 100 300, 300 300, 300 100, 100 100))",
        "properties": {"cat": "wilderness", "land_type": "Wilderness", "name": "Invented Wilderness",
                       "min_zoom": 4, "share": 0.25, "big": -7000000000, "open": False},
    }]
    data = mapbox_vector_tile.encode(
        [{"name": "roads", "features": roads}, {"name": "landuse", "features": landuse}],
        default_options={"y_coord_down": True})
    lines = [{"name": ln["name"], "ref": ln["ref"], "coords": ln["coords"], "bbox": list(ln["bbox"])}
             for ln in names._tile_lines(data, "roads", z, x, y)]
    decoded = mapbox_vector_tile.decode(data, default_options={"y_coord_down": True})["landuse"]
    polygons = [{"properties": f["properties"], "rings": f["geometry"]["coordinates"]}
                for f in decoded["features"]]
    return {"z": z, "x": x, "y": y, "tile": base64.b64encode(data).decode(),
            "lines": lines, "extent": decoded["extent"], "polygons": polygons}


_KEPT = ("track-length", "filtered ascend", "total-time", "voicehints", "messages", "times")


def _fetch(base: str, profile: str, stops, extra: dict) -> dict:
    query = {"lonlats": "|".join(f"{x},{y}" for x, y in stops), "profile": profile,
             "format": "geojson", "alternativeidx": "0", "timode": "2", **extra}
    with urllib.request.urlopen(f"{base}/brouter?{urllib.parse.urlencode(query)}", timeout=120) as r:
        answer = json.load(r)
    feature = answer["features"][0]
    feature["properties"] = {k: v for k, v in feature["properties"].items() if k in _KEPT}
    return {"type": "FeatureCollection", "features": [feature]}


def main() -> None:
    fetch = sys.argv[2] if len(sys.argv) > 2 and sys.argv[1] == "--fetch" else None
    old = {c["name"]: c for c in json.loads(OUT.read_text())["cases"]} if OUT.exists() else {}
    cases = []
    for name, mode, profile, stops, extra in REAL:
        if fetch:
            brouter = _fetch(fetch, profile, stops, extra)
        elif name in old:
            brouter = old[name]["brouter"]
        else:
            raise SystemExit(f"no recorded input for {name!r}; run with --fetch")
        cases.append({"name": name, "mode": mode, "brouter": brouter,
                      "expected": build_document(brouter, mode)})
    cases.append({"name": "hand-made edge rules", "mode": "car", "brouter": HANDMADE,
                  "expected": build_document(HANDMADE, "car")})
    for name, brouter in RINGS.items():
        cases.append({"name": name, "mode": "car", "brouter": brouter, "expected": build_document(brouter, "car")})
    named = [_named(c) for c in cases if c["name"] in NAMED]
    by_name = {c["name"]: c for c in cases}
    paced = [_paced(by_name[name], model) for name, model in PACED]
    folded = _continuations(by_name["hiking to an alpine summit"])
    OUT.write_text(json.dumps({"cases": cases, "names": named, "pace": paced, "curves": _curves(),
                               "continuations": folded, "tiles": _tile(), "profiles": _profiles()},
                              separators=(",", ":")) + "\n")
    print(f"{OUT}: {len(cases)} cases, {OUT.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
