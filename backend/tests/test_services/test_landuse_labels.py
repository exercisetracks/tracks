# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Build-time public-land label ranking, and the basemap towns it ranks
against, on synthetic points and a synthetic planet only."""

import gzip
import math
import random
import time

import mapbox_vector_tile
import pytest
from pmtiles.tile import Compression, TileType, zxy_to_tileid
from pmtiles.writer import write

from app.services import landuse_labels
from app.services.landuse_labels import (
    TOWN_ZOOM,
    LabelCandidate,
    Town,
    basemap_towns,
    rank_label_zooms,
)


def _label(lon, lat, area=1.0, cat="a", mz=4):
    return LabelCandidate(lon, lat, area, cat, mz)


def test_a_big_area_beats_a_small_neighbour_in_the_same_cell():
    """Without area as the tie-break, the small area could take the slot and
    the forest's own name would be the one that disappears."""
    z = rank_label_zooms([_label(10.0, 10.0, 1), _label(10.0001, 10.0, 1e9)], [])
    assert z[1] == 4 and z[0] > 4


def test_two_far_apart_labels_both_show_at_the_lowest_zoom():
    """A grid that blocked too widely would hide names that never touch."""
    assert rank_label_zooms([_label(-120.0, 40.0), _label(20.0, -30.0)], []) == [4, 4]


def test_a_town_blocker_delays_a_label_until_the_town_name_shows():
    """A name printed on a city label is what the town blockers exist to stop."""
    labels = [_label(10.0, 10.0)]
    assert rank_label_zooms(labels, [Town(10.0, 10.0, 8)]) == [4]
    # Blocked from the town's zoom on, so the label already won before it.
    assert rank_label_zooms(labels, [Town(10.0, 10.0, 4)])[0] > 4


def test_a_town_held_by_one_zoom_alone_blocks_at_that_zoom_alone():
    """The basemap's tiles below z10 each hold their own towns; a town read
    from the z8 tiles that went on blocking at z9 would block where the runtime
    found nothing."""
    labels = [_label(10.0, 10.0, mz=8)]
    assert rank_label_zooms(labels, [Town(10.0, 10.0, 8, 8)]) == [9]
    assert rank_label_zooms(labels, [Town(10.0, 10.0, 8, 8), Town(10.0, 10.0, 9, 9)]) == [10]


def test_a_label_never_shows_before_its_own_min_zoom():
    """Own grade is the floor: a small scrap must not show at a continent view."""
    assert rank_label_zooms([_label(0.0, 0.0, mz=9)], []) == [9]


def test_a_label_that_never_finds_room_gets_the_last_zoom():
    """The layer has no 'never'; the smaller twin lands on max_zoom."""
    z = rank_label_zooms([_label(1.0, 1.0, 5), _label(1.0, 1.0, 1)], [], max_zoom=8)
    assert z == [4, 8]


def test_a_label_wins_at_every_zoom_above_its_label_z():
    """label_z is a threshold only if a winner keeps its cells at deeper zooms."""
    rng = random.Random(3)
    labels = [_label(rng.uniform(-1, 1), rng.uniform(-1, 1), rng.random(), mz=rng.randint(4, 8))
              for _ in range(300)]
    towns = [Town(rng.uniform(-1, 1), rng.uniform(-1, 1), rng.randint(5, 11)) for _ in range(20)]
    zs = rank_label_zooms(labels, towns)
    for zmax in (8, 11):
        capped = rank_label_zooms(labels, towns, max_zoom=zmax)
        # A label placed by zmax is placed at the same zoom with a deeper cap.
        for a, b in zip(capped, zs):
            if a < zmax:
                assert a == b
    assert all(4 <= z <= 14 for z in zs)


