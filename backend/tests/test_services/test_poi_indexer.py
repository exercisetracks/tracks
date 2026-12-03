# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""An area's basemap places, indexed from the master detail archive.

Since the server keeps each map once, an area has no tiles of its own after
its build; these are what keep "cafe" answering after a restart.
"""

import math

import mapbox_vector_tile
from pmtiles.tile import Compression, TileType, zxy_to_tileid
from pmtiles.writer import Writer
from sqlalchemy import text

from app.services import map_store, poi_indexer

Z = 15


def _tile_of(lng, lat):
    n = 2 ** Z
    x = int((lng + 180) / 360 * n)
    y = int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)
    return x, y


def _pixel(lng, lat, x, y):
    n = 2 ** Z
    px = ((lng + 180) / 360 * n - x) * 4096
    py = ((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n - y) * 4096
    return round(px), round(py)


def _archive(path, places):
    """A z15 archive holding `places` [(osm_id, name, kind, lng, lat)]."""
    tiles = {}
    for osm_id, name, kind, lng, lat in places:
        x, y = _tile_of(lng, lat)
        tiles.setdefault((x, y), []).append({
            "geometry": "POINT(%d %d)" % _pixel(lng, lat, x, y),
            "properties": {"name": name, "kind": kind, "min_zoom": 15},
            "id": osm_id,
        })
    with open(path, "wb") as f:
        writer = Writer(f)
        for (x, y), features in sorted(tiles.items(), key=lambda t: zxy_to_tileid(Z, *t[0])):
            data = mapbox_vector_tile.encode([{"name": "pois", "features": features}],
                                             default_options={"y_coord_down": True})
            writer.write_tile(zxy_to_tileid(Z, x, y), data)
        writer.finalize({
            "tile_type": TileType.MVT, "tile_compression": Compression.NONE,
            "min_zoom": Z, "max_zoom": Z,
            "min_lon_e7": -1800000000, "min_lat_e7": -850000000,
            "max_lon_e7": 1800000000, "max_lat_e7": 850000000,
            "center_zoom": Z, "center_lon_e7": 0, "center_lat_e7": 0,
        }, {})


def _names(db, source=None):
    sql = "SELECT name FROM poi_search" + (" WHERE source = :s" if source else "") + " ORDER BY name"
    return [r.name for r in db.execute(text(sql), {"s": source})]


def test_an_areas_cafes_are_found_in_the_master(db, tmp_path, monkeypatch):
    path = tmp_path / "master.pmtiles"
    _archive(path, [
        (1, "Corner Cafe", "cafe", -120.50, 44.50),
        (2, "Fuel Stop", "fuel", -120.40, 44.60),
        (3, "Outside Cafe", "cafe", -119.50, 44.50),
    ])
    monkeypatch.setattr(map_store, "master_path", lambda name: path)
    assert poi_indexer.index_area((-121, 44, -120, 45)) == 2
    assert _names(db, "pois") == ["Corner Cafe", "Fuel Stop"]


def test_indexing_an_area_again_replaces_its_places_and_keeps_the_rest(db, tmp_path, monkeypatch):
    """A rebuild must not double every cafe, nor touch GNIS or another area."""
    path = tmp_path / "master.pmtiles"
    _archive(path, [(1, "Corner Cafe", "cafe", -120.50, 44.50)])
    monkeypatch.setattr(map_store, "master_path", lambda name: path)
    db.execute(text(
        "INSERT INTO poi_search (name, kind, lat, lng, source) VALUES "
        "('Granite Peak', 'peak', 44.5, -120.5, 'gnis'), "
        "('Elsewhere Cafe', 'cafe', 44.5, -110.5, 'pois')"))
    poi_indexer.index_area((-121, 44, -120, 45))
    poi_indexer.index_area((-121, 44, -120, 45))
    assert _names(db) == ["Corner Cafe", "Elsewhere Cafe", "Granite Peak"]


def test_an_area_with_no_master_yet_is_left_for_later(tmp_path, monkeypatch):
    monkeypatch.setattr(map_store, "master_path", lambda name: tmp_path / "missing.pmtiles")
    assert poi_indexer.index_area((-121, 44, -120, 45)) is None


def test_the_startup_reindex_keeps_the_areas_places(db, tmp_path, monkeypatch):
    """It used to delete them and re-read per-area archives that no longer
    exist, so every restart emptied search of cafes."""
    monkeypatch.setattr(poi_indexer, "index_natural_earth", lambda data_dir: 0)
    db.execute(text(
        "INSERT INTO poi_search (name, kind, lat, lng, source) VALUES "
        "('Corner Cafe', 'cafe', 44.5, -120.5, 'pois'), "
        "('Old City', 'locality', 44.5, -120.5, 'natural_earth')"))
    poi_indexer.full_reindex()
    assert _names(db) == ["Corner Cafe"]
