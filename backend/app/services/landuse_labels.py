# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Build-time ranking of public-land names: the ``label_z`` on each centre point.

Replaces the two runtime rankers, ``usePublicLandLabelRank.js`` (web) and
``PublicLandLabelRank.kt`` (phone). They ran on every camera idle, queried
whatever tiles happened to be loaded, and rewrote a GeoJSON source / style
filter from the result, which reloaded or emptied the tile cache each time and
made the winners depend on what had been panned over. Ranked once from the
whole dataset here, the answer is the same on every client, offline, and costs
the client nothing.

The rule is the runtime one: a world-aligned grid of 120 px cells on 512 px
tiles (Web Mercator), best candidate first; a label wins a zoom when neither
its cell nor any of the eight around it is taken, and a winner keeps its cells
at every deeper zoom. At each zoom the basemap's town names claim their cells
first, the ones the runtime would have found in that zoom's tiles.
``label_z`` is the zoom at which a label first wins.

Where this differs from the runtime rule:
- Priority. The runtime sorts by the polygon's ``min_zoom`` grade, then by
  name; those are all it can see in a tile. The build also has the area, so
  ties in grade go to the larger area, then to ``cat`` and position. Name is
  not an input (it is not stable across the sources merged here).
- The runtime dedupes by name, because a name can arrive once per tile. The
  caller of this function passes one candidate per label, so it does not.
- The runtime hides a label that finds no free cell by z17. A label that finds
  none by ``max_zoom`` gets ``max_zoom`` here instead: the overlay's layer
  has no "never", and by then the cells are as small as they will get.
  Overlap there is accepted rather than silently losing a name.
- The runtime grants only when ``ceil(grade) <= z``; here a label's own
  ``min_zoom`` is that floor, and it is clamped into [min_zoom, max_zoom].
- Towns. The runtime blocked with the localities in the tiles loaded at each
  zoom. Here, for z4-z9, a town blocks at a zoom only if the planet's tile at
  that zoom holds it (the basemap thins its places below z10, so a town graded
  early can still be missing there, and is not drawn); from z10 on, the z10
  tiles stand for every deeper zoom (basemap_towns). The one difference left
  is past z10: villages first shown deeper than z10 are not in those tiles,
  and do not block.