def test_output_does_not_depend_on_input_order():
    """Builds must be reproducible, or every rebuild reshuffles which names show."""
    rng = random.Random(5)
    labels = [_label(rng.uniform(-1, 1), rng.uniform(-1, 1), float(rng.randint(1, 5)),
                     rng.choice("abc"), rng.randint(4, 7)) for _ in range(400)]
    towns = [Town(rng.uniform(-1, 1), rng.uniform(-1, 1), 8) for _ in range(30)]
    base = dict(zip(labels, rank_label_zooms(labels, towns)))
    shuffled = labels[:]
    rng.shuffle(shuffled)
    # Exact twins are interchangeable, so compare as multisets per candidate.
    got = rank_label_zooms(shuffled, towns)
    assert sorted(got) == sorted(base.values())
    assert {c: z for c, z in zip(shuffled, got)} == base


def test_a_large_build_ranks_in_seconds():
    """The ranker runs once per build over every name in the country."""
    rng = random.Random(1)
    labels = [_label(rng.uniform(-125, -66), rng.uniform(25, 49), rng.random() * 1e9, "a",
                     rng.randint(4, 12)) for _ in range(300_000)]
    towns = [Town(rng.uniform(-125, -66), rng.uniform(25, 49), rng.randint(5, 11))
             for _ in range(30_000)]
    start = time.perf_counter()
    rank_label_zooms(labels, towns)
    assert time.perf_counter() - start < 30


# ── Towns from the planet basemap ────────────────────────────────────────────

EXTENT = 4096
CITY = {"kind": "locality", "kind_detail": "city", "min_zoom": 5.0, "name": "Example City"}
VILLAGE = {"kind": "locality", "kind_detail": "village", "min_zoom": 10.5,
           "name": "Example Village"}
SUBURB = {"kind": "neighbourhood", "kind_detail": "suburb", "min_zoom": 11.0,
          "name": "Example Suburb"}


