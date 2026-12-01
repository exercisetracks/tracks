# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The masters-only map store: adding an area's tiles, removing them, and the
overlay union. Built on small real archives, since what matters is which tiles
end up in the file go-pmtiles serves."""

import pytest
from pmtiles.tile import Compression, TileType, tileid_to_zxy, zxy_to_tileid
from pmtiles.writer import write
from shapely.geometry import box

from app.config import settings
from app.services import map_store, tile_archives


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "map_data_dir", str(tmp_path))
    monkeypatch.setattr(map_store, "_publiclands_failed", None)
    return tmp_path


def _archive(path, tiles: dict):
    """tiles: {(z, x, y): bytes}"""
    with write(str(path)) as w:
        for zxy in sorted(tiles, key=lambda t: zxy_to_tileid(*t)):
            w.write_tile(zxy_to_tileid(*zxy), tiles[zxy])
        w.finalize({"tile_type": TileType.PNG, "tile_compression": Compression.NONE,
                    "min_zoom": 10, "max_zoom": 10, "min_lon_e7": 0, "min_lat_e7": 0,
                    "max_lon_e7": 0, "max_lat_e7": 0, "center_lon_e7": 0, "center_lat_e7": 0,
                    "center_zoom": 10}, {})
    return path


def _zxys(path):
    return {tileid_to_zxy(t) for t in tile_archives.tile_ids(path)}


def _tiles_in(lonlat_box, z=10):
    """Every z10 tile whose bounds intersect the box."""
    w, s, e, n = lonlat_box
    out = set()
    for x in range(2 ** z):
        tw, _, te, _ = map_store.tile_bounds(z, x, 0)
        if te < w or tw > e:
            continue
        for y in range(2 ** z):
            _, ts, _, tn = map_store.tile_bounds(z, x, y)
            if tn < s or ts > n:
                continue
            out.add((z, x, y))
    return out


A = (-121.0, 44.0, -120.0, 45.0)
B = (-120.0, 44.0, -119.0, 45.0)   # shares A's eastern edge


def test_publishing_an_area_adds_its_tiles_and_the_new_ones_win(store):
    master = map_store.master_path(map_store.MASTER_DEM)
    _archive(master, {(10, 1, 1): b"old", (10, 2, 2): b"old"})
    part = _archive(store / "part.pmtiles", {(10, 2, 2): b"new", (10, 3, 3): b"new"})
    assert map_store.publish(map_store.MASTER_DEM, part) == 3
    with open(master, "rb") as f:
        from pmtiles.reader import MmapSource, Reader
        r = Reader(MmapSource(f))
        assert r.get(10, 2, 2) == b"new"
        assert r.get(10, 1, 1) == b"old"
        assert r.header()["clustered"], "written in tile order, no cluster pass needed"


def test_removing_an_area_keeps_the_tiles_a_neighbour_still_touches(store):
    """The border tiles between two areas belong to both. Removing one must
    leave them for the other — and take everything only it needed."""
    a_tiles, b_tiles = _tiles_in(A), _tiles_in(B)
    master = map_store.master_path(map_store.MASTER_BASEMAP)
    _archive(master, {t: b"x" for t in a_tiles | b_tiles})
    map_store.drop_area(map_store.MASTER_BASEMAP, box(*A), box(*B))
    left = _zxys(master)
    assert left == b_tiles
    assert a_tiles & b_tiles, "the areas should share a border band"


def test_removing_the_last_area_removes_the_archive(store):
    """An empty master must stop serving what it held, not be left behind."""
    master = map_store.master_path(map_store.MASTER_CONTOURS)
    _archive(master, {t: b"x" for t in _tiles_in(A)})
    map_store.drop_area(map_store.MASTER_CONTOURS, box(*A), None)
    assert not master.exists()


def test_the_overlay_is_the_union_of_every_areas_parts(store, monkeypatch):
    """Parts are joined feature by feature (tippecanoe_writer.merge_overlays),
    never by tile id, which would drop one side of every border tile."""
    from app.services import tippecanoe_writer
    for rid, names in ((3, ["overlay.pmtiles"]), (5, ["overlay.pmtiles", "overlay-from-9.pmtiles"])):
        d = map_store.area_dir(rid)
        d.mkdir(parents=True)
        for n in names:
            (d / n).write_bytes(b"part")
    (map_store.area_dir(7)).mkdir()   # an area with no overlay yet
    seen = {}
    monkeypatch.setattr(tippecanoe_writer, "merge_overlays",
                        lambda parts, out, **k: seen.setdefault("parts", parts))
    map_store.rebuild_overlay()
    assert [p.split("/regions/")[1] for p in seen["parts"]] == [
        "3/overlay.pmtiles", "5/overlay-from-9.pmtiles", "5/overlay.pmtiles"]


def test_no_overlay_parts_left_removes_the_served_overlay(store):
    master = map_store.master_path(map_store.MASTER_OVERLAY)
    master.write_bytes(b"stale")
    assert map_store.rebuild_overlay() == 0
    assert not master.exists()


# ── Public lands ─────────────────────────────────────────────────────────────
# master_publiclands is the union of every area's parcel files, built by real
# tippecanoe: what matters is which names and shapes a browser would get.

def _parcels(rid, parcels, name="parcels.ndjson", age=0):
    """Write area `rid`'s parcel file: [(pid, shapely geom, tags)]. `age`
    seconds back dates it, as an area built earlier would be."""
    import os
    import time

    from shapely.geometry import mapping

    from app.services import landuse_builder
    d = map_store.area_dir(rid)
    d.mkdir(parents=True, exist_ok=True)
    path = d / name
    path.write_text("".join(landuse_builder.parcel_line(pid, mapping(g), t) for pid, g, t in parcels))
    when = time.time() - age
    os.utime(path, (when, when))
    return path


def _master_names():
    """Every name the public-lands master draws, across all its tiles."""
    import gzip

    import mapbox_vector_tile
    from pmtiles.reader import MmapSource, Reader, all_tiles
    names = set()
    with open(map_store.master_path(map_store.MASTER_PUBLICLANDS), "rb") as f:
        for _, data in all_tiles(MmapSource(f)):
            if data[:2] == b"\x1f\x8b":
                data = gzip.decompress(data)
            for layer in mapbox_vector_tile.decode(data).values():
                names |= {feat["properties"]["name"] for feat in layer["features"]
                          if feat["properties"].get("name")}
    return names


def _forest(name):
    return {"boundary": "protected_area", "name": name,
            "operator": "United States Forest Service"}


FOREST_BOX = box(-120.2, 44.2, -119.8, 44.6)   # astride A and B's shared edge
OTHER_BOX = box(-120.9, 44.2, -120.7, 44.4)     # only A reaches it

needs_tippecanoe = pytest.mark.skipif(
    __import__("shutil").which("tippecanoe") is None, reason="tippecanoe not installed")


@needs_tippecanoe
def test_a_parcel_two_areas_share_is_drawn_once(store):
    """Both areas reach the forest on their shared edge, and each keeps a copy.
    The copies are told apart by OSM id, not by shape: built from extracts a
    month apart, the newer one renamed, the map printed both names over the
    same forest. The newer area's copy is the one drawn."""
    _parcels(1, [("r7", FOREST_BOX, _forest("Old Name Forest"))], age=3600)
    _parcels(2, [("r7", FOREST_BOX, _forest("New Name Forest"))])
    map_store.rebuild_publiclands()
    assert _master_names() == {"New Name Forest"}


