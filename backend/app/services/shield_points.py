# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Route shields, placed once on the server, inside the areas' high-res map.

The map used to place shields itself, along the basemap's road lines
(`symbol-placement: line`). MapLibre places line symbols per tile, from each
tile's own geometry, so every zoom put them somewhere slightly different and
they slid along the road as the map zoomed. Here each shield is a point with
the zoom it first shows at, written into master_publiclands' `shields` layer
(map_store.rebuild_publiclands), and drawn where it was put at every zoom.

Only inside the areas (`area_bounds`): the areas are the high-res map, the
part that gets icons. Outside them the map has no shields, as it has no
place icons.

**Placement.** The roads are the planet basemap's at its deepest zoom (the
same lines the map draws there), kind highway or major_road with a route
number short enough for a shield, slip roads left out. Every zoom from
`MIN_ZOOM` to `MAX_ZOOM` adds shields to the ones before it, where a candidate
on the road is at least `SPACING_PX` from the same route's shields and
`GAP_PX` from any other shield, measured in that zoom's pixels. A zoom only
ever adds, and pixels between two places double with each zoom, so a shield
placed at one zoom is just as far from the others at every deeper one, and
never moves. The road pieces are taken as the tiles cut them and not joined
(each tile simplifies a road its own way, so the cut ends seldom meet): the
spacing is measured between points, so it holds across a tile edge, and the
two carriageways of a divided road are too close (`GAP_PX`) to both get one.
A route only just inside an area is told by its length there in all
(`ROUTE_MIN_PX`).
Interstates are placed first at each zoom, then US routes, then the rest, so
the more important number wins a crowded spot.

**Whose number.** In the US a shield is drawn only for a route's own network:
`US:I`, `US:US` or a state's `US:XX` (`_signed`). OSM tags a business loop,
spur, alternate, historic or future route, and a county's, with the parent
network and a suffix (`US:I:Business:Loop`) and the same number, so a city's
main street through a business loop read as the Interstate it loops off. The
sprite has no shield of those, and the road's own number is the one that
matters to someone reading the map. Other countries' networks are kept as
they are, drawn in the plain shield.
"""

from __future__ import annotations

import logging
import math
import zlib
from pathlib import Path
from typing import Iterable

from shapely.geometry import LineString, Point, box

logger = logging.getLogger(__name__)

MIN_ZOOM = 6
#: Placement goes on past the master's top zoom (z12, overzoomed): those
#: shields are in its z12 tiles, and the style holds each back to its zoom.
MAX_ZOOM = 15
#: From one shield of a route to its next, at the zoom it is placed.
SPACING_PX = 300.0
#: From any shield to any other.
GAP_PX = 64.0
#: Candidates along a road, in web-mercator metres: a tenth of the closest
#: spacing (SPACING_PX at MAX_ZOOM is about 720 m).
STEP_M = 70.0
#: A route with less road than this many pixels inside the areas at a zoom
#: gets no shield there: a stub where a road crosses an area's edge is not
#: worth a number.
ROUTE_MIN_PX = 64.0
KINDS = frozenset({"highway", "major_road"})
#: The sprite's widest shield fits five characters (labels.js SHIELD_LEN).
MAX_TEXT = 5

_WORLD_M = 2 * math.pi * 6378137.0
_HALF = _WORLD_M / 2


def _px_m(z: int) -> float:
    """Web-mercator metres in one pixel at zoom z (512 px tiles, as the map)."""
    return _WORLD_M / (512.0 * 2**z)


def _lonlat_to_m(lon: float, lat: float) -> tuple[float, float]:
    lat = max(-85.0511, min(85.0511, lat))
    return (lon / 360.0 * _WORLD_M,
            math.log(math.tan(math.pi / 4 + math.radians(lat) / 2)) * 6378137.0)


def _m_to_lonlat(x: float, y: float) -> tuple[float, float]:
    return (x / _WORLD_M * 360.0,
            math.degrees(2 * math.atan(math.exp(y / 6378137.0)) - math.pi / 2))


def _signed(network: str) -> bool:
    """Whether a road's network is one a shield stands for (see Whose number
    above): anything outside the US, and in it only `US:I`, `US:US` and a
    state's own `US:XX`."""
    if not network.startswith("US:"):
        return True
    rest = network[3:]
    return rest in ("I", "US") or (len(rest) == 2 and rest.isalpha())


