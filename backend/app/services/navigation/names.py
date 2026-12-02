# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Street names for directions, from the map's own tiles.

BRouter's data has no names (its rd5 files keep only the tags it routes on),
so a step's road is named afterwards from the road lines the map draws: the
basemap's `roads` layer (name and ref) and the overlay's `trails` (tracks and
paths, which the basemap often leaves unnamed). Both are in every downloaded
area's tiles, on the server and in the phone's packs, which is what keeps
names to downloaded areas without a separate index.

The matching is split from the tile reading so the phone can be held to it:
`samples` and `assign` are plain arithmetic on [lng, lat] lines, replayed by
com.tracks.app.map.nav.StepNames against spec/fixtures/navigation.json; only
`name_steps` reads tiles.

How a step is named:

- **Samples** are taken along the step's first stretch, starting 8 m past the
  junction. At the junction itself the crossing street is as near as the one
  turned onto, and only its bearing tells them apart.
- **Each sample** takes the nearest line within 20 m whose bearing agrees with
  the route's to within 35°, undirected. Unnamed lines take part, so a
  service road beside a named street is not given the street's name.
- **The step** takes the result most samples agree on, which outvotes a
  single sample that lands on a bridge, a slip road or a side street.
"""

from __future__ import annotations

import math
import zlib
from pathlib import Path

from app.services.navigation.steps import haversine_m

_EARTH_M = 6371000.0
_M_PER_DEG = _EARTH_M * math.pi / 180

SAMPLE_FIRST_M = 8.0
SAMPLE_EVERY_M = 12.0
SAMPLE_COUNT = 4
MATCH_M = 20.0
BEARING_DEG = 35.0

# z14 is the deepest zoom the overlay and basemap both keep whole; its tiles
# are about 2 km across at mid-latitudes, so a route asks for few of them.
NAME_ZOOM = 14


def samples(doc: dict) -> list[tuple[int, float, float, float]]:
    """(step index, lng, lat, route bearing in degrees) for every sample."""
    coords = doc["geometry"]["coordinates"]
    n = len(coords)
    along = [0.0] * n
    for i in range(1, n):
        along[i] = along[i - 1] + haversine_m(coords[i - 1], coords[i])
    steps = doc["steps"]
    out = []
    for k, step in enumerate(steps):
        if step["maneuver"]["type"] == "arrive" or k + 1 >= len(steps):
            continue
        start, end = along[step["at"]], along[steps[k + 1]["at"]]
        length = end - start
        if length <= 0:
            continue
        offsets = [SAMPLE_FIRST_M + SAMPLE_EVERY_M * i for i in range(SAMPLE_COUNT)]
        offsets = [o for o in offsets if o < length - 2.0] or [length / 2]
        i = step["at"]
        for o in offsets:
            s = start + o
            while i + 1 < n - 1 and along[i + 1] <= s:
                i += 1
            # The segment the sample is on, or the next one with a length:
            # a bearing needs two distinct points.
            j = i
            while j + 1 < n and along[j + 1] - along[j] <= 0:
                j += 1
            if j + 1 >= n:
                continue
            a, b = coords[j], coords[j + 1]
            t = 0.0 if j != i else (s - along[j]) / (along[j + 1] - along[j])
            t = min(1.0, max(0.0, t))
            lng = a[0] + (b[0] - a[0]) * t
            lat = a[1] + (b[1] - a[1]) * t
            out.append((k, lng, lat, _bearing(a, b, lat)))
    return out


def assign(doc: dict, picks: list[tuple[int, float, float, float]], lines_for) -> None:
    """Write `name` and `ref` into each step's road from the samples `picks`.

    `lines_for(lng, lat)` returns the candidate lines near a sample, each
    `{"name", "ref", "coords": [[lng, lat], …]}`; it must hold every line
    within MATCH_M of the sample.
    """
    votes: dict[int, dict] = {}
    for k, lng, lat, bearing in picks:
        best = None  # (distance, unnamed, name, ref)
        cos = math.cos(math.radians(lat))
        for line in lines_for(lng, lat):
            pts = [((c[0] - lng) * cos * _M_PER_DEG, (c[1] - lat) * _M_PER_DEG) for c in line["coords"]]
            for (ax, ay), (bx, by) in zip(pts, pts[1:]):
                dx, dy = bx - ax, by - ay
                seg2 = dx * dx + dy * dy
                if seg2 < 0.25:
                    continue
                diff = abs(bearing - math.degrees(math.atan2(dx, dy))) % 180.0
                if min(diff, 180.0 - diff) > BEARING_DEG:
                    continue
                t = max(0.0, min(1.0, -(ax * dx + ay * dy) / seg2))
                d = math.hypot(ax + dx * t, ay + dy * t)
                if d > MATCH_M:
                    continue
                name = line.get("name") or None
                cand = (d, name is None, name or "", line.get("ref") or None)
                if best is None or cand[:3] < best[:3]:
                    best = cand
        if best is None:
            continue
        tally = votes.setdefault(k, {})
        name = best[2] or None
        count, total, ref = tally.get(name, (0, 0.0, None))
        tally[name] = (count + 1, total + best[0], ref or best[3])

    for k, tally in votes.items():
        road = doc["steps"][k].get("road")
        if road is None:
            continue
        # Most votes; then the nearer on average; then named before unnamed.
        name, (_, _, ref) = min(
            tally.items(), key=lambda kv: (-kv[1][0], kv[1][1] / kv[1][0], kv[0] is None, kv[0] or ""))
        road["name"] = name
        # A motorway is often unnamed with a ref ("I 90"), which is what a
        # driver reads off the signs.
        road["ref"] = ref


def drop_continuations(doc: dict) -> None:
    """Fold each step that only says to go straight on along the road it is
    already on into the step before it.

    BRouter hints "straight" wherever a junction offers other ways, before
    any names are known; once they are, "Turn right onto Main Street"
    followed 230 m later by "Continue straight onto Main Street" is a
    second instruction that changes nothing, and a voice saying it makes the
    driver look for a turn. Only a named or numbered road is folded: two
    unnamed tracks in a row may well be two different tracks.
    """
    steps = doc["steps"]
    out = steps[:1]
    for step in steps[1:]:
        prev = out[-1]
        road, before = step.get("road"), prev.get("road")
        if (step["maneuver"]["type"] == "straight" and road and before
                and (road.get("name") or road.get("ref"))
                and (road.get("name"), road.get("ref")) == (before.get("name"), before.get("ref"))):
            prev["distance_m"] = round(prev["distance_m"] + step["distance_m"], 1)
            if "duration_s" in prev and "duration_s" in step:
                prev["duration_s"] = round(prev["duration_s"] + step["duration_s"], 1)
            continue
        out.append(step)
    doc["steps"] = out


def _bearing(a, b, lat: float) -> float:
    cos = math.cos(math.radians(lat))
    return math.degrees(math.atan2((b[0] - a[0]) * cos, b[1] - a[1]))


# ── Reading the tiles (server side) ────────────────────────────────────────


def name_steps(doc: dict, archives: list[tuple[Path, str]] | None = None) -> None:
    """Name `doc`'s steps from the masters' tiles, in place. `archives` is
    (path, layer) pairs; the default is the basemap's roads and the
    overlay's trails. An archive that is missing names nothing."""
    from pmtiles.reader import MmapSource, Reader

    if archives is None:
        from app.services import map_store
        archives = [(map_store.master_path(map_store.MASTER_BASEMAP), "roads"),
                    (map_store.master_path(map_store.MASTER_OVERLAY), "trails")]
    picks = samples(doc)
    if not picks:
        return
    files = []
    try:
        for path, layer in archives:
            if Path(path).exists():
                f = open(path, "rb")
                files.append((f, Reader(MmapSource(f)), layer))
        if not files:
            return
        cache: dict[tuple[int, int], list[dict]] = {}

        def lines_for(lng: float, lat: float) -> list[dict]:
            x, y = _tile_of(lng, lat, NAME_ZOOM)
            lines = cache.get((x, y))
            if lines is None:
                lines = cache[(x, y)] = []
                for _, reader, layer in files:
                    lines.extend(_tile_lines(reader.get(NAME_ZOOM, x, y), layer, NAME_ZOOM, x, y))
            return [ln for ln in lines if _near(ln, lng, lat)]

        assign(doc, picks, lines_for)
        drop_continuations(doc)
    finally:
        for f, _, _ in files:
            f.close()


