# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Per-cell versions for the web map's merged tiles (map_store.tile_versions,
poi_tiles' per-cell digests, docs/merged-tiles-versions.md).

The point of all of it is what does *not* move: a version that changes when a
cell's tiles could not have sends every browser back for tiles it already
has, which is the whole-world refetch these replace (audit F5). So most of
these tests change something in one place and check that the rest stays put.
"""

import json
import os

import pytest
from pmtiles.tile import Compression, TileType, zxy_to_tileid
from pmtiles.writer import write

from app.config import settings
from app.services import map_packs, map_store, poi_tiles, region_registry


def _archive(path, zxys, payload=lambda z, x, y: f"{z}/{x}/{y}".encode()):
    path.parent.mkdir(parents=True, exist_ok=True)
    with write(str(path)) as w:
        for zxy in sorted(zxys, key=lambda t: zxy_to_tileid(*t)):
            w.write_tile(zxy_to_tileid(*zxy), payload(*zxy))
        w.finalize({"tile_type": TileType.MVT, "tile_compression": Compression.NONE,
                    "min_zoom": 13, "max_zoom": 13, "min_lon_e7": -1800000000,
                    "min_lat_e7": -850000000, "max_lon_e7": 1800000000, "max_lat_e7": 850000000,
                    "center_lon_e7": 0, "center_lat_e7": 0, "center_zoom": 0}, {})
    return path


def _under(x8, y8, z=13):
    k = 2 ** (z - 8)
    return [(z, x8 * k + dx, y8 * k + dy) for dx in range(0, k, 8) for dy in range(0, k, 8)]


def _area(rid, cell, updated_at):
    w, s, e, n = map_packs.cell_bounds(*cell)
    # Well inside the cell, so with _NEAR_DEG around it it is near only this one.
    return {"id": rid, "name": f"area {rid}", "bbox": [w + 0.3, s + 0.3, e - 0.3, n - 0.3],
            "geometry": None, "status": "installed", "updated_at": updated_at,
            "phases_done": [], "owned": None}


A_CELL = (44, 90)
B_CELL = (50, 95)


@pytest.fixture
def server(tmp_path, monkeypatch):
    """Two installed areas, A and B, in cells far apart, and the planet."""
    monkeypatch.setattr(settings, "map_data_dir", str(tmp_path))
    _archive(tmp_path / "planet_basemap.pmtiles", [(0, 0, 0)])
    _archive(map_store.master_path(map_store.MASTER_BASEMAP), _under(*A_CELL) + _under(*B_CELL))
    rows = [_area(1, A_CELL, "t1"), _area(2, B_CELL, "t1")]
    monkeypatch.setattr(region_registry, "list_active", lambda: [dict(r) for r in rows])
    return {"dir": tmp_path, "rows": rows}


def _manifest():
    return json.loads(map_store.tile_versions_path().read_text())


def _key(cell):
    return f"{cell[0]}/{cell[1]}"


def test_merging_area_a_leaves_cell_b_on_its_version(server):
    """An install moves only the cells it touched. If B's cell moved too,
    every browser would refetch B's tiles -- and with them the rest of the
    country -- for a change on the other side of it, which is the bug this
    replaces."""
    map_store.write_tile_versions()
    before = _manifest()
    assert set(before["cells"]) == {_key(A_CELL), _key(B_CELL)}

    # A builds again: its row moves (progress, heartbeat), and its new tiles
    # are published into the basemap master.
    server["rows"][0]["updated_at"] = "t2"
    part = _archive(server["dir"] / "work" / "1" / "source.pmtiles", _under(*A_CELL),
                    payload=lambda z, x, y: b"new")
    map_store.publish(map_store.MASTER_BASEMAP, part)

    after = _manifest()
    assert after["cells"][_key(B_CELL)] == before["cells"][_key(B_CELL)]
    assert after["cells"][_key(A_CELL)] != before["cells"][_key(A_CELL)]
    assert after["default"] == before["default"], "nothing outside the areas changed"
    assert after["low"] != before["low"], "a z<8 tile spans A's cell too"


def test_rewriting_unchanged_masters_moves_no_version(server):
    """Versions are hashes of what a cell is made from, not file times: a
    master rewritten with the same inputs (a drop that took nothing, a
    re-merge) must leave every cached tile valid."""
    map_store.write_tile_versions()
    before = _manifest()
    part = _archive(server["dir"] / "part.pmtiles", _under(*A_CELL))
    map_store.publish(map_store.MASTER_BASEMAP, part)
    after = _manifest()
    for field in ("low", "default", "cells"):
        assert after[field] == before[field]
    # The record of which files they describe does move: the master is a new file.
    assert after["archives"] != before["archives"]


def test_a_removed_areas_cells_fall_back_to_the_default(server):
    """Once an area is gone its cells hold only the planet, routes and places,
    which is what `default` versions; leaving them listed would be harmless,
    but listing every cell an area ever touched would grow the file forever."""
    map_store.write_tile_versions()
    del server["rows"][0]
    map_store.write_tile_versions()
    assert set(_manifest()["cells"]) == {_key(B_CELL)}


def _places(*specs):
    out = [{"lng": lng, "lat": lat, "rank_ele": None,
            "properties": {"kind": "peak", "min_zoom": 10, "name": name}}
           for lng, lat, name in specs]
    poi_tiles.rank(out)
    return out


def _centre(cell):
    w, s, e, n = map_packs.cell_bounds(*cell)
    return (w + e) / 2, (s + n) / 2


def test_a_poi_change_in_one_cell_changes_only_that_cells_digest():
    """The places archive is rebuilt whole on every install; the digest is
    what lets a rebuild move only the cells whose places changed."""
    (ax, ay), (bx, by) = _centre(A_CELL), _centre(B_CELL)
    before = poi_tiles.digest_cells(_places((ax, ay, "Peak A"), (bx, by, "Peak B")))
    after = poi_tiles.digest_cells(_places((ax, ay, "Renamed"), (bx, by, "Peak B")))
    assert after[_key(B_CELL)] == before[_key(B_CELL)]
    assert after[_key(A_CELL)] != before[_key(A_CELL)]


def test_a_place_on_a_cells_edge_counts_toward_its_neighbour_too():
    """tippecanoe puts a point within its buffer of a tile edge into the
    neighbouring tile as well, so that tile changes with it. A digest that
    only counted the point's own cell would leave the neighbour's version
    unchanged while its tiles changed."""
    w, s, e, n = map_packs.cell_bounds(*A_CELL)
    edge = _places((e - 1e-4, (s + n) / 2, "Edge"))
    assert set(poi_tiles.digest_cells(edge)) == {_key(A_CELL), f"{A_CELL[0] + 1}/{A_CELL[1]}"}


def test_the_same_places_in_another_order_make_the_same_digests():
    """The index returns rows in no fixed order. Rebuilding the same places
    must not move a version just because the query came back shuffled."""
    (ax, ay) = _centre(A_CELL)
    specs = [(ax, ay, "One"), (ax + 0.01, ay, "Two"), (ax, ay + 0.01, "Three")]
    assert poi_tiles.digest_cells(_places(*specs)) == poi_tiles.digest_cells(_places(*reversed(specs)))


def _build_pois(server, places):
    """What poi_tiles.build leaves on disk, without tippecanoe: a fresh
    archive and the sidecar naming it."""
    archive = poi_tiles.path()
    archive.write_bytes(b"pois")
    st = archive.stat()
    os.utime(archive, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    poi_tiles.write_digests(archive, poi_tiles.digest_cells(places))


def test_a_poi_change_in_one_cell_moves_only_that_cells_tile_version(server):
    """End to end: a rebuild of the places archive (every install does one)
    changes the archive file, but only the cell whose places changed gets a
    new version."""
    (ax, ay), (bx, by) = _centre(A_CELL), _centre(B_CELL)
    _build_pois(server, _places((ax, ay, "Peak A"), (bx, by, "Peak B")))
    map_store.write_tile_versions()
    before = _manifest()
    _build_pois(server, _places((ax, ay, "Renamed"), (bx, by, "Peak B")))
    map_store.write_tile_versions()
    after = _manifest()
    assert after["cells"][_key(B_CELL)] == before["cells"][_key(B_CELL)]
    assert after["cells"][_key(A_CELL)] != before["cells"][_key(A_CELL)]
    assert after["default"] == before["default"]


def test_a_digest_sidecar_for_another_archive_is_not_believed(server):
    """A build that died between renaming the archive and writing its
    sidecar leaves the old digests beside a new archive. Believing them
    would keep versions that no longer describe the tiles; the archive's
    identity, which always moves, is used instead."""
    (ax, ay) = _centre(A_CELL)
    _build_pois(server, _places((ax, ay, "Peak A")))
    assert poi_tiles.cell_digests() is not None
    archive = poi_tiles.path()
    archive.write_bytes(b"a different archive")
    assert poi_tiles.cell_digests() is None


def test_an_unchanged_manifest_is_still_touched_after_a_rewrite(server):
    """A tile server from before the archive record serves any archive newer
    than the manifest as no-cache. A rewrite that changes nothing must still
    bring the manifest's time past the archives, or after the entrypoint's
    chown at every start such a server would leave every tile uncached until
    an unrelated change rewrote the file."""
    map_store.write_tile_versions()
    path = map_store.tile_versions_path()
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns - 60_000_000_000))
    stale = path.stat().st_mtime_ns
    body = path.read_text()
    map_store.write_tile_versions()
    assert path.read_text() == body
    assert path.stat().st_mtime_ns > stale


def test_the_manifest_is_readable_by_a_tile_server_running_as_another_user(server):
    """A temp file is created 0600. A tile server that cannot read the manifest
    falls back to the global version and answers every per-cell URL the
    browser sends with a 409, so the whole web map goes blank."""
    map_store.write_tile_versions()
    assert map_store.tile_versions_path().stat().st_mode & 0o777 == 0o644


def test_the_manifest_is_renamed_into_place_never_written_over(server, monkeypatch):
    """The tile server and the API read this file while it is replaced. Writing
    it in place would let one read half a file -- and a reader that cannot
    parse it falls back to the global version, or worse, misreads a cell."""
    map_store.write_tile_versions()
    old = map_store.tile_versions_path().read_text()
    server["rows"][0]["updated_at"] = "t2"
    seen = []
    real = os.replace

    def watching(src, dst):
        # At the moment of the swap the served file is still the whole old one.
        seen.append((src, dst, map_store.tile_versions_path().read_text()))
        real(src, dst)

    monkeypatch.setattr(map_store.os, "replace", watching)
    map_store.write_tile_versions()
    assert len(seen) == 1
    src, dst, during = seen[0]
    assert str(dst) == str(map_store.tile_versions_path())
    assert os.path.dirname(src) == os.path.dirname(str(dst)), "same filesystem, so the rename is atomic"
    assert during == old
    assert not list(server["dir"].glob(".tile-versions-*.json")), "no temp file left behind"


def test_a_manifest_that_cannot_be_computed_is_removed_not_left_stale(server, monkeypatch):
    """A stale manifest would serve changed tiles under versions browsers have
    cached for good. Without one, readers use the single global version, which
    is coarse but always moves."""
    map_store.write_tile_versions()
    assert map_store.tile_versions_path().exists()

    def broken():
        raise RuntimeError("database away")

    monkeypatch.setattr(map_store, "tile_versions", broken)
    map_store.write_tile_versions()
    assert not map_store.tile_versions_path().exists()


@pytest.mark.parametrize("zxy, key", [
    ((7, 22, 45), "low"),
    ((8, 44, 90), "44/90"),
    ((15, 44 * 128 + 5, 90 * 128 + 127), "44/90"),
    ((15, 45 * 128, 90 * 128), "45/90"),
])
def test_a_tile_is_versioned_by_its_z8_ancestor_or_low_below_z8(zxy, key):
    """The rule the Go server and the browser implement too
    (docs/merged-tiles-versions.md): one disagreement and a tile is asked for
    under a version the server refuses, or cached under the wrong one."""
    assert map_store.tile_version_key(*zxy) == key


def test_a_tile_in_a_cell_with_no_areas_takes_the_default():
    manifest = {"low": "L", "default": "D", "cells": {"44/90": "C"}}
    assert map_store.tile_version(manifest, 12, 44 * 16, 90 * 16) == "C"
    assert map_store.tile_version(manifest, 12, 0, 0) == "D"
    assert map_store.tile_version(manifest, 5, 0, 0) == "L"


def test_the_version_endpoint_keeps_its_old_fields_and_adds_the_cells(client, user, server):
    """Web clients from before the manifest read the per-archive mtimes and
    `merged`; dropping any of them breaks their cache busting. The manifest is added beside them, written on first ask when an
    install from before it has none yet."""
    from app.routes import tiles
    _archive(map_store.master_path(map_store.MASTER_DEM), [(13, 0, 0)])
    body = client.get("/tiles/version").json()
    for name in tiles.TILESETS:
        assert isinstance(body[name], int)
    assert body["master_dem"] > 0
    assert isinstance(body["merged"], str)
    assert body["cells"]["schema"] == map_store.TILE_VERSIONS_SCHEMA
    assert set(body["cells"]["cells"]) == {_key(A_CELL), _key(B_CELL)}
    assert body["cells"] == _manifest(), "the endpoint serves the file, not its own computation"


def test_the_merged_version_is_the_archives_mtimes_in_join_order(client, user, tmp_path, monkeypatch):
    """`merged` is what every merged tile is versioned under when there is no
    manifest, and the Go tile server rebuilds the same string from the same
    files (server/versions.go, ArchiveMtimes) and refuses a `v` that differs.
    So the format is a contract between two languages: whole seconds, the
    archives in join order (the public-lands master, added later, last), 0
    for a missing one, "-"-joined. Reordering the
    list or rounding an mtime differently would have every browser's tiles
    refused as stale."""
    monkeypatch.setattr(settings, "map_data_dir", str(tmp_path))
    assert map_store.MERGED_ARCHIVES == (
        "planet_basemap", "master_basemap_detail", "master_overlay",
        "master_routes", "master_contours", "master_pois", "master_publiclands")
    for name, mtime in [("planet_basemap", 1732752000.9), ("master_overlay", 1732752100),
                        ("master_pois", 1732752300), ("master_publiclands", 1732752400)]:
        p = _archive(tmp_path / f"{name}.pmtiles", [(13, 0, 0)])
        os.utime(p, (mtime, mtime))
    want = "1732752000-0-1732752100-0-0-1732752300-1732752400"
    assert map_store.merged_version() == want
    assert client.get("/tiles/version").json()["merged"] == want


def _identity(path):
    st = path.stat()
    return {"ino": st.st_ino, "size": st.st_size, "mtime_ns": st.st_mtime_ns}


def test_the_manifest_records_which_archive_files_its_versions_describe(server):
    """The tile server caches a tile for good only when every archive it reads
    is the file recorded here (server/versions.go, settledUnder). Without the
    record it falls back to comparing times, and every chown of /map-data
    sends the whole map back to no-cache. Missing archives are left out,
    which the tile server reads as "missing on both sides"."""
    map_store.write_tile_versions()
    archives = _manifest()["archives"]
    present = [n for n in map_store.MERGED_ARCHIVES if map_store.master_path(n).is_file()]
    assert set(archives) == {f"{n}.pmtiles" for n in present}
    for name in present:
        path = map_store.master_path(name)
        assert archives[path.name] == _identity(path)


def test_a_chmod_or_chown_of_an_archive_leaves_the_manifest_as_it_was(server):
    """chown and chmod move an archive's ctime and nothing else. The entrypoint
    chowns /map-data on every start; if that changed the record, every start
    would look like a new map."""
    map_store.write_tile_versions()
    body = map_store.tile_versions_path().read_text()
    for name in map_store.MERGED_ARCHIVES:
        path = map_store.master_path(name)
        if path.is_file():
            os.chmod(path, path.stat().st_mode & 0o777)
            os.chown(path, path.stat().st_uid, path.stat().st_gid)
    map_store.write_tile_versions()
    assert map_store.tile_versions_path().read_text() == body


def test_an_archive_renamed_in_while_the_versions_are_computed_does_not_match(server, monkeypatch):
    """The record must describe files no newer than the versions do. An archive
    renamed into place after the stat but before the hashing is new bytes the
    versions may not cover: recording it would have the tile server cache
    those bytes for good under a version that never named them. Recorded as
    the file that was there before, it mismatches, and its tiles stay
    no-cache until the renamer's own write."""
    master = map_store.master_path(map_store.MASTER_BASEMAP)
    old = _identity(master)
    real = region_registry.list_active

    def renaming_meanwhile():
        part = _archive(server["dir"] / "renamed.pmtiles", _under(*A_CELL), payload=lambda z, x, y: b"new")
        os.replace(part, master)
        return real()

    monkeypatch.setattr(region_registry, "list_active", renaming_meanwhile)
    map_store.write_tile_versions()
    recorded = _manifest()["archives"][master.name]
    assert recorded == old
    assert recorded != _identity(master), "a rename is a new inode"


