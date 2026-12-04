# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Cut one curated trail as the long-trail build would, and print its sections.

The way to check a trail's stops (trail_registry) before a build that takes an
hour: every section with its mapped and official length, which stops snapped
far from the line, and the alternates the leftovers became. The build logs
the same length warnings, but only after fetching every trail.

    docker exec -e PYTHONPATH=/app -w /app backend \\
        python -m app.scripts.trail_cut ct [--refetch]

The trail's relations are fetched from Overpass once and kept in
/tmp/trail-cut-<id>.json, so changing a stop and running again is instant.
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import re
from pathlib import Path

from app.services.route_hierarchy import fetch_route_hierarchy
from app.services.trail_registry import TRAILS
from app.services.trail_segments import TrailGraph, cut

SNAP_WARN_M = 800


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("trail_id")
    ap.add_argument("--refetch", action="store_true", help="fetch from Overpass again")
    args = ap.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(message)s")

    trail = next((t for t in TRAILS if t.id == args.trail_id), None)
    if trail is None:
        raise SystemExit(f"no trail {args.trail_id!r} in the registry")
    cache = Path(f"/tmp/trail-cut-{trail.id}.json")
    if args.refetch or not cache.exists():
        cache.write_text(json.dumps(fetch_route_hierarchy(trail.regex, trail.bbox)))
    relations = json.loads(cache.read_text())

    leave_out = re.compile(trail.exclude, re.I) if trail.exclude else None
    ways = [([(p["lon"], p["lat"]) for p in w["geometry"]], sec["name"])
            for rel in relations for sec in rel["sections"] for w in sec["ways"]
            if len(w.get("geometry") or []) >= 2 and not (leave_out and leave_out.search(sec["name"] or ""))]
    if not trail.stops:
        print(f"{trail.id} has no stops: its sections are OSM's {sum(len(r['sections']) for r in relations)} relations")
        return

    g = TrailGraph(ways, trail.main)
    for stop in trail.stops:
        if stop.lat is None:
            continue
        v = g.snap(stop.lng, stop.lat)
        if v is None:
            print(f"   off the line: {stop.place}")
            continue
        x, y = g.xy[v]
        d = math.hypot((x - stop.lng) * 111320 * math.cos(math.radians(y)), (y - stop.lat) * 110540)
        if d > SNAP_WARN_M:
            print(f"   {stop.place} snaps {d / 1000:.1f} km away")

    total = 0.0
    for sec in cut(trail.id, ways, trail.stops, trail.unit, trail.main, trail.alt_strip, trail.alternates):
        official = f" / {sec['official_m'] / 1000:.1f}" if sec["official_m"] else ""
        print(f"{sec['id']:<22} {sec['distance_m'] / 1000:7.1f}{official:>9}  {sec['name']}")
        if not sec["alternate"]:
            total += sec["distance_m"]
    print(f"main line {total / 1000:.0f} km")


if __name__ == "__main__":
    main()