def _tile_of(lng: float, lat: float, z: int) -> tuple[int, int]:
    scale = 1 << z
    x = int((lng + 180.0) / 360.0 * scale)
    s = math.sin(math.radians(lat))
    y = int((0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * scale)
    return min(scale - 1, max(0, x)), min(scale - 1, max(0, y))


def _tile_lines(data: bytes | None, layer: str, z: int, x: int, y: int) -> list[dict]:
    """The named-or-not lines of one layer of one tile, as [lng, lat] lines
    with their bounding box."""
    if not data:
        return []
    import mapbox_vector_tile

    from app.services.landuse_labels import _layer

    if data[:2] == b"\x1f\x8b":
        data = zlib.decompress(data, 47)
    cut = _layer(data, layer.encode())
    if cut is None:
        return []
    decoded = mapbox_vector_tile.decode(cut, default_options={"y_coord_down": True}).get(layer, {})
    extent = decoded.get("extent", 4096)
    scale = 1 << z

    def lnglat(px: float, py: float) -> list[float]:
        lng = (x + px / extent) / scale * 360.0 - 180.0
        n = math.pi * (1 - 2 * (y + py / extent) / scale)
        return [lng, math.degrees(math.atan(math.sinh(n)))]

    out = []
    for f in decoded.get("features", ()):
        geom = f["geometry"]
        if geom["type"] == "LineString":
            parts = [geom["coordinates"]]
        elif geom["type"] == "MultiLineString":
            parts = geom["coordinates"]
        else:
            continue
        p = f["properties"]
        # Railways share the basemap's roads layer and are never driven.
        if p.get("kind") == "rail":
            continue
        for part in parts:
            coords = [lnglat(px, py) for px, py in part]
            if len(coords) < 2:
                continue
            lngs, lats = [c[0] for c in coords], [c[1] for c in coords]
            out.append({"name": p.get("name") or None, "ref": p.get("ref") or None, "coords": coords,
                        "bbox": (min(lngs), min(lats), max(lngs), max(lats))})
    return out


def _near(line: dict, lng: float, lat: float) -> bool:
    """Whether a sample is within reach of a line's box: a cheap cut before
    `assign` measures every segment."""
    w, s, e, n = line["bbox"]
    dlat = MATCH_M / _M_PER_DEG
    dlng = dlat / max(0.01, math.cos(math.radians(lat)))
    return w - dlng <= lng <= e + dlng and s - dlat <= lat <= n + dlat
