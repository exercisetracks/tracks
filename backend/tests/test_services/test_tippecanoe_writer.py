# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the tippecanoe overlay writer (replaces the old pure-Python tiler).

The NDJSON contract is checked unconditionally; the build_overlay / tile-join
paths are skipped when the binaries aren't installed (host dev box) — they run in
the backend container, which ships tippecanoe + tile-join.
"""

import json
import shutil

import pytest

from shapely.geometry import LineString, Polygon

from app.services import tippecanoe_writer as tw

HAS_TIPPECANOE = shutil.which("tippecanoe") is not None
HAS_TILEJOIN = shutil.which("tile-join") is not None


def _header_max_zoom(path):
    from pmtiles.reader import MmapSource, Reader
    with open(path, "rb") as f:
        return Reader(MmapSource(f)).header()["max_zoom"]


def _assert_is_pmtiles(path):
    # Guards the tmp-extension bug: tippecanoe/tile-join pick output format from
    # the file extension, so a wrong temp suffix silently emits MBTiles (SQLite).
    with open(path, "rb") as f:
        assert f.read(7) == b"PMTiles", f"{path} is not a PMTiles archive"


def test_features_to_ndjson_writes_minzoom_and_props(tmp_path):
    feats = [
        (LineString([(0, 0), (1, 1)]), {"kind": "path", "min_zoom": 9}, 9),
        (Polygon([(0, 0), (0, 1), (1, 1), (1, 0), (0, 0)]), {"kind": "wood"}, 11),
    ]
    out = tmp_path / "trails.ndjson"
    n = tw.features_to_ndjson(feats, out, max_zoom=15)
    assert n == 2

    lines = out.read_text().splitlines()
    assert len(lines) == 2
    line, poly = (json.loads(s) for s in lines)

    # tippecanoe per-feature minzoom carries the LOD; properties are preserved.
    assert line["type"] == "Feature"
    assert line["tippecanoe"] == {"minzoom": 9}
    assert line["properties"]["kind"] == "path"
    assert line["geometry"]["type"] == "LineString"
    assert poly["tippecanoe"] == {"minzoom": 11}
    assert poly["geometry"]["type"] == "Polygon"


def test_features_to_ndjson_clamps_minzoom_to_max(tmp_path):
    out = tmp_path / "x.ndjson"
    tw.features_to_ndjson([(LineString([(0, 0), (1, 0)]), {}, 30)], out, max_zoom=12)
    assert json.loads(out.read_text())["tippecanoe"]["minzoom"] == 12


def test_features_to_ndjson_appends(tmp_path):
    """Chunked builds append each cell's features to the same per-layer file."""
    out = tmp_path / "a.ndjson"
    tw.features_to_ndjson([(LineString([(0, 0), (1, 0)]), {}, 9)], out)
    tw.features_to_ndjson([(LineString([(2, 2), (3, 3)]), {}, 9)], out)
    assert len(out.read_text().splitlines()) == 2


def test_features_to_ndjson_skips_empty_geometry(tmp_path):
    out = tmp_path / "e.ndjson"
    n = tw.features_to_ndjson(
        [(None, {}, 9), (LineString(), {}, 9), (LineString([(0, 0), (1, 0)]), {}, 9)],
        out,
    )
    assert n == 1


def test_build_overlay_no_layers_is_noop(tmp_path):
    out = tmp_path / "overlay.pmtiles"
    assert tw.build_overlay({}, out) == 0
    assert not out.exists()

    empty = tmp_path / "empty.ndjson"
    empty.write_text("")
    assert tw.build_overlay({"trails": empty}, out) == 0


@pytest.mark.skipif(not HAS_TIPPECANOE, reason="tippecanoe not installed")
def test_build_overlay_builds_multilayer_pmtiles(tmp_path):
    trails = tmp_path / "trails.ndjson"
    water = tmp_path / "water.ndjson"
    tw.features_to_ndjson(
        [(LineString([(-122.4, 37.7), (-122.3, 37.8)]), {"kind": "path"}, 9)], trails)
    tw.features_to_ndjson(
        [(LineString([(-122.4, 37.7), (-122.35, 37.75)]), {"kind": "stream"}, 11)], water)

    out = tmp_path / "overlay.pmtiles"
    n = tw.build_overlay({"trails": trails, "water": water}, out, max_zoom=14)
    assert n == 2
    assert out.exists() and out.stat().st_size > 0
    _assert_is_pmtiles(out)
    assert _header_max_zoom(out) == 14


@pytest.mark.skipif(not HAS_TILEJOIN, reason="tile-join not installed")
@pytest.mark.skipif(not HAS_TIPPECANOE, reason="tippecanoe not installed")
def test_merge_overlays_joins_regions(tmp_path):
    def _overlay(name, line):
        nd = tmp_path / f"{name}.ndjson"
        tw.features_to_ndjson([(LineString(line), {"kind": "path"}, 9)], nd)
        out = tmp_path / f"{name}.pmtiles"
        tw.build_overlay({"trails": nd}, out, max_zoom=12)
        return str(out)

    a = _overlay("a", [(-122.4, 37.7), (-122.3, 37.8)])
    b = _overlay("b", [(-71.1, 42.3), (-71.0, 42.4)])
    master = tmp_path / "master_overlay.pmtiles"
    assert tw.merge_overlays([a, b], master) == 2
    assert master.exists() and master.stat().st_size > 0
    _assert_is_pmtiles(master)


