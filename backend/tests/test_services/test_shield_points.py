# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Route shields placed on the server: each holds its place at every zoom,
inside the areas only. Placed by MapLibre along the road lines, they slid
along the road whenever the map zoomed."""

import gzip
import math
import shutil

import mapbox_vector_tile
import pytest
from pmtiles.tile import Compression, TileType, zxy_to_tileid
from pmtiles.writer import write
from shapely.geometry import LineString

from app.services import map_store, shield_points as sp

needs_tippecanoe = pytest.mark.skipif(shutil.which("tippecanoe") is None,
                                      reason="tippecanoe not installed")

# Open ocean, in web-mercator metres and in degrees.
X0, Y0 = sp._lonlat_to_m(-140.0, -30.0)
Z = 12
EXTENT = 4096


def _road(x0, x1, y=Y0, network="US:I", text="5", z=6):
    return (network, text, z, LineString([(x0, y), (x1, y)]))


def _px(a, b, z):
    return math.dist(a, b) / sp._px_m(z)


def _shown(placed, z):
    return [p for p in placed if p[4] <= z]


def test_a_shield_once_placed_keeps_its_place_and_its_room_at_every_deeper_zoom():
    """The point of placing them here: each zoom only adds, so what showed
    at one zoom shows on the same spot at the next, still a route's spacing
    from its own route's shields and a gap from anyone's."""
    km = 1000.0
    placed = sp.place([
        _road(X0, X0 + 400 * km),
        _road(X0, X0 + 400 * km, y=Y0 + 3 * km, network="US:US", text="97"),
        _road(X0 + 50 * km, X0 + 150 * km, y=Y0 - 20 * km, network="US:WY", text="12"),
    ])
    assert len({(x, y) for x, y, *_ in placed}) == len(placed), "each spot is placed once"
    for z in range(sp.MIN_ZOOM, sp.MAX_ZOOM + 1):
        shown = _shown(placed, z)
        for i, a in enumerate(shown):
            for b in shown[i + 1:]:
                d = _px(a[:2], b[:2], z)
                assert d >= sp.GAP_PX - 1e-6
                if a[2:4] == b[2:4]:
                    assert d >= sp.SPACING_PX - 1e-6
    by_zoom = [len(_shown(placed, z)) for z in range(sp.MIN_ZOOM, sp.MAX_ZOOM + 1)]
    assert by_zoom == sorted(by_zoom) and by_zoom[0] > 0 and by_zoom[-1] > by_zoom[0]


def test_the_interstate_takes_a_crowded_spot():
    """Two routes on one road: at the first zoom either shows, the more
    important number is placed as if the other were not there and the other
    fits in around it, as the style's sort key had it among the line-placed
    shields. (Deeper, each zoom works around what the ones before placed.)"""
    interstate = _road(X0, X0 + 500_000.0, y=Y0 + 10.0)
    placed = sp.place([_road(X0, X0 + 500_000.0, network="US:WY", text="12"), interstate])
    first = min(p[4] for p in placed)
    alone = sp.place([interstate])
    assert min(p[4] for p in alone) == first
    assert [p for p in placed if p[2] == "US:I" and p[4] == first] == \
        [p for p in alone if p[4] == first]
    assert any(p[2] == "US:WY" for p in placed)


def test_a_road_drawn_only_from_a_zoom_has_no_shield_before_it():
    placed = sp.place([_road(X0, X0 + 500_000.0, z=10)])
    assert placed and min(p[4] for p in placed) == 10


def test_a_stub_across_an_areas_edge_gets_no_shield_far_out():
    """A road just inside an area is a few pixels at the overview zooms,
    and a number on it reads as clutter."""
    placed = sp.place([_road(X0, X0 + 2_000.0)])
    assert placed and min(p[4] for p in placed) >= 11


def _tile_of(lon, lat, z=Z):
    k = 1 << z
    fx = (lon + 180.0) / 360.0 * k
    r = math.radians(lat)
    fy = (1.0 - math.asinh(math.tan(r)) / math.pi) / 2.0 * k
    return int(fx), int(fy)


def _lon(x, z=Z):
    return x / (1 << z) * 360.0 - 180.0


def _lat(y, z=Z):
    return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / (1 << z)))))


def _archive(path, tiles, bounds=(-180.0, -85.0, 180.0, 85.0), max_zoom=Z):
    path.parent.mkdir(parents=True, exist_ok=True)
    with write(str(path)) as w:
        for tid in sorted(tiles):
            w.write_tile(tid, tiles[tid])
        w.finalize({"tile_type": TileType.MVT, "tile_compression": Compression.GZIP,
                    "min_zoom": 0, "max_zoom": max_zoom,
                    "min_lon_e7": int(bounds[0] * 1e7), "min_lat_e7": int(bounds[1] * 1e7),
                    "max_lon_e7": int(bounds[2] * 1e7), "max_lat_e7": int(bounds[3] * 1e7),
                    "center_lon_e7": 0, "center_lat_e7": 0, "center_zoom": 0},
                   {"name": "test", "format": "pbf"})
    return path


def _roads_tile(roads):
    """A tile whose roads layer runs each of `roads` (properties) straight
    across it, west to east, through the buffer on both sides."""
    feats = [{"geometry": f"LINESTRING (-64 {1000 + 300 * i}, {EXTENT + 64} {1000 + 300 * i})",
              "properties": props} for i, props in enumerate(roads)]
    return gzip.compress(mapbox_vector_tile.encode(
        [{"name": "roads", "features": feats}], default_options={"y_coord_down": True}), mtime=0)


@pytest.fixture
def data(tmp_path):
    """A planet basemap with a freeway across four z12 tiles, and one area
    over the western two."""
    x, y = _tile_of(-140.0, -30.0)
    road = {"kind": "highway", "kind_detail": "motorway", "network": "US:I",
            "shield_text": "5", "min_zoom": 6}
    others = [
        {"kind": "highway", "kind_detail": "motorway_link", "network": "US:I", "shield_text": "5"},
        {"kind": "major_road", "network": "US:WA", "shield_text": "123456"},
        {"kind": "minor_road", "network": "US:WA", "shield_text": "9"},
        {"kind": "major_road", "network": "US:I:Business:Loop", "shield_text": "5"},
    ]
    tiles = {zxy_to_tileid(Z, x + i, y): _roads_tile([road, *others]) for i in range(4)}
    _archive(tmp_path / "planet_basemap.pmtiles", tiles)
    area = (_lon(x), _lat(y + 1), _lon(x + 2), _lat(y))
    _archive(tmp_path / "regions" / "1" / "overlay.pmtiles",
             {zxy_to_tileid(Z, x, y): _roads_tile([])}, bounds=area)
    return tmp_path, area


def test_shields_are_placed_on_the_basemaps_roads_inside_the_areas_only(data):
    """The road runs on past the area; the shields stop at its edge, as the
    place icons do. A slip road, a number too long for the sprite's widest
    shield, a minor road and the freeway's business loop get none."""
    root, (w, s, e, n) = data
    feats = sp.shield_features(root)
    assert feats
    for point, props, z in feats:
        assert w <= point.x <= e and s <= point.y <= n
        assert props == {"network": "US:I", "shield_text": "5", "min_zoom": z}
    assert len({round(f[0].y, 4) for f in feats}) == 1, "all on the one freeway"