def _rank(network: str) -> int:
    """The style's SHIELD_KIND order: Interstates, US routes, state, others."""
    if network == "US:I":
        return 0
    if network == "US:US":
        return 1
    if network.startswith("US:"):
        return 2
    return 3


def area_bounds(data_dir: Path) -> list[tuple[float, float, float, float]]:
    """(west, south, east, north) of each area's high-res parts: their
    archives are clipped to the area (tippecanoe_writer.build_overlay), so
    their bounds are where the area's map is."""
    from pmtiles.reader import MmapSource

    from app.services.landuse_labels import _Directory

    out = []
    for p in sorted((data_dir / "regions").glob("*/overlay*.pmtiles")):
        if ".building" in p.name:
            continue
        try:
            with open(p, "rb") as f:
                h = _Directory(MmapSource(f)).header
        except Exception:  # a part being written, or not an archive: no box
            continue
        w, s = h["min_lon_e7"] / 1e7, h["min_lat_e7"] / 1e7
        e, n = h["max_lon_e7"] / 1e7, h["max_lat_e7"] / 1e7
        if w < e and s < n:
            out.append((w, s, e, n))
    return out


def _roads(path: Path, boxes: list) -> list[tuple[str, str, int, LineString]]:
    """(network, shield text, the road's own zoom, piece in mercator metres)
    for each shielded road piece inside `boxes`, each tile's piece cut to the
    tile so a road in two tiles' buffers is counted once."""
    import mapbox_vector_tile
    from pmtiles.reader import MmapSource
    from pmtiles.tile import Compression, TileType, zxy_to_tileid

    from app.services import landuse_labels as ll

    areas = [box(*_lonlat_to_m(w, s), *_lonlat_to_m(e, n)) for w, s, e, n in boxes]
    out = []
    with open(path, "rb") as f:
        archive = ll._Directory(MmapSource(f))
        h = archive.header
        gzipped = h["tile_compression"] == Compression.GZIP
        if h["tile_type"] != TileType.MVT or not (
                gzipped or h["tile_compression"] == Compression.NONE):
            logger.warning("Planet basemap at %s is not gzip or plain vector tiles: no shields", path)
            return []
        z = h["max_zoom"]
        k = 1 << z
        size = _WORLD_M / k
        tiles: set[tuple[int, int]] = set()
        for b in boxes:
            tiles |= ll._tiles(b, z)
        for tile_id, x, y in sorted((zxy_to_tileid(z, x, y), x, y) for x, y in tiles):
            at = archive.find(tile_id)
            if at is None:
                continue
            data = archive.get(*at)
            layer = ll._layer(zlib.decompress(data, 47) if gzipped else data, b"roads")
            if layer is None:
                continue
            decoded = mapbox_vector_tile.decode(
                layer, default_options={"y_coord_down": True}).get("roads", {})
            extent = decoded.get("extent", 4096)
            x0, y0 = x * size - _HALF, _HALF - y * size
            scale = size / extent
            # The tile's own square, in metres, and the areas' part of it.
            square = box(x0, y0 - size, x0 + size, y0)
            inside = [a.intersection(square) for a in areas if a.intersects(square)]
            for feat in decoded.get("features", ()):
                p = feat["properties"]
                text = str(p.get("shield_text") or "")
                network = str(p.get("network") or "")
                if (p.get("kind") not in KINDS or not text or len(text) > MAX_TEXT
                        or not _signed(network)
                        or str(p.get("kind_detail") or "").endswith("_link")):
                    continue
                g = feat["geometry"]
                lines = ([g["coordinates"]] if g["type"] == "LineString"
                         else g["coordinates"] if g["type"] == "MultiLineString" else [])
                for coords in lines:
                    if len(coords) < 2:
                        continue
                    line = LineString([(x0 + px * scale, y0 - py * scale) for px, py in coords])
                    for part in inside:
                        piece = line.intersection(part)
                        for seg in getattr(piece, "geoms", [piece]):
                            if isinstance(seg, LineString) and seg.length > 0:
                                out.append((network, text,
                                            math.ceil(p.get("min_zoom") or 0), seg))
    return out


