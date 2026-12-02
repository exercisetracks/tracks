# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Land closed to mountain bikes, as BRouter no-go polygons for MTB routes.

US designated wilderness is closed to bicycles by law (the Wilderness Act's
ban on mechanical transport), and OSM rarely says so trail by trail, so an
MTB route built on trail tags alone would send riders into it. National
parks close their trails to bikes unless a trail is opened to them. Both are
in the public-lands parcels every downloaded area keeps, classified as the
map draws them (landuse_builder.classify_landuse).

Decisions worth knowing before changing this:

- **National parks are closed whole, roads included.** BRouter's polygons
  bar every way inside them, and cannot spare a park's roads, which bikes
  may ride. Closing the park keeps every MTB route legal at the cost of a
  longer way round; a ride through a park on its road is the Cycling
  mode's. A trail tagged `bicycle=yes` inside a park is lost with it.
- **A stop inside a national park is fine.** BRouter drops any polygon
  holding a stop, so a ride to a visitor centre still routes, on ways whose
  own tags allow bikes.
- **A stop inside wilderness is refused**, by name. BRouter would drop that
  polygon too, and route the whole way across the wilderness.
- Polygons are simplified to about 20 m, their outer rings only. Wilderness
  boundaries often run along a trail or road left open beside them, and
  more than that would close it; an inholding (an inner ring) is private
  land, no loss to a route.
"""

from __future__ import annotations

import logging
import threading

from app.services import map_store
from app.services.landuse_builder import classify_landuse

logger = logging.getLogger(__name__)

SIMPLIFY_DEG = 0.0002
# How far past the stops' box a route may bend; the polygons beyond it are
# not sent. Generous: a detour around a wilderness is itself a long way.
CORRIDOR_DEG = 0.3

_lock = threading.Lock()
_cache: dict = {"key": None, "areas": []}


def areas(bbox: tuple[float, float, float, float]) -> list[dict]:
    """The closed areas meeting `bbox` (grown by the corridor), each
    `{"name", "kind": "wilderness"|"national_park", "geom"}`."""
    from shapely.geometry import box

    w, s, e, n = bbox
    reach = box(w - CORRIDOR_DEG, s - CORRIDOR_DEG, e + CORRIDOR_DEG, n + CORRIDOR_DEG)
    out = []
    for a in _all():
        if not a["geom"].intersects(reach):
            continue
        # Clipped to the corridor: a wilderness the size of a county is
        # thousands of vertices, nearly all far from this route.
        clipped = a["geom"] if reach.contains(a["geom"]) else a["geom"].intersection(reach)
        for part in _polygons(clipped):
            out.append({**a, "geom": part})
    return out


def _polygons(geom) -> list:
    if geom.is_empty:
        return []
    if geom.geom_type == "Polygon":
        return [geom]
    return [g for part in getattr(geom, "geoms", []) for g in _polygons(part)]


def _all() -> list[dict]:
    """Every area's closed land, read once per change to the parcel files:
    the files run to tens of MB, and a route should not wait on them."""
    files = map_store.parcel_files()
    key = tuple((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in files)
    with _lock:
        if _cache["key"] == key:
            return _cache["areas"]
    from shapely.geometry import Polygon, shape

    found = []
    for geometry, tags in map_store.read_parcels(files):
        kind = closed_kind(tags)
        if kind is None:
            continue
        try:
            geom = shape(geometry)
        except Exception:
            continue
        parts = [geom] if geom.geom_type == "Polygon" else list(getattr(geom, "geoms", []))
        for part in parts:
            if part.geom_type != "Polygon":
                continue
            ring = Polygon(part.exterior).simplify(SIMPLIFY_DEG, preserve_topology=True)
            if ring.is_empty or len(ring.exterior.coords) < 4:
                continue
            found.append({"name": tags.get("name") or None, "kind": kind, "geom": ring})
    with _lock:
        _cache["key"], _cache["areas"] = key, found
    return found


def closed_kind(tags: dict) -> str | None:
    """Whether a parcel is closed to mountain bikes, and why."""
    if (tags.get("bicycle") or "") in ("yes", "permissive", "designated"):
        return None
    c = classify_landuse(tags)
    if c is None:
        return None
    if c[0] == "wilderness":
        return "wilderness"
    if c[0] == "park" and c[1] == "National Park":
        return "national_park"
    return None


def polygons_param(found: list[dict]) -> str:
    """BRouter's `polygons`: rings of lon,lat pairs, `|` between rings. An
    even count of numbers makes each an absolute no-go (no weight)."""
    rings = []
    for a in found:
        coords = list(a["geom"].exterior.coords)[:-1]  # BRouter closes the ring itself
        rings.append(",".join(f"{x:.5f},{y:.5f}" for x, y in coords))
    return "|".join(rings)


def wilderness_holding(points: list[list[float]], found: list[dict]) -> dict | None:
    """The first wilderness any stop is inside, if one is."""
    from shapely.geometry import Point

    for x, y in points:
        p = Point(x, y)
        for a in found:
            if a["kind"] == "wilderness" and a["geom"].covers(p):
                return a
    return None