def test_the_backend_rewrites_the_manifest_when_it_starts(monkeypatch):
    """A manifest from an older backend has no archive record, and one restored
    with /map-data records files that are gone; either leaves every tile
    no-cache until some map change rewrites it. The start rewrites it.

    The lifespan is run as the primary worker with the work before the write
    stubbed, and stopped by the step after it, so nothing later runs here. The
    write raising shows a failure in it does not stop the start."""
    import asyncio
    from app import main
    from app.services import map_builds

    class Conn:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    class Engine:
        def connect(self):
            return Conn()

    class Barrier:
        def close(self):
            pass

    monkeypatch.delenv("TRACKS_SKIP_SEED", raising=False)
    monkeypatch.setattr(main, "_startup_barrier", Barrier)
    monkeypatch.setattr(main, "_is_primary_worker", lambda: True)
    for name in ("_run_migrations", "_create_postgres_indexes", "_ensure_user_settings",
                 "_ensure_map_dirs"):
        monkeypatch.setattr(main, name, lambda: None)
    monkeypatch.setattr(main, "seed_all", lambda conn: None)
    monkeypatch.setattr(main, "engine", Engine())
    monkeypatch.setattr(map_builds, "start", lambda: None)
    writes = []

    def write():
        writes.append(1)
        raise RuntimeError("database away")

    def too_far():
        raise AssertionError("the startup work went past the manifest write")

    monkeypatch.setattr(map_store, "write_tile_versions", write)
    monkeypatch.setattr(main, "get_exercise_library_cache", too_far)

    async def start():
        async with main.lifespan(main.app):
            pass

    with pytest.raises(AssertionError, match="went past"):
        asyncio.run(start())
    assert writes == [1]


