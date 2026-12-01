# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""scripts/build_publiclands_pack.py, end to end on a synthetic extract and a
synthetic planet: the pack it writes, and the index entry it prints, go
through the installer's own checks, so the two cannot drift apart."""

import gzip
import hashlib
import importlib.util
import json
from pathlib import Path

import mapbox_vector_tile
import pytest
from pmtiles.reader import MmapSource, all_tiles
from shapely.geometry import box, mapping

from app.config import settings
from app.services import landuse_labels, map_builds, publiclands_packs, publiclands_regions
from app.services.tile_archives import header
from tests.test_services.test_landuse_labels import CITY, write_planet

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "build_publiclands_pack.py"
URL = "https://github.com/example/example/releases/download/v1/aa.pmtiles"


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location("build_publiclands_pack", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _table(tmp_path, monkeypatch, rows):
    doc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"code": code, "name": name}, "geometry": mapping(geom)}
        for code, name, geom in rows]}
    path = tmp_path / "regions.geojson"
    path.write_text(json.dumps(doc))
    monkeypatch.setattr(publiclands_regions, "_table", publiclands_regions.load(path))


@pytest.fixture
def ground(tmp_path, monkeypatch):
    """Two regions side by side, an extract with a public forest in each and a
    small reserve in the first, and a planet with a city at the first forest's
    centre, its name shown from z4."""
    _table(tmp_path, monkeypatch, [("aa", "Region A", box(9, 44, 11, 47)),
                                   ("bb", "Region B", box(11, 44, 13, 47))])
    map_data = tmp_path / "map-data"
    monkeypatch.setattr(settings, "map_data_dir", str(map_data))
    city = {**CITY, "min_zoom": 3.0}
    write_planet(map_data / landuse_labels.PLANET_BASEMAP, [(10.3, 45.25, city)],
                 zooms=range(4, 11))
    areas = [
        ((10.0, 45.0, 10.6, 45.5), {"boundary": "protected_area", "name": "Example Forest",
                                    "operator": "United States Forest Service"}),
        ((9.5, 46.0, 9.52, 46.02), {"leisure": "nature_reserve", "name": "Example Reserve"}),
        ((12.0, 45.0, 12.6, 45.5), {"boundary": "protected_area", "name": "Other Forest",
                                    "operator": "United States Forest Service"}),
    ]
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', '<osm version="0.6" generator="test">']
    ways = []
    for i, ((w, s, e, n), tags) in enumerate(areas):
        ids = [i * 10 + k + 1 for k in range(4)]
        for nid, (lon, lat) in zip(ids, ((w, s), (e, s), (e, n), (w, n))):
            lines.append(f'<node id="{nid}" version="1" lat="{lat}" lon="{lon}"/>')
        ways.append((i + 1, ids, tags))
    for wid, ids, tags in ways:
        lines.append(f'<way id="{wid}" version="1">')
        lines += [f'<nd ref="{n}"/>' for n in ids + ids[:1]]
        lines += [f'<tag k="{k}" v="{v}"/>' for k, v in tags.items()]
        lines.append("</way>")
    lines.append("</osm>")
    extract = tmp_path / "extract.osm"
    extract.write_text("\n".join(lines))
    return extract


def _features(path):
    out = []
    with open(path, "rb") as f:
        for _, data in all_tiles(MmapSource(f)):
            out += mapbox_vector_tile.decode(gzip.decompress(data))["landuse"]["features"]
    return out