@needs_tippecanoe
def test_removing_an_area_drops_the_parcels_only_it_held(store):
    """The forest both areas reach stays; the one only A reached goes with A,
    rather than staying on the map over ground no area covers any more."""
    import shutil
    _parcels(1, [("r7", FOREST_BOX, _forest("Shared Forest")), ("w9", OTHER_BOX, _forest("Own Forest"))])
    _parcels(2, [("r7", FOREST_BOX, _forest("Shared Forest"))])
    map_store.rebuild_publiclands()
    assert _master_names() == {"Shared Forest", "Own Forest"}
    shutil.rmtree(map_store.area_dir(1))
    map_store.rebuild_publiclands()
    assert _master_names() == {"Shared Forest"}


def test_with_no_parcels_there_is_no_master(store):
    """Nothing to draw is no archive, not an empty one the map would still
    ask for tiles from."""
    master = map_store.master_path(map_store.MASTER_PUBLICLANDS)
    master.write_bytes(b"stale")
    _parcels(1, [])
    assert map_store.rebuild_publiclands() == 0
    assert not master.exists()


@needs_tippecanoe
def test_a_master_built_by_older_code_is_rebuilt(store, monkeypatch):
    """Parcels keep their raw tags, so a change to how they are classified
    or graded reaches the map only through a rebuild. Keyed on the parcel
    files alone, an install's master kept the old look until an area
    changed."""
    from app.services import tippecanoe_writer
    monkeypatch.setattr(tippecanoe_writer, "merge_overlays", lambda *a, **k: None)
    monkeypatch.setattr(tile_archives, "tile_count", lambda p: 0)
    built = []
    real = map_store.rebuild_publiclands
    monkeypatch.setattr(map_store, "rebuild_publiclands", lambda **k: built.append(1) or real(**k))
    _parcels(1, [("r7", FOREST_BOX, _forest("A Forest"))])
    map_store.ensure_publiclands()
    map_store.ensure_publiclands()
    assert len(built) == 1
    monkeypatch.setattr(map_store, "PUBLICLANDS_BUILD", map_store.PUBLICLANDS_BUILD + 1)
    map_store.ensure_publiclands()
    assert len(built) == 2