def place(roads: Iterable[tuple[str, str, int, LineString]]) -> list[tuple[float, float, str, str, int]]:
    """(x, y, network, text, zoom) of each shield, in mercator metres.

    Grid buckets of the zoom's GAP_PX and SPACING_PX make each test a look at
    the nine cells around the candidate."""
    # Candidates, grouped by route; the route's order is the order it places.
    # Each candidate keeps its road's own zoom: a stretch the basemap draws
    # only later gets no shield before it.
    routes: dict[tuple[str, str], list[tuple[float, float, int]]] = {}
    length: dict[tuple[str, str], float] = {}
    for network, text, road_z, piece in roads:
        route = (network, text)
        length[route] = length.get(route, 0.0) + piece.length
        cands = routes.setdefault(route, [])
        for i in range(int(piece.length // STEP_M) + 1):
            pt = piece.interpolate(min(piece.length, (i + 0.5) * STEP_M))
            cands.append((pt.x, pt.y, road_z))
    order = sorted(routes, key=lambda r: (_rank(r[0]), r[0], r[1]))

    placed: list[tuple[float, float, str, str, int]] = []
    taken: set[tuple[int, int]] = set()   # candidates already placed: (route, index)
    for z in range(MIN_ZOOM, MAX_ZOOM + 1):
        gap = GAP_PX * _px_m(z)
        spacing = SPACING_PX * _px_m(z)
        near: dict[tuple[int, int], list[tuple[float, float]]] = {}
        own: dict[tuple[str, str], dict[tuple[int, int], list[tuple[float, float]]]] = {}
        for x, y, net, text, _ in placed:
            near.setdefault((int(x // gap), int(y // gap)), []).append((x, y))
            own.setdefault((net, text), {}).setdefault(
                (int(x // spacing), int(y // spacing)), []).append((x, y))

        def clear(grid, cell, x, y, d):
            cx, cy = int(x // cell), int(y // cell)
            return all((x - ox) ** 2 + (y - oy) ** 2 >= d * d
                       for i in (-1, 0, 1) for j in (-1, 0, 1)
                       for ox, oy in grid.get((cx + i, cy + j), ()))

        for ri, route in enumerate(order):
            if length[route] < ROUTE_MIN_PX * _px_m(z):
                continue
            mine = own.setdefault(route, {})
            for ci, (x, y, road_z) in enumerate(routes[route]):
                if (ri, ci) in taken or road_z > z:
                    continue
                if not (clear(mine, spacing, x, y, spacing) and clear(near, gap, x, y, gap)):
                    continue
                taken.add((ri, ci))
                placed.append((x, y, route[0], route[1], z))
                near.setdefault((int(x // gap), int(y // gap)), []).append((x, y))
                mine.setdefault((int(x // spacing), int(y // spacing)), []).append((x, y))
    return placed


def shield_features(data_dir: Path, basemap: Path | None = None) -> list:
    """`(Point, properties, min_zoom)` of every shield in the areas, for
    tippecanoe_writer.features_to_ndjson. None without an area or without the
    planet basemap."""
    from app.services.pmtiles_extract import is_complete_archive

    basemap = basemap or data_dir / "planet_basemap.pmtiles"
    if not is_complete_archive(basemap):
        return []
    boxes = area_bounds(data_dir)
    if not boxes:
        return []
    out = []
    for x, y, network, text, z in place(_roads(basemap, boxes)):
        lon, lat = _m_to_lonlat(x, y)
        out.append((Point(lon, lat),
                    {"network": network, "shield_text": text, "min_zoom": z}, z))
    return out