def test_the_pack_and_its_entry_pass_the_installers_checks(script, ground, tmp_path, capsys):
    """A pack the installer refuses, or an entry it skips, is found only when
    every install fails to fetch it; the script's output is checked by the
    installer's own code instead."""
    out = tmp_path / "out" / "aa.pmtiles"
    entry = script.main([str(ground), str(out), "--region", "aa", "--url", URL, "--stats"])
    stats = entry.pop("stats")
    printed = json.loads(capsys.readouterr().out)
    assert printed.pop("stats")["features"] == stats["features"] and printed == entry

    assert publiclands_packs.check_pack(out, "aa") == {
        "region": "aa", "name": "Region A", "built": entry["built"]}
    [parsed] = publiclands_packs.parse_index({"schema": 1, "packs": [entry]})
    assert parsed == {**entry, "bbox": [9.0, 44.0, 11.0, 47.0]}
    assert entry["size"] == out.stat().st_size
    assert entry["sha256"] == hashlib.sha256(out.read_bytes()).hexdigest()

    h = header(out)
    assert (h["min_zoom"], h["max_zoom"]) == (script.MIN_ZOOM, script.MAX_ZOOM) == (4, 12)
    tag = json.loads(publiclands_packs._read_header_and_metadata(out)[1]["tracks_publiclands"])
    assert tag["classify_version"] == map_builds.OVERLAY_VERSION and tag["schema"] == 1
    assert "extract" not in tag["source"]  # the build machine's file name stays there

    # The region's parcels only, with the contract's attributes.
    feats = _features(out)
    assert {f["properties"]["region"] for f in feats} == {"aa"}
    labels = {f["properties"]["name"]: f["properties"]["label_z"]
              for f in feats if f["properties"].get("label") == 1}
    assert set(labels) == {"Example Forest", "Example Reserve"}
    # The forest is big enough to show from z4, and its name, under the city's,
    # never finds room: ranked against the planet's towns, as the overlay is.
    assert labels["Example Forest"] == 14
    assert stats["zooms"][4]["polygons"] >= 1 and sorted(stats["zooms"]) == list(range(4, 13))
    assert sum(stats["label_z"].values()) == 2


def test_no_planet_basemap_is_refused_unless_asked_for(script, ground, tmp_path, monkeypatch):
    """A pack ranked without towns prints names beside town names for every
    install that downloads it, until the next release; it is built only on
    purpose."""
    monkeypatch.setattr(settings, "map_data_dir", str(tmp_path / "empty"))
    out = tmp_path / "aa.pmtiles"
    with pytest.raises(SystemExit, match="planet basemap"):
        script.build(ground, out, region="aa")
    assert not out.exists()
    entry = script.build(ground, out, region="aa", without_towns=True)
    assert entry["url"] is None and publiclands_packs.check_pack(out, "aa")["region"] == "aa"


def test_a_url_the_installer_refuses_is_refused_before_the_build(script, ground, tmp_path):
    """Found after the build, a bad url costs the hour the build took; found
    by the installs, it costs every one of them the pack."""
    with pytest.raises(SystemExit, match="url"):
        script.build(ground, tmp_path / "aa.pmtiles", region="aa",
                     url="https://example.com/aa.pmtiles")
    assert not (tmp_path / "aa.pmtiles").exists()


def test_a_region_across_the_antimeridian_gets_the_box_across_it(script, tmp_path, monkeypatch):
    """The plain box of a region on both sides of 180° spans the world, and an
    install on any continent at its latitudes would be offered the pack."""
    _table(tmp_path, monkeypatch, [
        ("aa", "Across", box(172.5, 51.0, 180.0, 53.0).union(box(-180.0, 50.0, -130.0, 60.0))
         .union(box(-125.0, 30.0, -66.95, 49.0))),
        ("bb", "Plain", box(9.00001, 44.0, 11.0, 47.12345))])
    across, plain = publiclands_regions.table()
    assert script.region_bbox(across) == [172.5, 30.0, -66.95, 60.0]
    assert script.region_bbox(plain) == [9.0, 44.0, 11.0, 47.124]
    for row in (across, plain):
        assert publiclands_packs.parse_index({"schema": 1, "packs": [{
            "region": row.code, "url": URL, "size": 1, "sha256": "0" * 64,
            "bbox": script.region_bbox(row)}]})