def _pixel(lon, lat, z):
    """The tile at zoom z that holds (lon, lat), and the point's pixel in it."""
    k = 1 << z
    fx = (lon + 180.0) / 360.0 * k
    fy = (1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * k
    x, y = int(fx), int(fy)
    return (x, y), (int((fx - x) * EXTENT), int((fy - y) * EXTENT))


def _tile(places):
    """One gzipped basemap tile: a water layer ahead of the places layer, as a
    real tile is mostly other layers. `places` are (px, py, properties)."""
    layers = [{"name": "water", "features": [{
        "geometry": f"POLYGON ((0 0, {EXTENT} 0, {EXTENT} {EXTENT}, 0 {EXTENT}, 0 0))",
        "properties": {"kind": "ocean"}}]}]
    if places:
        layers.append({"name": "places", "features": [
            {"geometry": f"POINT ({px} {py})", "properties": props} for px, py, props in places]})
    return gzip.compress(mapbox_vector_tile.encode(layers, default_options={"y_coord_down": True}),
                         mtime=0)


def write_planet(path, places, *, zoom=TOWN_ZOOM, zooms=None, filler=0):
    """A small, real planet basemap: gzipped vector tiles at each of `zooms`
    (default: `zoom` alone). `places` are (lon, lat, properties) points, or
    (lon, lat, properties, zooms) for one the basemap holds at those zooms
    only; each is written into its own tile and, as the basemap repeats a place
    near a tile's edge, into the buffer of the tile east of it too. `filler`
    adds that many placeless tiles at `zoom`, enough of them to push the
    archive's directory out into leaves."""
    zooms = tuple(zooms or (zoom,))
    tiles: dict = {}
    for lon, lat, props, *only in places:
        for z in (only[0] if only else zooms):
            (x, y), (px, py) = _pixel(lon, lat, z)
            tiles.setdefault(zxy_to_tileid(z, x, y), []).append((px, py, props))
            tiles.setdefault(zxy_to_tileid(z, x + 1, y), []).append((px - EXTENT, py, props))
    data = {tid: _tile(p) for tid, p in tiles.items()}
    if filler:
        # Scattered over the level, two placeless tiles taking turns: entries
        # that neither merge into runs nor compress small enough for the root.
        empty = [_tile([]), _tile([(EXTENT // 2, EXTENT // 2, {"kind": "region"})])]
        first = zxy_to_tileid(zoom, 0, 0)
        spots = random.Random(7).sample(range(first, first + (1 << 2 * zoom)), filler)
        for i, tid in enumerate(spots):
            data.setdefault(tid, empty[i % 2])
    path.parent.mkdir(parents=True, exist_ok=True)
    with write(str(path)) as w:
        for tid in sorted(data):
            w.write_tile(tid, data[tid])
        w.finalize({"tile_type": TileType.MVT, "tile_compression": Compression.GZIP,
                    "min_lon_e7": -1800000000, "min_lat_e7": -850000000,
                    "max_lon_e7": 1800000000, "max_lat_e7": 850000000,
                    "center_lon_e7": 0, "center_lat_e7": 0, "center_zoom": 0},
                   {"name": "planet", "format": "pbf"})
    return path


def _near(town, lon, lat):
    # A z4 tile pixel is about five thousandths of a degree.
    return abs(town.lon - lon) < 1e-2 and abs(town.lat - lat) < 1e-2


def _spans(towns, lon, lat):
    """The (from, to) zooms of each entry for the town at (lon, lat)."""
    return sorted((t.min_zoom, t.max_zoom or 99) for t in towns if _near(t, lon, lat))


def test_the_basemaps_localities_are_the_towns_each_from_its_own_zoom(tmp_path):
    """The towns are the names the basemap draws, from the zoom it draws them:
    the runtime hid a place while its min_zoom was above the zoom, so a
    fractional grade blocks from the next whole zoom. A neighbourhood name is
    not one the runtime kept names off."""
    planet = write_planet(tmp_path / "planet.pmtiles", [
        (10.0, 45.0, CITY), (10.2, 45.1, VILLAGE), (10.1, 45.05, SUBURB)])
    towns = basemap_towns([(9.9, 44.9, 10.3, 45.2)], path=planet)
    assert len(towns) == 2
    assert _spans(towns, 10.0, 45.0) == [(10, 99)]  # a z10 read, so from z10
    assert _spans(towns, 10.2, 45.1) == [(11, 99)]


def test_below_z10_a_town_blocks_only_at_the_zooms_whose_tiles_hold_it(tmp_path):
    """The basemap thins its places below z10, and a town missing from a zoom's
    tiles is not drawn at it: blocking with it there would cost a public-land
    name at the overview zooms. A town present in a tile still waits for its
    own grade (a village held at z8 is not drawn before z11)."""
    planet = write_planet(tmp_path / "planet.pmtiles", [
        (10.0, 45.0, CITY, (5, 6, 7, 9, 10)), (10.2, 45.1, VILLAGE)],
        zooms=range(4, 11))
    towns = basemap_towns([(9.9, 44.9, 10.3, 45.2)], path=planet)
    assert _spans(towns, 10.0, 45.0) == [(5, 5), (6, 6), (7, 7), (9, 9), (10, 99)]
    assert _spans(towns, 10.2, 45.1) == [(11, 99)]


@pytest.mark.parametrize("in_z8", [False, True])
def test_a_town_absent_from_the_z8_tile_does_not_block_at_z8_but_does_at_z10(
        tmp_path, in_z8):
    """The rule end to end: a name graded z8 beside a town the z8 tile leaves
    out shows at z8, as it did at runtime; the same town still keeps a name
    graded z10 off its cells from z10 on. With the town in the z8 tile, it
    blocks there too."""
    present = (8, 9, 10) if in_z8 else (9, 10)
    planet = write_planet(tmp_path / "planet.pmtiles", [(10.0, 45.0, CITY, present)],
                          zooms=(8, 9, 10))
    towns = basemap_towns([(9.9, 44.9, 10.1, 45.1)], path=planet)
    assert rank_label_zooms([_label(10.0, 45.0, mz=8)], towns) == [14 if in_z8 else 8]
    assert rank_label_zooms([_label(10.0, 45.0, mz=10)], towns) == [14]


def test_a_town_in_a_neighbours_buffer_is_read_once(tmp_path):
    """The basemap repeats a place near a tile's edge in the tiles around it;
    read from each, a country's towns would be counted several times over."""
    planet = write_planet(tmp_path / "planet.pmtiles", [(10.0, 45.0, CITY)])
    (x, y), _ = _pixel(10.0, 45.0, TOWN_ZOOM)
    # The copy is really there, east of the town's own tile, and both are read.
    from pmtiles.reader import MmapSource, Reader
    with open(planet, "rb") as f:
        copy = Reader(MmapSource(f)).get(TOWN_ZOOM, x + 1, y)
    assert mapbox_vector_tile.decode(gzip.decompress(copy))["places"]["features"]
    [town] = basemap_towns([(9.9, 44.9, 10.1, 45.1)], path=planet)
    assert _near(town, 10.0, 45.0)


def test_only_the_places_layer_is_decoded(tmp_path, monkeypatch):
    """Decoding whole basemap tiles (buildings, roads, every name in every
    language) turns a country's towns from seconds into many minutes."""
    planet = write_planet(tmp_path / "planet.pmtiles", [(10.0, 45.0, CITY)])
    real = mapbox_vector_tile.decode
    seen = []

    def spy(tile, *a, **k):
        out = real(tile, *a, **k)
        seen.extend(out)
        return out

    monkeypatch.setattr(mapbox_vector_tile, "decode", spy)
    assert len(basemap_towns([(9.9, 44.9, 10.1, 45.1)], path=planet)) == 1
    assert seen and set(seen) == {"places"}


def test_towns_are_read_only_around_the_boxes(tmp_path):
    """Reading the planet beyond the build's reach costs time for towns no
    label can meet; reading short of it loses towns that crowd a name."""
    planet = write_planet(tmp_path / "planet.pmtiles", [
        (10.0, 45.0, CITY), (10.2, 45.0, CITY), (10.5, 45.0, CITY), (13.0, 45.0, CITY)],
        zooms=(8, 10))
    towns = basemap_towns([(10.0, 45.0, 10.1, 45.1)], path=planet)
    # Two cells out: 0.66 degrees at z8, 0.16 at z10.
    assert sorted((round(t.lon, 1), t.min_zoom) for t in towns) == [
        (10.0, 8), (10.0, 10), (10.2, 8), (10.2, 10), (10.5, 8)]


def test_a_planet_with_leaf_directories_is_read_through_them(tmp_path):
    """The planet's directory is mostly leaves; a lookup that only knew the
    root would find no towns on a real install while every small test passed."""
    planet = write_planet(tmp_path / "planet.pmtiles", [(10.0, 45.0, CITY)], filler=40_000)
    from app.services.tile_archives import header
    assert header(planet)["leaf_directory_length"] > 0
    [town] = basemap_towns([(9.9, 44.9, 10.1, 45.1)], path=planet)
    assert _near(town, 10.0, 45.0) and town.min_zoom == 10


@pytest.mark.parametrize("state", ["missing", "unfinished", "legacy only"])
def test_no_planet_basemap_means_no_towns(tmp_path, monkeypatch, state):
    """An install without the planet (maps never on, the legacy z0-7 overview,
    or the download still running) still builds its overlay; it just ranks the
    names against each other only."""
    from app.config import settings
    monkeypatch.setattr(settings, "map_data_dir", str(tmp_path))
    if state == "unfinished":
        # An interrupted extract: full size, header not yet written.
        (tmp_path / landuse_labels.PLANET_BASEMAP).write_bytes(bytes(4096))
    elif state == "legacy only":
        write_planet(tmp_path / "planet_z7.pmtiles", [(10.0, 45.0, CITY)], zoom=7)
    assert basemap_towns([(9.9, 44.9, 10.1, 45.1)]) == []


def test_the_installed_planet_is_read_by_default(tmp_path, monkeypatch):
    """The builders pass no path: the planet is found where it is downloaded."""
    from app.config import settings
    monkeypatch.setattr(settings, "map_data_dir", str(tmp_path))
    write_planet(tmp_path / landuse_labels.PLANET_BASEMAP, [(10.0, 45.0, CITY)])
    assert len(basemap_towns([(9.9, 44.9, 10.1, 45.1)])) == 1