def test_the_master_is_rebuilt_when_the_areas_change(store, monkeypatch):
    """Adding or removing an area ends in rebuild_overlay, which brings the
    public lands with it; the build queue's every pass (ensure_publiclands)
    catches what that missed, and does nothing when the parcels have not
    changed — it runs every few seconds."""
    from app.services import tippecanoe_writer
    monkeypatch.setattr(tippecanoe_writer, "merge_overlays", lambda *a, **k: None)
    monkeypatch.setattr(tile_archives, "tile_count", lambda p: 0)
    built = []
    real = map_store.rebuild_publiclands
    monkeypatch.setattr(map_store, "rebuild_publiclands", lambda **k: built.append(1) or real(**k))
    map_store.area_dir(1).mkdir(parents=True)
    (map_store.area_dir(1) / "overlay.pmtiles").write_bytes(b"part")
    _parcels(1, [("r7", FOREST_BOX, _forest("A Forest"))])
    map_store.rebuild_overlay()
    assert len(built) == 1 and _master_names() == {"A Forest"}

    map_store.ensure_publiclands()
    assert len(built) == 1, "the parcels have not changed since"
    _parcels(2, [("r8", OTHER_BOX, _forest("B Forest"))])
    map_store.ensure_publiclands()
    assert len(built) == 2, "an area's parcels arrived without rebuild_overlay"
    assert _master_names() == {"A Forest", "B Forest"}
    map_store.ensure_publiclands()
    assert len(built) == 2

    map_store.master_path(map_store.MASTER_PUBLICLANDS).unlink()
    map_store.ensure_publiclands()
    assert len(built) == 3, "a master removed by hand is built again"


def test_a_failed_build_keeps_the_last_master_and_is_not_retried_every_pass(store, monkeypatch):
    """The old master keeps serving, the area that triggered the rebuild does
    not fail for it, and the queue does not rebuild the same inputs every
    three seconds; new inputs are tried again."""
    from app.services import tippecanoe_writer
    master = map_store.master_path(map_store.MASTER_PUBLICLANDS)
    master.write_bytes(b"previous")
    calls = []

    def broken(*a, **k):
        calls.append(1)
        raise RuntimeError("tippecanoe died")

    monkeypatch.setattr(tippecanoe_writer, "build_overlay", broken)
    monkeypatch.setattr(tippecanoe_writer, "merge_overlays", lambda *a, **k: None)
    monkeypatch.setattr(tile_archives, "tile_count", lambda p: 0)
    map_store.area_dir(1).mkdir(parents=True)
    (map_store.area_dir(1) / "overlay.pmtiles").write_bytes(b"part")
    _parcels(1, [("r7", FOREST_BOX, _forest("A Forest"))])
    map_store.rebuild_overlay()   # does not raise
    assert master.read_bytes() == b"previous"
    map_store.ensure_publiclands()
    map_store.ensure_publiclands()
    assert len(calls) == 1
    _parcels(2, [("r8", OTHER_BOX, _forest("B Forest"))])
    map_store.ensure_publiclands()
    assert len(calls) == 2