def test_a_manifest_from_an_older_backend_is_replaced_at_start(server):
    """Without an archive record the tile server falls back to comparing
    times, which every chown defeats. The startup write must replace such a
    file even though none of its versions moved."""
    from app import main
    map_store.write_tile_versions()
    doc = _manifest()
    del doc["archives"]
    map_store.tile_versions_path().write_text(json.dumps(doc, sort_keys=True, separators=(",", ":")))
    main._write_tile_versions_at_start()
    assert set(_manifest()["archives"]) == {"planet_basemap.pmtiles", "master_basemap_detail.pmtiles"}


# ── Public lands ─────────────────────────────────────────────────────────────

def _public_lands_master(bounds):
    """A public-lands master whose header says it covers `bounds` (w, s, e, n):
    the box its parcels reach, which may run past every area."""
    w, s, e, n = (round(v * 1e7) for v in bounds)
    path = map_store.master_path(map_store.MASTER_PUBLICLANDS)
    with write(str(path)) as wr:
        wr.write_tile(zxy_to_tileid(4, 2, 5), b"pl")
        wr.finalize({"tile_type": TileType.MVT, "tile_compression": Compression.NONE,
                     "min_zoom": 4, "max_zoom": 12, "min_lon_e7": w, "min_lat_e7": s,
                     "max_lon_e7": e, "max_lat_e7": n, "center_lon_e7": w, "center_lat_e7": s,
                     "center_zoom": 4}, {})
    return path


