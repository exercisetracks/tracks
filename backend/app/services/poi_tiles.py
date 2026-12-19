# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Places of interest as vector tiles: master_pois.pmtiles, layer `pois`.

The map's peaks, springs, campgrounds and the rest used to arrive as GeoJSON,
fetched from `/maps/poi/features` after every pan and ranked in the browser.
That had three costs:

- **A request per pan**, on top of the tiles, which counted against a reverse
  proxy's request limit as much as the tiles did.
- **A cap per request**: at most 900 points per view, the most important
  first, so a dense view simply lost the rest -- POI names came and went
  depending on how much else was in the box.
- **Nothing on the phone**: the phone has no such fetch, so its map had no
  POIs at all, online or off.

As tiles they are fetched and cached like the rest of the map (and joined into
the web map's one tile by the Go tile server, go-pmtiles/merged), carried into
the phone's offline packs, and uncapped.

## Ranking, baked in

Which icon and which name show at which zoom is decided here, once, by the
same rule the browser used (frontend utils/labelRank.js, from which this is
ported): features claim cells of a world-aligned grid sized to an icon (and,
separately, to a name) in importance order, and show from the first zoom where
their cell is free. The grid is anchored to the world, not a viewport, so
deciding it ahead of time gives the same answer the browser would have --
better, since the browser only ever saw one view's worth of features.

Importance is the stored `min_zoom` grade, and within a grade, for peaks, height:
the highest summit around takes the cell, which is the hiker's idea of which
peak matters. GNIS records no elevations, so a peak's height for ranking is
read from the terrain (elevation_sampler); it is never shown, because the
overview terrain is far too coarse to print as a summit's height.

## A digest per cell

The archive is rebuilt whole whenever the index changes anywhere, which is
every area install. Its file identity therefore moves on every install, and a
tile version built from it would send every browser back for every tile in
the country. So each build also writes, beside the archive, a digest per z8
cell of the features that land in that cell's tiles (`master_pois.cells.json`,
read by map_packs.cell_version and through it map_store.tile_versions). A
rebuild that leaves a cell's places as they were leaves its digest as it was,
and its tiles stay cached; only the cells whose places changed move. The
digest is a hash of what was written, not a time: rebuilding the same data
invalidates nothing.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import tempfile
import threading
import time
from pathlib import Path

from sqlalchemy import text

from app.database import SessionLocal
from app.services import map_store

logger = logging.getLogger(__name__)

NAME = "master_pois"
LAYER = "pois"
MIN_ZOOM = 4
#: Points need nothing finer: the map overzooms z13 tiles to 14-17, and every
#: zoom kept is another copy of every point (z14 doubled the archive).
MAX_ZOOM = 13

# Grid ranking, as utils/labelRank.js had it.
WORLD_PX = 512
MAX_Z = 17
CHANNELS = (("icon_zoom", 56, 4), ("label_zoom", 140, 12))
NEVER = MAX_Z + 99

#: Kinds that are not icons: places and boundaries the basemap names itself.
EXCLUDED_KINDS = (
    "locality", "neighbourhood", "macrohood", "microhood",
    "administrative", "country", "region", "county", "borough", "pseudo",
)
#: Kinds with layers of their own (labels.js), in the tiles whatever their
#: rank: springs and trailheads show from z10, lake names (collision-culled)
#: from z11. Wells and drinking water show at their rank, but by z15 even when
#: the grid never gave them a cell, so they must be in the tiles regardless too.
ALWAYS_FROM = {"spring": 10, "well": 10, "drinking_water": 10, "trailhead": 10,
               "lake": 11, "reservoir": 11, "bay": 11, "sea": 11, "strait": 11, "gulf": 11}


def path() -> Path:
    return map_store.data_dir() / f"{NAME}.pmtiles"


# ── Per-cell digests ────────────────────────────────────────────────────────