def test_without_the_planet_basemap_there_are_no_shields(data):
    root, _ = data
    (root / "planet_basemap.pmtiles").unlink()
    assert sp.shield_features(root) == []


@needs_tippecanoe
def test_the_public_lands_archive_carries_the_shields_with_no_public_land(data, monkeypatch):
    """An area with roads and no public land still gets its shields: the
    archive is kept for them rather than removed as empty."""
    root, _ = data
    monkeypatch.setattr(map_store, "data_dir", lambda: root)
    monkeypatch.setattr(map_store, "write_tile_versions", lambda: None)
    master = map_store.master_path(map_store.MASTER_PUBLICLANDS)
    map_store.rebuild_publiclands()
    assert master.exists()
    from pmtiles.reader import MmapSource, Reader, all_tiles
    import zlib
    seen = set()
    with open(master, "rb") as f:
        for (z, _, _), data in all_tiles(MmapSource(f)):
            layers = mapbox_vector_tile.decode(zlib.decompress(data, 47))
            for feat in layers.get("shields", {}).get("features", ()):
                seen.add((z, feat["properties"]["shield_text"]))
                assert set(feat["properties"]) == {"network", "shield_text", "min_zoom"}
    assert seen and min(z for z, _ in seen) >= 5


def test_a_us_shield_stands_for_a_routes_own_network_only():
    """A business loop carries its Interstate's number under `US:I:Business:Loop`,
    and the city street it runs along read as the Interstate itself."""
    for network in ("US:I", "US:US", "US:WA", "CA:BC", "CA:AB:primary", ""):
        assert sp._signed(network), network
    for network in ("US:I:Business:Loop", "US:I:Business:Spur", "US:US:Business",
                    "US:US:Historic", "US:US:Future", "US:WA:Spur", "US:ID:Clark", "US:BIA"):
        assert not sp._signed(network), network