def test_the_public_lands_move_only_the_cells_they_reach(server):
    """The master is rebuilt on every area change, and its parcels reach past
    the areas. In `default` it would send every browser back for the whole
    planet each time (audit F5); so it is in the cells its bounds cover,
    those without an area included, and nowhere else."""
    map_store.write_tile_versions()
    before = _manifest()

    # A's cell and the one east of it, which has no area.
    w, s, _, _ = map_packs.cell_bounds(*A_CELL)
    _, _, e, n = map_packs.cell_bounds(A_CELL[0] + 1, A_CELL[1])
    _public_lands_master((w + 0.1, s + 0.1, e - 0.1, n - 0.1))
    map_store.write_tile_versions()
    after = _manifest()

    east = _key((A_CELL[0] + 1, A_CELL[1]))
    assert set(after["cells"]) == {_key(A_CELL), _key(B_CELL), east}
    assert after["cells"][_key(A_CELL)] != before["cells"][_key(A_CELL)]
    assert after["cells"][_key(B_CELL)] == before["cells"][_key(B_CELL)]
    assert after["default"] == before["default"]
    assert after["low"] != before["low"], "a z<8 tile spans the public lands too"
    assert "master_publiclands.pmtiles" in after["archives"]

    master = map_store.master_path(map_store.MASTER_PUBLICLANDS)
    st = master.stat()
    os.utime(master, (st.st_atime, st.st_mtime + 60))
    map_store.write_tile_versions()
    moved = _manifest()
    assert moved["cells"][east] != after["cells"][east]
    assert moved["cells"][_key(B_CELL)] == after["cells"][_key(B_CELL)]

    master.unlink()
    map_store.write_tile_versions()
    assert {k: v for k, v in _manifest().items() if k != "archives"} == \
        {k: v for k, v in before.items() if k != "archives"}, "no master, no trace of one"


def test_public_lands_spanning_the_world_fall_back_to_the_default(server):
    """Bounds that cover too many cells (a parcel across the antimeridian
    spans the world) would list the planet cell by cell; the master's
    identity goes into `default` instead, coarse but never stale."""
    map_store.write_tile_versions()
    before = _manifest()
    _public_lands_master((-180.0, -60.0, 180.0, 80.0))
    map_store.write_tile_versions()
    after = _manifest()
    assert set(after["cells"]) == set(before["cells"])
    assert after["default"] != before["default"]


def test_the_version_endpoint_lists_no_public_land_regions(client, user, server):
    """Regions went with the packs: the map draws public land from one
    archive, so there is nothing to leave out of another."""
    _public_lands_master(map_packs.cell_bounds(*A_CELL))
    map_store.write_tile_versions()
    body = client.get("/tiles/version").json()
    assert "publiclands" not in body and "publiclands" not in body["cells"]
    assert body["master_publiclands"] > 0