#: The zoom whose tiles the digests are per: map_packs.CELL_ZOOM, the grain of
#: the phone's packs and of the web map's tile versions. Not imported, because
#: map_packs imports this module.
DIGEST_ZOOM = 8
#: tippecanoe's default buffer (-b 5), in 1/256ths of a tile: a point this
#: close to a tile's edge is in the neighbouring tile too. At z8 it is widest
#: in degrees, and every deeper tile lies inside its z8 cell, so a point counts
#: toward every cell within this much of it at z8.
_BUFFER_FRACTION = 5 / 256
#: Bump when a change to how tiles are made (tippecanoe's flags, the zoom
#: range) would make different tiles from the same lines: the digests hash the
#: lines, so without this the cells' versions would not move.
TILES_VERSION = 1


def digests_path(archive: Path | None = None) -> Path:
    archive = archive or path()
    return archive.with_name(archive.stem + ".cells.json")


def _cells_of(lng: float, lat: float) -> list[tuple[int, int]]:
    """The z8 cells whose tiles hold a point: its own, and the neighbours
    whose buffer reaches it."""
    n = 2 ** DIGEST_ZOOM
    s = min(max(math.sin(math.radians(lat)), -0.9999999), 0.9999999)
    fx = (lng + 180.0) / 360.0 * n
    fy = (0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * n
    b = _BUFFER_FRACTION
    xs = range(max(int(math.floor(fx - b)), 0), min(int(math.floor(fx + b)), n - 1) + 1)
    ys = range(max(int(math.floor(fy - b)), 0), min(int(math.floor(fy + b)), n - 1) + 1)
    return [(x, y) for x in xs for y in ys]


class _Digests:
    """Running per-cell hashes of the lines written to the build's input."""

    def __init__(self):
        self._h: dict[str, object] = {}

    def add(self, lng: float, lat: float, line: str) -> None:
        for x, y in _cells_of(lng, lat):
            key = f"{x}/{y}"
            h = self._h.get(key)
            if h is None:
                h = self._h[key] = hashlib.sha256(
                    f"pois|{TILES_VERSION}|{MIN_ZOOM}|{MAX_ZOOM}|".encode())
            h.update(line.encode("utf-8"))

    def result(self) -> dict[str, str]:
        return {k: h.hexdigest()[:16] for k, h in sorted(self._h.items())}


def _archive_identity(archive: Path) -> str:
    st = archive.stat()
    return f"{st.st_size}:{st.st_mtime_ns}"


def write_digests(archive: Path, cells: dict[str, str]) -> None:
    """The sidecar for `archive`, written to a temp file and renamed into place.

    It names the archive it describes (size and mtime), so a sidecar left
    beside a different archive -- one built by a version without digests, or
    a build that died between the two renames -- is ignored rather than
    believed (`cell_digests`)."""
    doc = {"schema": 1, "cell_zoom": DIGEST_ZOOM, "archive": _archive_identity(archive),
           "cells": cells}
    target = digests_path(archive)
    fd, tmp = tempfile.mkstemp(prefix=".poi-digests-", suffix=".json", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, separators=(",", ":"), sort_keys=True)
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


_digest_memo: tuple[tuple, dict | None] | None = None


def cell_digests() -> dict[str, str] | None:
    """{"x/y": digest} for the served archive, or None when there is no
    sidecar that describes it (then callers fall back to the archive's own
    identity, which moves on every rebuild -- coarse, but never stale).

    A cell with no entry holds no places. Read once per change of either file:
    a manifest asks for every installed cell's digest in turn."""
    global _digest_memo
    archive, side = path(), digests_path()
    try:
        a, d = archive.stat(), side.stat()
    except FileNotFoundError:
        return None
    key = (str(archive), a.st_size, a.st_mtime_ns, d.st_size, d.st_mtime_ns)
    if _digest_memo is not None and _digest_memo[0] == key:
        return _digest_memo[1]
    try:
        doc = json.loads(side.read_text())
        ok = (doc.get("schema") == 1 and doc.get("cell_zoom") == DIGEST_ZOOM
              and doc.get("archive") == f"{a.st_size}:{a.st_mtime_ns}")
        cells = dict(doc["cells"]) if ok else None
    except (OSError, ValueError, KeyError, TypeError):
        cells = None
    _digest_memo = (key, cells)
    return cells


def _cells(lng, lat, z: int, cell_px: int):
    """Grid cells (one int each) of points at zoom z (labelRank.cellKey), vectorised."""
    import numpy as np
    cells = (WORLD_PX * 2 ** z) / cell_px
    x = np.floor((lng + 180) / 360 * cells).astype(np.int64)
    s = np.clip(np.sin(np.radians(lat)), -0.9999999, 0.9999999)
    y = np.floor((0.5 - np.log((1 + s) / (1 - s)) / (4 * np.pi)) * cells).astype(np.int64)
    return (x << 32) | (y & 0xFFFFFFFF)


def _importance(f: dict) -> tuple:
    """Most important first: grade, then (peaks) height, then name and place.

    The rest only breaks ties, so that two places at one spot with one name
    come out in the same order whatever order the index returned them in:
    otherwise a rebuild of the same data could rank them differently, and
    would write them in a different order (see _lines)."""
    p = f["properties"]
    ele = f.get("rank_ele")
    return (p.get("min_zoom") if p.get("min_zoom") is not None else 13,
            0 if ele is not None else 1, -(ele or 0.0),
            str(p.get("name") or ""), f["lng"], f["lat"],
            str(p.get("kind") or ""), str(p.get("kind_detail") or ""),
            p.get("ele_ft") if p.get("ele_ft") is not None else float("-inf"),
            str(p.get("source") or ""))


def rank(features: list[dict]) -> None:
    """Set `icon_zoom` and `label_zoom` on each feature's properties, in place.

    A feature is `{"lng", "lat", "properties": {"min_zoom", "name", ...},
    "rank_ele"}`; `rank_ele` (metres, or None) orders a grade's features,
    highest first.

    One zoom at a time: a cell is free at a zoom unless a feature already
    shown by then sits in it, and of the features waiting for a free cell the
    most important takes it. As in the browser, the grid is the world's, so a
    feature's zooms do not depend on what else was in anyone's view. (The
    browser went feature by feature instead, which let a less important point
    take a cell at a lower zoom than a more important one that had claimed it
    deeper in; one zoom at a time, nothing shown ever shares a cell.)
    """
    import numpy as np

    ordered = sorted(features, key=_importance)
    if not ordered:
        return
    lng = np.array([f["lng"] for f in ordered], dtype=np.float64)
    lat = np.array([f["lat"] for f in ordered], dtype=np.float64)
    grade = np.array([math.ceil(f["properties"]["min_zoom"]) if f["properties"].get("min_zoom") is not None
                      else 13 for f in ordered], dtype=np.int64)
    for prop, cell_px, floor in CHANNELS:
        assigned = np.full(len(ordered), NEVER, dtype=np.int64)
        start = np.maximum(grade, floor)
        for z in range(floor, MAX_Z + 1):
            cells = _cells(lng, lat, z, cell_px)
            taken = cells[assigned < z]
            waiting = np.nonzero((assigned == NEVER) & (start <= z))[0]
            if not len(waiting):
                continue
            c = cells[waiting]
            free = ~np.isin(c, taken)
            waiting, c = waiting[free], c[free]
            # In priority order, so the first of each cell is the one that wins it.
            _, first = np.unique(c, return_index=True)
            assigned[waiting[first]] = z
        for f, a in zip(ordered, assigned.tolist()):
            f["properties"][prop] = a


def _tile_min_zoom(p: dict) -> int | None:
    """The first zoom a feature is in the tiles, or None when it never shows."""
    always = ALWAYS_FROM.get(p.get("kind") or "")
    first = min(p["icon_zoom"], p["label_zoom"])
    if always is not None:
        first = min(first, always)
    if first > MAX_Z:
        return None
    return max(MIN_ZOOM, min(first, MAX_ZOOM))


def _load(db) -> list[dict]:
    rows = db.execute(text("""
        SELECT name, kind, kind_detail, lat, lng, ele_ft, source, min_zoom
        FROM poi_search
        WHERE kind IS NULL OR kind NOT IN :excluded
    """), {"excluded": EXCLUDED_KINDS}).fetchall()
    out = []
    for r in rows:
        m = r._mapping
        if m["lat"] is None or m["lng"] is None:
            continue
        out.append({
            "lng": float(m["lng"]), "lat": float(m["lat"]),
            "rank_ele": m["ele_ft"] * 0.3048 if m["ele_ft"] is not None else None,
            "properties": {
                "name": m["name"] or "", "kind": m["kind"] or "",
                "kind_detail": m["kind_detail"] or "", "ele_ft": m["ele_ft"],
                "source": m["source"] or "", "min_zoom": m["min_zoom"],
            },
        })
    return out


#: How close two places with the same name and kind must be to be one place.
#: Each area's basemap carries its own copy of what the OSM places download
#: also has, a few metres off; a lake's or a park's points sit further apart
#: and are left alone.
TWIN_M = 25.0


def _metres(a: dict, b: dict) -> float:
    """Equirectangular distance: exact enough at the few hundred metres asked."""
    k = math.cos(math.radians((a["lat"] + b["lat"]) / 2))
    dx = math.radians(b["lng"] - a["lng"]) * k
    dy = math.radians(b["lat"] - a["lat"])
    return 6371000.0 * math.hypot(dx, dy)


class _Near:
    """Points bucketed on a grid of `metres` cells, asked who is within
    `metres` of a spot: the 3x3 cells around it, never the whole list."""

    def __init__(self, metres: float):
        self.m = metres
        self.step = metres / 111320.0
        self.cells: dict[tuple, list[dict]] = {}

    def _cell(self, f, key=()):
        return key + (int(f["lat"] // self.step), int(f["lng"] // self.step))

    def add(self, f, key=()):
        self.cells.setdefault(self._cell(f, key), []).append(f)

    def any_within(self, f, key=()):
        # Cells are `step` degrees of longitude too, narrower than `metres`
        # away from the equator, so the 3x3 around a point always covers it.
        *k, cy, cx = self._cell(f, key)
        reach = max(1, math.ceil(1 / max(math.cos(math.radians(f["lat"])), 0.01)))
        for dy in (-1, 0, 1):
            for dx in range(-reach, reach + 1):
                for g in self.cells.get((*k, cy + dy, cx + dx), ()):
                    if _metres(f, g) <= self.m:
                        return g
        return None


def _fullness(f: dict) -> tuple:
    """Which of two twins to keep: the one that says more, then a fixed
    order, so the same index always makes the same tiles."""
    p = f["properties"]
    return (-(p["ele_ft"] is not None) - (p["kind_detail"] != ""),
            p["source"], f["lat"], f["lng"])


def _one_of_each(features: list[dict]) -> list[dict]:
    """Drop the second copy of a named place: same name, same kind, within
    TWIN_M. Unnamed places are kept whatever their neighbours: two springs a
    few metres apart are two springs. Search keeps both rows; only the map
    draws one."""
    kept = _Near(TWIN_M)
    out = []
    for f in sorted(features, key=_fullness):
        p = f["properties"]
        if not p["name"]:
            out.append(f)
            continue
        key = (p["kind"], p["name"].casefold())
        if kept.any_within(f, key) is None:
            kept.add(f, key)
            out.append(f)
    return out


#: A trailhead that OSM has only as the car park or the board at its start:
#: the name says so, the tag does not.
_TRAILHEAD_NAME = re.compile(r"\btrail\s?head\b", re.IGNORECASE)
_TRAILHEAD_STAND_INS = ("parking", "information")
#: How far a tagged trailhead claims its surroundings: a lot named for it
#: within this is its lot, and drawn as parking, not as a second trailhead.
TRAILHEAD_CLAIM_M = 300.0


def _promote_trailheads(features: list[dict]) -> list[dict]:
    """Draw a parking lot or information board named "... Trailhead" as a
    trailhead, unless one is already within TRAILHEAD_CLAIM_M.

    Many trailheads are mapped only that way, and on the map they were a P
    among Ps, which reads as no trailhead at all. Each one promoted claims
    its surroundings in turn, so a lot and its board make one icon, not two.
    The kind is changed in the tiles only: search still finds them by name,
    as parking.
    """
    claimed = _Near(TRAILHEAD_CLAIM_M)
    for f in features:
        if f["properties"]["kind"] == "trailhead":
            claimed.add(f)
    stand_ins = sorted(
        (f for f in features
         if f["properties"]["kind"] in _TRAILHEAD_STAND_INS
         and _TRAILHEAD_NAME.search(f["properties"]["name"])),
        # Lots before boards: the lot is where a driver is going.
        key=lambda f: (_TRAILHEAD_STAND_INS.index(f["properties"]["kind"]), _fullness(f)))
    for f in stand_ins:
        if claimed.any_within(f) is None:
            f["properties"]["kind"] = "trailhead"
            claimed.add(f)
    return features


#: Terrain zoom heights for ranking are read at: ~150 m a pixel, ample to
#: tell a summit from its neighbours, and 16x fewer tiles to decode than z12.
RANK_DEM_ZOOM = 10


def _peak_heights(features: list[dict]) -> None:
    """Fill `rank_ele` for peaks with none, from the terrain.

    The regional terrain where an area is downloaded, the world overview
    elsewhere. Peaks are visited tile by tile, so each terrain tile is decoded
    once (the sampler's own walk, point by point, took half an hour for the
    country's peaks).
    """
    from app.services import elevation_sampler as es
    peaks = [f for f in features if f["properties"]["kind"] == "peak" and f["rank_ele"] is None]
    if not peaks:
        return
    base = map_store.data_dir()
    arcs = [es._open_archive(base / fn) for fn in es._DEM_FILES if (base / fn).exists()]
    try:
        for arc in arcs:
            z = min(arc["zmax"], RANK_DEM_ZOOM)
            if z < arc["zmin"]:
                continue
            todo = [f for f in peaks if f["rank_ele"] is None]
            placed = []
            for f in todo:
                sx, sy = es._world_px(f["lng"], f["lat"], z)
                placed.append((int(sx), int(sy), sx, sy, f))
            placed.sort(key=lambda t: (t[0], t[1]))
            for tx, ty, sx, sy, f in placed:
                arr = es._arc_tile(arc, z, tx, ty)
                if arr is None:
                    continue
                v = es._bilinear(arr, (sx - tx) * es.TILE_PX, (sy - ty) * es.TILE_PX)
                if v == v:
                    f["rank_ele"] = float(v)
    except Exception:
        logger.exception("Peak heights could not be read; peaks rank by name")
    finally:
        for arc in arcs:
            arc["f"].close()


def _lines(features: list[dict]):
    """(ndjson line, lng, lat) for each feature that shows at some zoom.

    In importance order, not the index's: the database returns rows in no
    fixed order, and the same places written in a different order would make
    different tiles -- and different digests -- for the same data."""
    for f in sorted(features, key=_importance):
        mz = _tile_min_zoom(f["properties"])
        if mz is None:
            continue
        p = f["properties"]
        # Only what the map and the point panel read: no `source`, and
        # no detail that only repeats the kind.
        props = {k: v for k, v in p.items()
                 if v not in (None, "") and k != "source"
                 and not (k == "kind_detail" and v == p.get("kind"))}
        line = json.dumps({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [round(f["lng"], 6), round(f["lat"], 6)]},
            "properties": props,
            "tippecanoe": {"minzoom": mz},
        }, separators=(",", ":")) + "\n"
        yield line, f["lng"], f["lat"]


def digest_cells(features: list[dict]) -> dict[str, str]:
    """The per-cell digests a build of these (ranked) features would write."""
    d = _Digests()
    for line, lng, lat in _lines(features):
        d.add(lng, lat, line)
    return d.result()


def build(output: Path | None = None) -> int:
    """Build the archive from the POI index. Returns the features written."""
    from app.services import tippecanoe_writer
    output = output or path()
    db = SessionLocal()
    try:
        features = _load(db)
    finally:
        db.close()
    features = _promote_trailheads(_one_of_each(features))
    started = time.monotonic()
    _peak_heights(features)
    rank(features)
    # A build killed part-way (a restart) leaves its working copy behind:
    # some hundreds of MB, cleared by the next build.
    import shutil
    for stale in map_store.data_dir().glob(".poi-build-*"):
        shutil.rmtree(stale, ignore_errors=True)
    digests = _Digests()
    with tempfile.TemporaryDirectory(prefix=".poi-build-", dir=map_store.data_dir()) as tmp:
        nd = Path(tmp) / f"{LAYER}.ndjson"
        n = 0
        with open(nd, "w", encoding="utf-8") as fh:
            for line, lng, lat in _lines(features):
                fh.write(line)
                digests.add(lng, lat, line)
                n += 1
        if n == 0:
            output.unlink(missing_ok=True)
            digests_path(output).unlink(missing_ok=True)
            return 0
        # -r1: keep every point at every zoom it is placed at. tippecanoe thins
        # points below its base zoom by default, which would undo the ranking
        # above at random.
        tippecanoe_writer.build_overlay({LAYER: nd}, output, min_zoom=MIN_ZOOM, max_zoom=MAX_ZOOM,
                                        extra_args=["-r1"])
    # After the archive is in place, so the sidecar can name it. Until it is
    # renamed in, the old sidecar names the old archive and is ignored.
    write_digests(output, digests.result())
    logger.info("Built %s: %d of %d places in %.0fs", output.name, n, len(features),
                time.monotonic() - started)
    return n


# ── Rebuilds ────────────────────────────────────────────────────────────────
#
# The index changes when an area is built (its OSM points), when GNIS is
# imported and on a reindex. Each asks for a rebuild; one runs at a time, and
# requests that land while it runs fold into one more run after it.

_lock = threading.Lock()
_running = False
_again = False

#: Requests within this long of each other make one build: an area build
#: flushes its points and then still has minutes of tiles to make.
DEBOUNCE_S = 20.0


def request_rebuild(delay_s: float = DEBOUNCE_S) -> None:
    """Rebuild the archive in the background, soon.

    Not from a child process (machine.run_in_child), where every area is
    built: the thread would die with the child, usually before its debounce
    was even up. Asked from there, this does nothing, and the parent asks
    once the child is done (map_builds.run). Until that was so, the index
    grew with every area and the archive stayed as it was: a server left the
    places of every area added after its first one off the map, trailheads
    and springs included, while search still found them.
    """
    from app.services import machine
    if machine.IS_CHILD:
        return
    global _running, _again
    with _lock:
        if _running:
            _again = True
            return
        _running = True

    def run():
        global _running, _again
        time.sleep(delay_s)
        while True:
            try:
                build()
                map_store.write_reload_trigger()
            except Exception:
                logger.exception("Building the places archive failed")
            with _lock:
                if not _again:
                    _running = False
                    return
                _again = False

    threading.Thread(target=run, daemon=True, name="poi-tiles").start()


def ensure_built() -> None:
    """At startup: build the archive if there is none, or if the index has
    places the archive was built without (see request_rebuild: a server
    updated from a version that lost its rebuilds is put right here)."""
    if not path().exists():
        request_rebuild(delay_s=0)
        return
    db = SessionLocal()
    try:
        stale = _behind_index(db, path())
    finally:
        db.close()
    if stale:
        request_rebuild(delay_s=0)


def _behind_index(db, archive: Path) -> bool:
    """Whether a place went into the index after `archive` was written.

    Natural Earth's towns are left out of the question: poi_indexer puts
    them back at every start, so they are always newer than the archive and
    never different from what it holds. Catches additions only: a place
    removed leaves no time behind, and removals come with an area's
    teardown, which asks for a rebuild itself.
    """
    newest = db.execute(text(
        "SELECT max(created_at) FROM poi_search WHERE source IS DISTINCT FROM 'natural_earth'"
    )).scalar()
    return newest is not None and newest.timestamp() > archive.stat().st_mtime