def test_merge_overlays_single_source_copies(tmp_path):
    src = tmp_path / "one.pmtiles"
    src.write_bytes(b"PMTILES-FAKE-CONTENT")
    out = tmp_path / "master_overlay.pmtiles"
    assert tw.merge_overlays([str(src)], out) == 1
    assert out.read_bytes() == b"PMTILES-FAKE-CONTENT"


def test_merge_overlays_no_sources(tmp_path):
    out = tmp_path / "master_overlay.pmtiles"
    assert tw.merge_overlays([], out) == 0
    assert not out.exists()


@pytest.mark.skipif(not HAS_TILEJOIN, reason="tile-join not installed")
@pytest.mark.skipif(not HAS_TIPPECANOE, reason="tippecanoe not installed")
def test_joining_only_shared_tiles_matches_a_full_tile_join(tmp_path):
    """The shared-tiles-only merge is a speed-up, not a different answer: every
    tile, shared or not, decodes to the same features as tile-joining it all —
    the seam along a common edge included."""
    import gzip
    import subprocess

    import mapbox_vector_tile
    from pmtiles.reader import MmapSource, Reader, all_tiles

    def _overlay(name, line):
        nd = tmp_path / f"{name}.ndjson"
        tw.features_to_ndjson([(LineString(line), {"kind": "path"}, 6)], nd)
        out = tmp_path / f"{name}.pmtiles"
        tw.build_overlay({"trails": nd}, out, max_zoom=12)
        return str(out)

    # Two areas side by side: they share low-zoom tiles and the edge band.
    a = _overlay("a", [(-121.40, 44.00), (-121.21, 44.10)])
    b = _overlay("b", [(-121.19, 44.00), (-121.00, 44.10)])
    full = tmp_path / "full.pmtiles"
    subprocess.run(["tile-join", "-o", str(full), "--force", "--no-tile-size-limit", a, b],
                   check=True, capture_output=True)
    hybrid = tmp_path / "hybrid.pmtiles"
    tw.merge_overlays([a, b], hybrid)

    def tiles(path):
        with open(path, "rb") as f:
            out = {}
            for zxy, data in all_tiles(Reader(MmapSource(f)).get_bytes):
                layers = mapbox_vector_tile.decode(gzip.decompress(data))
                out[zxy] = sorted(
                    (name, str(feat["geometry"])) for name, layer in layers.items() for feat in layer["features"]
                )
            return out

    expected, got = tiles(full), tiles(hybrid)
    assert got.keys() == expected.keys()
    assert any(len(v) > 1 for v in expected.values()), "the areas should share a tile"
    for zxy in expected:
        assert got[zxy] == expected[zxy], zxy


def test_the_overlay_is_one_full_detail_run_unless_coarse_detail_is_asked_for():
    """The POI and long-trail archives build through build_overlay too, and
    must come out as they always have: one run, tippecanoe's full detail."""
    assert tw.overlay_passes(6, 15, None) == [(6, 15, ["--simplification=10"])]
    assert tw.overlay_passes(13, 15, 10) == [(13, 15, ["--simplification=10"])]


def test_coarse_detail_builds_the_zooms_below_13_in_a_run_of_their_own():
    """tippecanoe has one detail for its top zoom and one for all below it, so
    coarsening z6-12 alone takes a second run. That run's simplification is
    in tile units: it has to shrink with the units, or lines lose shape on
    the ground. Its base zoom stays the whole build's, so points are thinned
    as one z15 build would thin them."""
    coarse, full = tw.overlay_passes(6, 15, 10)
    assert coarse == (6, 12, ["--full-detail=10", "--low-detail=10",
                              "--simplification=2.5", "--base-zoom=15"])
    assert full == (13, 15, ["--simplification=10"])


@pytest.mark.skipif(not HAS_TIPPECANOE, reason="tippecanoe not installed")
def test_a_coarse_build_is_one_archive_with_full_detail_from_z13(tmp_path):
    """The two runs must come out as one archive that describes itself as one
    build would: every zoom present, coarse tiles only below z13, and the
    layer's zoom range spanning both runs."""
    import gzip

    import mapbox_vector_tile
    from pmtiles.reader import MmapSource, Reader, all_tiles

    nd = tmp_path / "trails.ndjson"
    tw.features_to_ndjson([(LineString([(-122.4, 37.7), (-122.39, 37.71)]), {"kind": "path"}, 11)], nd)
    out = tmp_path / "overlay.pmtiles"
    seen = []
    assert tw.build_overlay({"trails": nd}, out, min_zoom=11, max_zoom=14,
                            coarse_detail=10, progress_cb=seen.append) == 1
    _assert_is_pmtiles(out)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["overlay.pmtiles", "trails.ndjson"]
    with open(out, "rb") as f:
        reader = Reader(MmapSource(f))
        header, metadata = reader.header(), reader.metadata()
        extents = {}
        for (z, _, _), data in all_tiles(reader.get_bytes):
            extents.setdefault(z, set()).add(mapbox_vector_tile.decode(gzip.decompress(data))["trails"]["extent"])
    assert (header["min_zoom"], header["max_zoom"]) == (11, 14)
    assert extents == {11: {1024}, 12: {1024}, 13: {4096}, 14: {4096}}
    layer = next(vl for vl in metadata["vector_layers"] if vl["id"] == "trails")
    assert (layer["minzoom"], layer["maxzoom"]) == (11, 14)
    assert max(seen) <= 100.0


