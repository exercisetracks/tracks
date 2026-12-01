# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The public-lands region table: which region's pack a parcel belongs to.

Every public-land feature is tagged with the region that holds its parcel, and
the style hides an overlay's copy wherever that region's pack is installed
(docs/public-lands-plan.md). A point the table puts in the wrong region is a
parcel drawn twice, or not at all, once a pack is installed.
"""

import importlib.util
import json
import re
from pathlib import Path

import pytest
import shapely
from shapely.geometry import Point, box, mapping

from app.services import publiclands_regions

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "build_publiclands_regions.py"


@pytest.mark.parametrize("lon,lat", [
    (-98.58, 39.83),    # Kansas, the middle of the lower 48
    (-147.7, 64.8),     # interior Alaska
    (174.1, 52.72),     # the western Aleutians, across the antimeridian
    (-155.5, 19.6),     # Hawaii's Big Island
    (-157.86, 21.31),   # Oahu
])
def test_the_us_holds_the_lower_48_alaska_and_hawaii(lon, lat):
    """The table is built from one country's many parts; a part lost to the
    build (an island chain cut at the antimeridian, say) would leave its
    public land in no region, drawn from overlays only, never from the pack."""
    assert publiclands_regions.region_for(lon, lat) == "us"


def test_the_us_reaches_20_km_out_to_sea():
    """Coastal and island reserves often reach past Natural Earth's 1:10m
    coastline; the 20 km margin keeps their parcels in the region, while the
    open sea beyond it is in none."""
    assert publiclands_regions.region_for(-75.42, 35.22) == "us"   # 10 km off Cape Hatteras
    assert publiclands_regions.region_for(-75.09, 35.22) is None   # 40 km off it


@pytest.mark.parametrize("lon,lat", [
    (-100.0, 49.1),     # Manitoba, 11 km north of the 49th parallel
    (-117.03, 32.50),   # Tijuana, a few km south of the border
    (-102.0, 23.0),     # central Mexico
    (-169.06, 65.78),   # Big Diomede (Russia), 4 km from Little Diomede
])
def test_the_land_border_follows_the_border_line(lon, lat):
    """The sea margin is grown from the whole country, so it spills 20 km over
    every land border too; unless the neighbours' land is taken off again, a
    Canadian or Mexican park by the border would be tagged as the US's and
    hidden by a US pack that does not hold it."""
    assert publiclands_regions.region_for(lon, lat) is None


def test_the_us_side_of_the_border_stays_in():
    """The other half of the border test: taking the neighbours off must not
    take the US's own border strip with them."""
    assert publiclands_regions.region_for(-100.0, 48.95) == "us"
    assert publiclands_regions.region_for(-117.03, 32.56) == "us"
    assert publiclands_regions.region_for(-168.93, 65.76) == "us"   # Little Diomede


def test_open_ocean_is_in_no_region():
    """A point in no region is answered None, not the nearest region."""
    assert publiclands_regions.region_for(-140.0, 30.0) is None
    assert publiclands_regions.region_for(0.0, 0.0) is None


def test_region_codes_are_lowercase_iso_alpha_2():
    """The codes are the contract between the builder, the server's manifest
    and the style's `in` test (docs/public-lands-plan.md); one written another
    way matches nothing and every overlay feature is drawn under the pack."""
    codes = publiclands_regions.codes()
    assert "us" in codes
    assert all(re.fullmatch(r"[a-z]{2}", c) for c in codes)
    assert len(set(codes)) == len(codes)


def test_every_regions_polygon_is_prepared():
    """region_for runs once per parcel of a continent when a pack is built. An
    unprepared polygon walks all its edges on every call; prepared, a lookup
    is an index probe."""
    for row in publiclands_regions.table():
        assert shapely.is_prepared(row.polygon), row.code


def test_the_first_region_in_table_order_wins(tmp_path, monkeypatch):
    """Regions may overlap (a margin at sea, a disputed strip); a parcel in two
    must get the same one every time, in every overlay and in the pack."""
    doc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"code": "aa", "name": "A"}, "geometry": mapping(box(0, 0, 2, 2))},
        {"type": "Feature", "properties": {"code": "bb", "name": "B"}, "geometry": mapping(box(1, 0, 3, 2))},
    ]}
    path = tmp_path / "regions.geojson"
    path.write_text(json.dumps(doc))
    monkeypatch.setattr(publiclands_regions, "_table", publiclands_regions.load(path))
    assert publiclands_regions.codes() == ("aa", "bb")
    assert publiclands_regions.region_for(1.5, 1.0) == "aa"
    assert publiclands_regions.region_for(2.5, 1.0) == "bb"
    assert publiclands_regions.region_for(0.0, 1.0) == "aa"     # on the edge counts as in
    assert publiclands_regions.region_for(5.0, 1.0) is None


def test_the_table_ships_small():
    """The file ships with the code and is read by every overlay build; the
    script simplifies it to stay a few hundred KB at most."""
    assert publiclands_regions.DATA_PATH.stat().st_size < 300 * 1024


def _script():
    spec = importlib.util.spec_from_file_location("build_publiclands_regions", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_script_grows_a_country_out_to_sea_but_not_over_a_neighbour():
    """How the region polygon is drawn: 20 km of sea added all round, a land
    neighbour's ground taken back off, a far-off country left alone."""
    script = _script()
    countries = {"AAA": box(0, 0, 2, 2), "BBB": box(2, 0, 4, 2), "CCC": box(10, 10, 11, 11)}
    region = script.region_polygon(countries, "AAA")
    assert region.contains(Point(1, 1))
    assert region.contains(Point(1, -0.1))       # 11 km out to sea
    assert not region.contains(Point(1, -0.3))   # 33 km out
    assert not region.contains(Point(2.05, 1))   # the neighbour's land
    assert region.intersection(countries["BBB"]).area < 1e-6


def test_the_script_grows_a_country_across_the_antimeridian():
    """A part beside ±180° comes back from its projection past ±180°; folded
    the wrong way it would be a band right round the world."""
    script = _script()
    country = box(179.8, 60, 180, 61).union(box(-180, 60, -179.8, 61))
    region = script.region_polygon({"AAA": country}, "AAA")
    assert region.contains(Point(179.9, 60.5)) and region.contains(Point(-179.9, 60.5))
    assert region.contains(Point(-179.6, 60.5))      # ~11 km past the east edge
    assert region.area < 2.0
    assert -180 <= region.bounds[0] and region.bounds[2] <= 180