"""

from __future__ import annotations

import io
import logging
import math
import zlib
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import NamedTuple

import numpy as np
from pmtiles.reader import MmapSource
from pmtiles.tile import (
    Compression, TileType, deserialize_directory, deserialize_header, find_tile, write_varint,
    zxy_to_tileid,
)

logger = logging.getLogger(__name__)

WORLD_PX = 512  # world width in px at z0: MapLibre's tile size
CELL_PX = 120  # footprint of one wrapped area name plus its halo


class LabelCandidate(NamedTuple):
    lon: float
    lat: float
    area_m2: float
    cat: str
    min_zoom: int  # the polygon's own grade: label_z is never below it


class Town(NamedTuple):
    """A town name that blocks from `min_zoom` to `max_zoom` (None: no end)."""
    lon: float
    lat: float
    min_zoom: int
    max_zoom: int | None = None


def _cells(lon: np.ndarray, lat: np.ndarray, z: int) -> np.ndarray:
    """One int64 key per point: its grid cell at zoom z (the web's ``cellKey``)."""
    n = WORLD_PX * 2.0**z / CELL_PX
    x = np.floor((lon + 180.0) / 360.0 * n).astype(np.int64)
    s = np.sin(np.radians(np.clip(lat, -85.0511, 85.0511)))
    y = np.floor((0.5 - np.log((1 + s) / (1 - s)) / (4 * math.pi)) * n).astype(np.int64)
    # Offset so the neighbours of an edge cell stay non-negative and unique.
    return (x + 1) * (1 << 32) + (y + 1)


def _around(key: int) -> list[int]:
    return [key + dx * (1 << 32) + dy for dx in (-1, 0, 1) for dy in (-1, 0, 1)]


def rank_label_zooms(
    labels: Sequence[LabelCandidate],
    towns: Sequence[Town],
    *,
    min_zoom: int = 4,
    max_zoom: int = 14,
) -> list[int]:
    """The ``label_z`` of each label, in input order."""
    n = len(labels)
    if n == 0:
        return []
    lon = np.fromiter((c.lon for c in labels), float, n)
    lat = np.fromiter((c.lat for c in labels), float, n)
    floor_z = np.clip(np.fromiter((c.min_zoom for c in labels), int, n), min_zoom, max_zoom)
    # Strongest first; every key is an input value, so shuffling the input
    # cannot change the order. The index is the last resort for exact twins.
    order = sorted(
        range(n),
        key=lambda i: (
            labels[i].min_zoom, -labels[i].area_m2, labels[i].cat,
            labels[i].lon, labels[i].lat, i,
        ),
    )
    t_lon = np.fromiter((t.lon for t in towns), float, len(towns))
    t_lat = np.fromiter((t.lat for t in towns), float, len(towns))
    t_min = np.fromiter((t.min_zoom for t in towns), int, len(towns))
    t_max = np.fromiter(
        (max_zoom if t.max_zoom is None else t.max_zoom for t in towns), int, len(towns))

    result = np.full(n, max_zoom, dtype=int)
    won: list[int] = []
    pending = order
    for z in range(min_zoom, max_zoom + 1):
        # Blocking is symmetric, so "any of my nine cells is taken" is "my
        # cell is in the dilation of the taken ones": one lookup per label.
        blocked: set[int] = set()
        if len(towns):
            here = (t_min <= z) & (z <= t_max)
            for k in np.unique(_cells(t_lon[here], t_lat[here], z)).tolist():
                blocked.update(_around(k))
        if won:
            w = np.array(won)
            for k in np.unique(_cells(lon[w], lat[w], z)).tolist():
                blocked.update(_around(k))
        cells = _cells(lon, lat, z).tolist()
        floors = floor_z.tolist()
        still = []
        for i in pending:
            if floors[i] > z:
                still.append(i)
                continue
            c = cells[i]
            if c in blocked:
                still.append(i)
                continue
            blocked.update(_around(c))
            result[i] = z
            won.append(i)
        pending = still
        if not pending:
            break
    return result.tolist()


# ── Towns: the basemap's own places ───────────────────────────────────────────
#
# The town names a label must not crowd are the ones the basemap draws: the
# localities of its places layer, the layer the runtime rankers queried, each
# with the min_zoom the basemap style shows its name from (graded by the
# basemap from population, not by OSM's place class). OSM place nodes from the
# region's extract were tried first and dropped: graded by class they blocked
# every city from z5, so hardly a name showed at overview, and keeping them in
# the extract meant changing its filter, which re-downloads every install's
# extracts (osmium_runner keeps only the filtered copy).

#: The planet basemap global_overview downloads into map_data_dir.
PLANET_BASEMAP = "planet_basemap.pmtiles"

#: The deepest zoom the towns are read at, standing for every zoom past it.
#: Its tiles hold every locality shown at or before it, and the villages shown
#: from z11, each with its own min_zoom; the names first shown deeper than that
#: are left out and do not block.
TOWN_ZOOM = 10

#: The shallowest. Each zoom from here to TOWN_ZOOM is read on its own: the
#: basemap thins its places below z10 (on the dev planet a z8 tile held about
#: four in five of the localities graded z8 or earlier), and a town missing
#: from a zoom's tiles is not drawn there, so blocking with it would cost a
#: public-land name at the overview zooms for nothing.
TOWN_MIN_ZOOM = 4


def _reach_deg(z: int) -> float:
    """How far from a label, in degrees, a town at zoom z can block it: it
    takes its own cell and the eight around it (rank_label_zooms), so less than
    two cells. A cell is no taller in degrees than it is wide (Mercator)."""
    return 2.0 * 360.0 * CELL_PX / (WORLD_PX * 2.0**z)


def _varint(buf: bytes, i: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        b = buf[i]
        i += 1
        value |= (b & 0x7F) << shift
        if b < 0x80:
            return value, i
        shift += 7


def _skip(buf: bytes, i: int, wire: int) -> int:
    """Past one protobuf field's value, of wire type `wire`."""
    if wire == 0:
        return _varint(buf, i)[1]
    if wire == 2:
        n, i = _varint(buf, i)
        return i + n
    if wire == 1:
        return i + 8
    if wire == 5:
        return i + 4
    raise ValueError(f"protobuf wire type {wire}")


def _layer(tile: bytes, name: bytes) -> bytes | None:
    """The vector tile `tile` (uncompressed) cut down to its layer `name`, or None.

    A basemap tile is mostly buildings, roads and water, and mapbox_vector_tile
    decodes every layer of a tile, every property of every feature. Walking the
    tile's top-level fields to keep the one layer, and decoding only that, is
    what makes a region's towns take seconds rather than minutes.
    """
    i, n = 0, len(tile)
    while i < n:
        key, i = _varint(tile, i)
        if key != 0x1A:  # not field 3 (a layer), length-delimited
            i = _skip(tile, i, key & 7)
            continue
        size, start = _varint(tile, i)
        i = end = start + size
        j = start
        while j < end:  # the layer's name is field 1, written first in practice
            k, j = _varint(tile, j)
            if k != 0x0A:
                j = _skip(tile, j, k & 7)
                continue
            m, j = _varint(tile, j)
            if tile[j:j + m] == name:
                out = io.BytesIO()
                out.write(b"\x1a")
                write_varint(out, size)
                out.write(tile[start:end])
                return out.getvalue()
            break
    return None


def _localities(data: bytes, gzipped: bool) -> list[tuple[int, int, int, float]]:
    """(x, y, extent, min_zoom) of each locality in one basemap tile, in tile
    pixels, y down — the ones in its buffer too."""
    import mapbox_vector_tile

    tile = zlib.decompress(data, 47) if gzipped else data  # 47: a gzip or zlib header
    places = _layer(tile, b"places")
    if places is None:
        return []
    layer = mapbox_vector_tile.decode(
        places, default_options={"y_coord_down": True}).get("places", {})
    extent = layer.get("extent", 4096)
    out = []
    for f in layer.get("features", ()):
        p = f["properties"]
        # The runtime rankers' filter: cities, towns and villages, not the
        # neighbourhoods, regions and countries the layer also holds.
        if p.get("kind") != "locality" or f["geometry"]["type"] != "Point":
            continue
        x, y = f["geometry"]["coordinates"]
        out.append((x, y, extent, p.get("min_zoom", 0)))
    return out


class _Directory:
    """Tile lookups in one PMTiles archive, its directories parsed once.

    pmtiles' Reader.get parses every directory on the way down to each tile it
    reads, which costs more than the tile when thousands are read in a row.
    Read in tile-id order, a leaf serves a run of lookups and is then done
    with, so only the last few are kept.
    """

    def __init__(self, get):
        self.get = get
        self.header = deserialize_header(get(0, 127))
        self._dirs: dict[int, list] = {}

    def _entries(self, offset: int, length: int) -> list:
        entries = self._dirs.get(offset)
        if entries is None:
            if len(self._dirs) > 32:
                self._dirs.clear()
            entries = self._dirs[offset] = deserialize_directory(self.get(offset, length))
        return entries

    def find(self, tile_id: int) -> tuple[int, int] | None:
        """(offset, length) of a tile's bytes; None when the archive lacks it."""
        h = self.header
        offset, length = h["root_offset"], h["root_length"]
        for _ in range(4):  # the root, then at most three levels of leaves
            e = find_tile(self._entries(offset, length), tile_id)
            if e is None:
                return None
            if e.run_length:
                return h["tile_data_offset"] + e.offset, e.length
            offset, length = h["leaf_directory_offset"] + e.offset, e.length
        return None


def _tiles(bbox: tuple[float, float, float, float], z: int) -> set[tuple[int, int]]:
    """The (x, y) tiles at zoom z a lon/lat box touches. Neither this nor the
    ranking grid wraps at the antimeridian, so a box is clamped to it."""
    w, s, e, n = bbox
    k = 1 << z

    def col(lon):
        return min(k - 1, max(0, int((lon + 180.0) / 360.0 * k)))

    def row(lat):
        r = math.radians(max(-85.0511, min(85.0511, lat)))
        return min(k - 1, max(0, int((1.0 - math.asinh(math.tan(r)) / math.pi) / 2.0 * k)))

    return {(x, y) for x in range(col(w), col(e) + 1) for y in range(row(n), row(s) + 1)}


def basemap_towns(
    bboxes: Iterable[tuple[float, float, float, float]],
    *,
    path: str | Path | None = None,
    zoom: int = TOWN_ZOOM,
    min_zoom: int = TOWN_MIN_ZOOM,
) -> list[Town]:
    """The towns that can crowd a label inside any of `bboxes`, for
    rank_label_zooms. Each box is (west, south, east, north) and must not cross
    the antimeridian.

    Read from the planet basemap at `path` (default: the installed one),
    decoding only the places layer of its tiles around the boxes. Each zoom
    from `min_zoom` up to `zoom` is read on its own, and a town found there
    blocks at that zoom alone; the towns at `zoom` (or the archive's deepest,
    if it stops short of that) block at it and every zoom past it. Either way
    a town blocks only from its own min_zoom (``min_zoom > z`` hides it, as the
    runtime had it, so it blocks from the ceiling). A place near a tile edge is
    repeated in the buffers of the tiles around it, and counted only in the
    tile it lies in.
    """
    if path is None:
        from app.config import settings
        path = Path(settings.map_data_dir) / PLANET_BASEMAP
    from app.services.pmtiles_extract import is_complete_archive

    boxes = list(bboxes)
    if not boxes:
        return []
    if not is_complete_archive(path):
        # No planet basemap: maps were never turned on, the install still has
        # only the legacy z0-7 overview, or the download is still running. The
        # names are then ranked against each other only, and a town name can
        # sit beside one until the area is built again with the planet there.
        logger.info("No planet basemap at %s: public-land names ranked without towns", path)
        return []
    towns: list[Town] = []
    with open(path, "rb") as f:
        archive = _Directory(MmapSource(f))
        h = archive.header
        gzipped = h["tile_compression"] == Compression.GZIP
        if h["tile_type"] != TileType.MVT or not (
                gzipped or h["tile_compression"] == Compression.NONE):
            logger.warning("Planet basemap at %s is not gzip or plain vector tiles: "
                           "public-land names ranked without towns", path)
            return []
        top = min(zoom, h["max_zoom"])
        for z in range(min(min_zoom, top), top + 1):
            for lon, lat, mz in _towns_at(archive, gzipped, boxes, z):
                if z < top:
                    if mz <= z:
                        towns.append(Town(lon, lat, z, z))
                else:
                    towns.append(Town(lon, lat, max(z, mz), None))
    return towns


def _towns_at(archive: _Directory, gzipped: bool, boxes: list, z: int):
    """(lon, lat, ceil(min_zoom)) of the localities in the zoom-z tiles that can
    reach a label in `boxes`."""
    m = _reach_deg(z)
    padded = [(w - m, s - m, e + m, n + m) for w, s, e, n in boxes]
    tiles: set[tuple[int, int]] = set()
    for b in padded:
        tiles |= _tiles(b, z)
    k = 1 << z
    # Identical tiles (open sea, empty land) are stored once; decode each once.
    decoded: dict[tuple[int, int], list] = {}
    for tile_id, x, y in sorted((zxy_to_tileid(z, x, y), x, y) for x, y in tiles):
        at = archive.find(tile_id)
        if at is None:
            continue
        places = decoded.get(at)
        if places is None:
            places = decoded[at] = _localities(archive.get(*at), gzipped)
        for px, py, extent, mz in places:
            if not (0 <= px < extent and 0 <= py < extent):
                continue  # another tile's place, in this one's buffer
            lon = (x + px / extent) / k * 360.0 - 180.0
            lat = math.degrees(math.atan(math.sinh(
                math.pi * (1.0 - 2.0 * (y + py / extent) / k))))
            # A tile reaches past the padded boxes; the towns out there cannot
            # block, and at z4 a tile spans a fifth of a continent.
            if any(w <= lon <= e and s <= lat <= n for w, s, e, n in padded):
                yield lon, lat, math.ceil(mz)