def test_only_public_lands_are_written_below_z6(tmp_path):
    """The overlay starts at z4 for public lands alone. The national trails are
    graded 3 and regional ones 5; written as graded, they would fill the z4-5
    tiles that the archive's old z6 start kept them out of. Archives that are
    not the overlay keep the zoom they pass."""
    from app.routes.regions import thematic

    line = LineString([(-122.4, 37.7), (-122.3, 37.8)])
    # Public land is carried a zoom before its grade (FADE_LEAD), the rest
    # from their grade.
    cases = [("trails", 3, 6), ("water", 5, 6), ("trails", 9, 9), ("landuse", 5, 4),
             ("landuse", 3, 4), ("landuse", 9, 8), ("landuse", 30, 15), (None, 3, 3)]
    for layer, mz, want in cases:
        out = tmp_path / f"{layer}-{mz}.ndjson"
        tw.features_to_ndjson([(line, {"kind": "path", "cat": "forest"}, mz)], out, layer=layer)
        assert json.loads(out.read_text())["tippecanoe"]["minzoom"] == want, (layer, mz)
        if layer is not None:
            streamed = json.loads(thematic._ndjson_feature_line(line, {"kind": "path"}, mz, layer))
            assert streamed["tippecanoe"]["minzoom"] == want, (layer, mz)


@pytest.mark.skipif(not HAS_TIPPECANOE, reason="tippecanoe not installed")
def test_a_public_land_is_in_the_tiles_a_zoom_before_its_grade(tmp_path):
    """The map's zoom buttons land on whole zooms, and a name or an area due at
    the zoom one lands on must be there, whole. It fades in over the zoom
    before (frontend style/fade.js), which it can only do if the tiles already
    hold it then: a forest graded 8 and its name ranked for 9 are in the
    tiles from 7 and 8."""
    from app.scripts import overlay_attributes as inventory

    landuse = tmp_path / "landuse.ndjson"
    forest = Polygon([(-111, 39.5), (-109, 39.5), (-109, 41), (-111, 41), (-111, 39.5)])
    tw.features_to_ndjson([
        (forest, {"cat": "forest", "min_zoom": 8}, 8),
        (forest.representative_point(), {"name": "A", "label": 1, "min_zoom": 8, "label_z": 9}, 9),
    ], landuse, layer="landuse")
    out = tmp_path / "publiclands.pmtiles"
    assert tw.build_overlay({"landuse": landuse}, out, max_zoom=10) == 1
    found = inventory.tile_attributes(out)
    assert found["landuse"]["cat"][1:] == [7, 10]
    assert found["landuse"]["label_z"][1:] == [8, 10]


@pytest.mark.skipif(not HAS_TIPPECANOE, reason="tippecanoe not installed")
def test_an_overlay_holds_nothing_but_public_lands_at_z4_and_z5(tmp_path):
    """The overlay is built from z4 (OVERLAY_MIN_ZOOM), and its z4-5 tiles hold
    the landuse layer only: a national trail there would be drawn at a zoom
    no trail style was written for, and weigh down tiles that span a state."""
    from app.scripts import overlay_attributes as inventory

    trails, landuse = tmp_path / "trails.ndjson", tmp_path / "landuse.ndjson"
    tw.features_to_ndjson([(LineString([(-110.4, 40.0), (-109.6, 40.4)]),
                            {"kind": "route", "route": 1, "min_zoom": 3}, 3)], trails, layer="trails")
    tw.features_to_ndjson([(Polygon([(-111, 39.5), (-109, 39.5), (-109, 41), (-111, 41), (-111, 39.5)]),
                            {"cat": "forest", "min_zoom": 4}, 4)], landuse, layer="landuse")
    out = tmp_path / "overlay.pmtiles"
    assert tw.build_overlay({"trails": trails, "landuse": landuse}, out, max_zoom=7) == 2
    from pmtiles.reader import MmapSource, Reader
    with open(out, "rb") as f:
        assert Reader(MmapSource(f)).header()["min_zoom"] == tw.OVERLAY_MIN_ZOOM == 4
    found = inventory.tile_attributes(out)
    assert found["landuse"]["cat"][1:] == [4, 7]
    assert found["trails"]["kind"][1:] == [6, 7]
