# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Baseline the directions documents both producers build from BRouter.

Each case is a BRouter answer (the input) and the document
``app.services.navigation.steps.build_document`` makes of it (the expected
output). The phone's port (com.tracks.app.map.nav.DirectionSteps) replays
every input and must produce the same document; the backend's suite checks
the Python still does.

The inputs are real BRouter 1.7.10 answers over public ground in the
Dolomites (Cortina d'Ampezzo and the passes above it), never the maintainer's
areas, plus one hand-made answer that reaches the rules real ones rarely do
(a clockwise roundabout, a beeline hint, a hint on the last point, no times).

Recomputing the expected documents needs only Python:

    python3 spec/make_navigation_fixtures.py

Recording the inputs again needs a BRouter holding the E10_N45 cell and the
profiles in brouter/profiles/ (the release's alongside):

    python3 spec/make_navigation_fixtures.py --fetch http://127.0.0.1:17788
"""

from __future__ import annotations

import json
import sys
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "backend"))
sys.path.insert(0, "/app")

from app.services.navigation.steps import build_document  # noqa: E402

OUT = HERE / "fixtures" / "navigation.json"

CORTINA = (12.136, 46.540)
PASSO_GIAU = (12.054, 46.483)
TOFANA_DI_ROZES = (12.0469, 46.5375)

REAL = [
    ("car over a pass, through a roundabout", "car", "car-fast", [CORTINA, PASSO_GIAU], {}),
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
    OUT.write_text(json.dumps({"cases": cases}, separators=(",", ":")) + "\n")
    print(f"{OUT}: {len(cases)} cases, {OUT.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
