# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The public-land builder: what an area is, which region it belongs to, the
zoom each of its pieces is drawn from, and the zoom its name shows from
(docs/public-lands-plan.md).

All geometry here is synthetic, and the region table is swapped for two
made-up regions side by side, `aa` (lon 9-11) and `bb` (lon 11-13), so that
a test says exactly which parcel lies where. The towns the names are ranked
against come from a synthetic planet basemap, or from none.
"""

import json
import math

import pytest
from shapely.geometry import LineString, Point, box, mapping

from app.config import settings
from app.services import landuse_builder, landuse_labels, osm_source, poi_builder, publiclands_regions
from tests.test_services.test_landuse_labels import CITY, write_planet

FOREST = {"boundary": "protected_area", "name": "Example Forest",
          "operator": "United States Forest Service"}
WILDERNESS = {"boundary": "protected_area", "name": "Example Wilderness",
              "protection_title": "Wilderness Area", "operator": "United States Forest Service"}
BLM = {"boundary": "protected_area", "operator": "Bureau of Land Management"}


@pytest.fixture(autouse=True)
def map_data(tmp_path, monkeypatch):
    """An empty map data directory: the names are ranked against the towns of
    the developer's own planet basemap otherwise, and the tests read it."""
    d = tmp_path / "map-data"
    d.mkdir()
    monkeypatch.setattr(settings, "map_data_dir", str(d))
    return d


@pytest.fixture
def regions(tmp_path, monkeypatch):
    doc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"code": code, "name": code.upper()},
         "geometry": mapping(poly)}
        for code, poly in (("aa", box(9, 44, 11, 47)), ("bb", box(11, 44, 13, 47)))]}
    path = tmp_path / "regions.geojson"
    path.write_text(json.dumps(doc))
    monkeypatch.setattr(publiclands_regions, "_table", publiclands_regions.load(path))


def _square(lon, lat, km2):
    """A square of about `km2` on the ground, centred on (lon, lat)."""
    side_lat = math.sqrt(km2) / 111.32
    side_lon = side_lat / math.cos(math.radians(lat))
    return box(lon - side_lon / 2, lat - side_lat / 2, lon + side_lon / 2, lat + side_lat / 2)


def _dissolve(*parcels):
    groups: dict = {}
    for tags, geom in parcels:
        landuse_builder.collect_feature(tags, geom, groups)
    return landuse_builder.dissolve_groups(groups)


def _polygons(feats):
    return [(g, p, mz) for g, p, mz in feats if g.geom_type != "Point"]


def _labels(feats):
    return [(g, p, mz) for g, p, mz in feats if p.get("label") == 1]


def _edges(feats, host=False):
    return [(g, p, mz) for g, p, mz in feats
            if p.get("edge_label") == 1 and bool(p.get("boundary_host")) == host]


# ── What an area is ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("tags", [
    {"boundary": "protected_area", "name": "Example Wilderness Study Area",
     "operator": "Bureau of Land Management"},
    {"boundary": "protected_area", "name": "Example Mesa",
     "protection_title": "Wilderness Study Area", "operator": "BLM"},
    {"boundary": "protected_area", "name": "Example Mesa Wilderness",
     "protection_title": "Wilderness Study Area", "operator": "BLM;US Forest Service"},
])
def test_a_wilderness_study_area_is_not_drawn_as_wilderness(tags):
    """A study area is land being considered for wilderness, not wilderness.
    The wilderness test ran first, and its "wilderness" substring caught every
    one of them, so the map claimed a protection they do not have."""
    cat, land_type, ownership, _ = landuse_builder.classify_landuse(tags)
    assert (cat, land_type, ownership) == ("blm", "BLM public land", "public")


def test_a_forest_service_study_area_is_drawn_as_its_forest():
    """The Forest Service has study areas too; drawing one as BLM land would
    name the wrong agency."""
    tags = {"boundary": "protected_area", "name": "Example Wilderness Study Area",
            "operator": "US Forest Service"}
    assert landuse_builder.classify_landuse(tags)[:2] == ("forest", "National Forest")


@pytest.mark.parametrize("tags", [
    WILDERNESS,
    {"boundary": "protected_area", "name": "Example Wilderness", "operator": "Bureau of Land Management"},
])
def test_a_designated_wilderness_is_still_wilderness(tags):
    """Moving the study-area test ahead of the wilderness one must not take
    real wilderness with it, whoever runs it."""
    assert landuse_builder.classify_landuse(tags)[0] == "wilderness"


@pytest.mark.parametrize("tags", [
    {"boundary": "protected_area", "name": "BLM - Example Field Office",
     "operator": "Bureau of Land Management", "protect_class": "5"},
    {"boundary": "protected_area", "name": "Example Field Office", "operator": "BLM",
     "owner": "United States Department of Interior, Bureau of Land Management"},
    {"boundary": "protected_area", "leisure": "nature_reserve", "name": "Example Field Office",
     "owner": "United States Department of Interior, Bureau of Land Management",
     "ownership": "national"},
    {"boundary": "protected_area", "name": "Example District Office",
     "operator": "Bureau of Land Management"},
])
def test_a_blm_field_office_is_blm_land_without_the_offices_name(tags):
    """An office's polygon is the BLM land that office manages, holed where
    the private land is. Dropped, all that land left the map; drawn under the
    office's name, it printed an agency unit as if it were a place. Tags that
    would make it a nature reserve or a protected area must not win either."""
    assert landuse_builder.classify_landuse(tags) == ("blm", "BLM public land", "public", 4)
    assert landuse_builder.area_name(tags) == ""


def test_a_field_office_dissolves_into_the_blm_land_around_it(regions):
    """Unnamed, the office's polygon is one area with the unnamed BLM land
    beside it: one wash, one outline, and no centre label for the office."""
    office = {"boundary": "protected_area", "name": "Example Field Office", "operator": "BLM"}
    feats = _dissolve((office, box(10.0, 45.0, 10.2, 45.2)), (BLM, box(10.2, 45.0, 10.4, 45.2)))
    [(geom, props, _)] = _polygons(feats)
    assert geom.geom_type == "Polygon" and geom.area == pytest.approx(0.08, rel=1e-3)
    assert props["cat"] == "blm" and "name" not in props
    assert not _labels(feats)
    assert not any("name" in p for _, p, _ in feats)


@pytest.mark.parametrize("tags", [
    BLM,
    {"boundary": "protected_area", "name": "BLM", "operator": "Bureau of Land Management"},
    {"boundary": "protected_area", "name": "Example National Conservation Area",
     "operator": "Bureau of Land Management"},
    {"boundary": "protected_area", "name": "Example Area of Critical Environmental Concern",
     "operator": "BLM"},
])
def test_the_blms_own_parcels_are_still_blm_land_under_their_own_names(tags):
    """The office rule is narrow on purpose: the BLM's other land keeps its
    category and, when it has one, its name."""
    assert landuse_builder.classify_landuse(tags)[0] == "blm"
    assert landuse_builder.area_name(tags) == (tags.get("name") or "")


def test_an_office_of_another_agency_is_left_to_the_other_rules():
    """Only the BLM's offices are made unnamed BLM land; another agency's
    "… Field Office" is whatever its other tags make it, name and all."""
    tags = {"landuse": "military", "name": "Example Field Office",
            "operator": "United States Army Corps of Engineers"}
    assert landuse_builder.classify_landuse(tags)[0] == "military"
    assert landuse_builder.area_name(tags) == "Example Field Office"


@pytest.mark.parametrize("tags,cat", [
    (FOREST, "forest"),
    (WILDERNESS, "wilderness"),
    ({"boundary": "national_park", "name": "Example National Park"}, "park"),
    ({"boundary": "national_park", "name": "Example National Monument"}, "park"),
    (BLM, "blm"),
    ({"boundary": "protected_area", "name": "Example State Forest"}, "state"),
    ({"boundary": "protected_area", "ownership": "national"}, "federal"),
])
def test_the_large_federal_and_state_lands_may_be_drawn_from_z4(tags, cat):
    """Public lands fade in at z4 with the state labels; a category floor above
    the area grade would hold a 2,000 km² forest back to z6 or z7."""
    got = landuse_builder.classify_landuse(tags)
    assert got[0] == cat and got[3] == 4


@pytest.mark.parametrize("tags,floor", [
    ({"boundary": "aboriginal_lands", "name": "Example Reservation"}, 7),
    ({"landuse": "military"}, 7),
    ({"leisure": "nature_reserve", "name": "Example Preserve"}, 9),
])
def test_tribal_military_and_reserve_land_keep_their_later_floors(tags, floor):
    """The overview is about land open to the public; these categories are not
    that, and "nature reserve" tags anything down to a pocket park."""
    assert landuse_builder.classify_landuse(tags)[3] == floor


# ── Zooms ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("km2,zoom", [
    (landuse_builder.GRADE_Z4_KM2_AT_40N * 1.1, 4),
    (landuse_builder.GRADE_Z4_KM2_AT_40N * 0.9, 5),
    (landuse_builder.GRADE_Z5_KM2_AT_40N * 1.1, 5),
    (landuse_builder.GRADE_Z5_KM2_AT_40N * 0.9, 6),
])
def test_grades_4_and_5_are_given_by_size_at_40_north(regions, km2, zoom):
    """The two overview grades: a part of at least GRADE_Z4_KM2_AT_40N (at
    40° N) is drawn from z4, one of GRADE_Z5_KM2_AT_40N from z5, and anything
    smaller from z6 on, as before."""
    [(_, props, mz)] = _polygons(_dissolve((FOREST, _square(10.0, 40.0, km2))))
    assert props["min_zoom"] == mz == zoom


def test_each_part_of_an_area_is_graded_by_its_own_size(regions):
    """Graded by the whole area, a forest's detached scrap took the forest's
    zoom and was drawn as a speck at overview; each part now has its own."""
    feats = _dissolve((FOREST, _square(10.0, 45.0, 3000)), (FOREST, box(10.8, 45.0, 10.81, 45.01)))
    polygons = sorted(_polygons(feats), key=lambda f: f[2])
    assert [(p["min_zoom"], mz) for _, p, mz in polygons] == [(4, 4), (9, 9)]
    assert polygons[0][0].area > polygons[1][0].area


def test_parts_of_one_grade_are_drawn_as_one_feature(regions):
    """Parts are regrouped by grade, so a forest of a dozen big blocks is still
    one wash and one outline, not a dozen features in every tile."""
    feats = _dissolve((FOREST, _square(9.5, 45.0, 3000)), (FOREST, _square(10.5, 45.0, 3000)))
    [(geom, props, mz)] = _polygons(feats)
    assert geom.geom_type == "MultiPolygon" and len(geom.geoms) == 2
    assert props["min_zoom"] == mz == 4


def test_the_centre_label_sits_in_the_largest_part_and_takes_its_zoom(regions):
    """The name belongs to the part it is printed in: taking the area's best
    grade, it would float over empty ground before its part is drawn."""
    big, scrap = _square(10.0, 45.0, 500), box(10.8, 45.0, 10.81, 45.01)
    [(point, props, mz)] = _labels(_dissolve((FOREST, big), (FOREST, scrap)))
    assert big.contains(point)
    assert props["min_zoom"] == 5
    # With nothing beside it, the name shows from its part's grade; the
    # point's tile minzoom is its label_z.
    assert props["label_z"] == mz == 5


def test_edge_points_are_only_in_the_tiles_that_draw_them(regions):
    """Boundary labels are drawn from z12.5 only, on the web and the phone; a
    forest's ring is sampled every 3.6 km, so from its own grade on its edge
    points were most of each tile's weight and drew nothing until z12."""
    feats = _dissolve((FOREST, _square(10.0, 45.0, 3000)), (WILDERNESS, _square(10.0, 45.0, 50)))
    own, hosts = _edges(feats), _edges(feats, host=True)
    assert own and hosts
    # Each still carries its part's grade; only its tile minzoom moves.
    assert {p["min_zoom"] for _, p, _ in own} == {4, 6}
    assert {mz for _, _, mz in own + hosts} == {landuse_builder._EDGE_MIN_ZOOM} == {12}


# ── Names ────────────────────────────────────────────────────────────────────

def test_a_name_beside_a_town_waits_for_room_beside_the_town_name(regions, map_data):
    """The towns are what the ranking keeps public-land names off; a town lost
    on the way into a build lets the name take the town's spot. Here the town
    sits on the forest's label point, so the name never finds room and lands
    on the last zoom."""
    forest = [(mapping(_square(10.0, 45.0, 100)), FOREST)]   # grade 6: the city (z5) is up
    [(_, props, _)] = _labels(landuse_builder.build_landuse_features(forest))
    assert props["min_zoom"] == props["label_z"] == 6
    write_planet(map_data / landuse_labels.PLANET_BASEMAP, [(10.0, 45.0, CITY)], zooms=range(4, 11))
    [(_, props, mz)] = _labels(landuse_builder.build_landuse_features(forest))
    assert props["min_zoom"] == 6 and props["label_z"] == mz == landuse_builder.LABEL_Z_MAX


def test_names_are_ranked_against_every_other_area_of_the_build(regions):
    """Two forests' names 12 km apart cannot both show at z6. Ranked area by
    area, each would win its own grade's zoom and the two would print over
    each other; ranked together, the larger area's name shows first."""
    feats = _dissolve((dict(FOREST, name="Big Forest"), _square(10.0, 45.0, 120)),
                      (dict(FOREST, name="Small Forest"), _square(10.15, 45.0, 100)))
    zooms = {p["name"]: p["label_z"] for _, p, _ in _labels(feats)}
    assert {p["min_zoom"] for _, p, _ in _labels(feats)} == {6}
    assert zooms["Big Forest"] == 6 and zooms["Small Forest"] > 6


def test_the_towns_are_read_around_the_named_areas_on_each_side_of_the_antimeridian(
        regions, monkeypatch):
    """One box around parts on both sides of the antimeridian (the Aleutians)
    spans the world, and the whole planet would be read for one region. An
    unnamed area has no name to rank, so the towns around it are not read."""
    asked = []
    monkeypatch.setattr(landuse_labels, "basemap_towns",
                        lambda boxes, **kw: asked.append(boxes) or [])
    groups: dict = {}
    for tags, geom in ((FOREST, box(-179.9, 51.0, -179.5, 51.5)),
                       (FOREST, box(179.2, 52.0, 179.8, 52.5)),
                       (BLM, box(10.0, 45.0, 10.5, 45.5))):
        landuse_builder.collect_feature(tags, geom, groups)
    landuse_builder.label_towns(groups)
    assert asked == [[(-179.9, 51.0, -179.5, 51.5), (179.2, 52.0, 179.8, 52.5)]]
    asked.clear()
    assert landuse_builder.label_towns({k: v for k, v in groups.items() if not k[4]}) == []
    assert asked == []


def test_the_streaming_overlay_ranks_its_names_against_its_towns(regions, map_data, tmp_path,
                                                                monkeypatch):
    """An area's overlay is built in one streaming pass; the basemap's towns
    around its names have to reach the one ranking at its end."""
    from app.routes.regions import thematic

    write_planet(map_data / landuse_labels.PLANET_BASEMAP, [(10.0, 45.0, CITY)], zooms=range(4, 11))
    lines = [{"type": "Feature", "geometry": mapping(_square(10.0, 45.0, 100)),
              "properties": FOREST}]
    geojson = tmp_path / "area.geojsonl"
    geojson.write_text("".join("\x1e" + json.dumps(f) + "\n" for f in lines))
    pbf = tmp_path / "area.osm.pbf"
    pbf.write_bytes(b"")
    monkeypatch.setattr(osm_source, "prepare_region_pbf", lambda *a, **k: pbf)
    monkeypatch.setattr(osm_source, "export_geojson", lambda *a, **k: geojson)
    monkeypatch.setattr(osm_source, "parse_route_relations", lambda *a, **k: [])
    monkeypatch.setattr(poi_builder, "flush_rows", lambda *a, **k: 0)
    written: dict = {}
    monkeypatch.setattr(thematic, "_tile_part", lambda ndjson, *a: written.update(
        {name: path.read_text() for name, path in ndjson.items() if path.exists()}))

    assert thematic._build_thematic_streaming(box(9.0, 44.0, 11.0, 46.0), tmp_path / "o.pmtiles",
                                              lambda *a: None)
    [label] = [f["properties"] for f in map(json.loads, written["landuse"].splitlines())
               if f["properties"].get("label") == 1]
    assert label["min_zoom"] == 6 and label["label_z"] == landuse_builder.LABEL_Z_MAX


# ── Regions ──────────────────────────────────────────────────────────────────

def test_every_feature_carries_its_parcels_region(regions):
    """The style hides an overlay's copy of a feature by its `region` where
    that region's pack is installed; a polygon, name or edge point without it
    would be drawn twice there."""
    feats = _dissolve((FOREST, _square(10.0, 45.0, 3000)))
    assert _polygons(feats) and _labels(feats) and _edges(feats)
    assert {p.get("region") for _, p, _ in feats} == {"aa"}


def test_an_area_in_two_regions_is_dissolved_apart(regions):
    """The region is decided per parcel, before the dissolve: an area with
    parcels in two regions becomes one feature per region. Dissolved together,
    the union would carry one region, and the other region's half would be
    hidden, or drawn twice, wherever only one pack is installed."""
    feats = _dissolve((FOREST, _square(10.0, 45.0, 3000)), (FOREST, _square(12.0, 45.0, 3000)))
    regions_of = sorted((p["region"], g.centroid.x < 11) for g, p, _ in _polygons(feats))
    assert regions_of == [("aa", True), ("bb", False)]
    assert sorted(p["region"] for _, p, _ in _labels(feats)) == ["aa", "bb"]


def test_a_cut_piece_belongs_to_its_whole_parcels_region(regions):
    """An overlay cuts each parcel to its area's ground before the dissolve. A
    piece whose own point lies in another region than its parcel's must still
    get the parcel's, or the overlay and the pack would disagree about which
    of them draws it."""
    whole = box(9.2, 45.0, 11.3, 45.5)              # mostly in aa
    piece = whole.intersection(box(11, 44, 13, 47))   # the strip in bb
    groups: dict = {}
    landuse_builder.collect_feature(FOREST, piece, groups, whole=whole)
    assert [key[0] for key in groups] == ["aa"]
    assert {p["region"] for _, p, _ in landuse_builder.dissolve_groups(groups)} == {"aa"}


def test_a_parcel_outside_every_region_has_no_region(regions):
    """Outside every region a feature is always drawn from its overlay; it
    must carry no `region` at all (not null, not ""), which the style reads
    as "no pack holds this"."""
    feats = _dissolve((FOREST, _square(20.0, 45.0, 3000)))
    assert feats and all("region" not in p for _, p, _ in feats)


def test_nested_edge_copies_take_the_enclosing_areas_region(regions):
    """A host's name printed along a nested area's edge is the host's: it is
    hidden or shown with the host, so it takes the host's region, not the
    ring's."""
    forest = box(9.6, 45.0, 11.4, 45.6)            # its point is in aa
    wilderness = box(11.1, 45.2, 11.3, 45.4)       # inside it, in bb
    feats = _dissolve((FOREST, forest), (WILDERNESS, wilderness))
    hosts = _edges(feats, host=True)
    assert hosts and all(wilderness.exterior.distance(g) < 1e-6 for g, _, _ in hosts)
    assert {(p["name"], p["region"]) for _, p, _ in hosts} == {("Example Forest", "aa")}
    own = [p for g, p, _ in _edges(feats) if p["name"] == "Example Wilderness"]
    assert own and {p["region"] for p in own} == {"bb"}


def test_a_wilderness_astride_two_forests_names_each_on_its_side(regions):
    """Hosts are matched per edge point: a wilderness split between two forests
    prints each forest's name along its own stretch. Matched as a whole, it
    would find no single host and print neither (the case the per-point
    matching was written for, kept through the indexed rewrite)."""
    north = dict(FOREST, name="North Forest")
    south = dict(FOREST, name="South Forest")
    feats = _dissolve((north, box(9.5, 45.5, 10.5, 46.0)), (south, box(9.5, 45.0, 10.5, 45.5)),
                      (WILDERNESS, box(9.9, 45.3, 10.1, 45.7)))
    hosts = _edges(feats, host=True)
    assert {p["name"] for _, p, _ in hosts} == {"North Forest", "South Forest"}
    for g, p, _ in hosts:
        assert (g.y > 45.5) == (p["name"] == "North Forest") or abs(g.y - 45.5) < 1e-3


# ── The pack's entry point ──────────────────────────────────────────────────

def test_a_pack_holds_only_its_regions_public_land(regions):
    """A pack is built from an extract that reaches past its region; a parcel
    it kept from beyond would be drawn twice, from the pack and from the
    neighbouring region's own source."""
    source = [
        (mapping(_square(10.0, 45.0, 3000)), FOREST),
        (mapping(_square(12.0, 45.0, 3000)), dict(FOREST, name="Bb Forest")),
        (mapping(_square(20.0, 45.0, 3000)), dict(FOREST, name="Far Forest")),
        (mapping(_square(10.0, 46.0, 50)), {"highway": "track", "name": "Example Road"}),
        (mapping(LineString([(9.5, 45.5), (10.5, 45.6)])), dict(FOREST, name="Line")),
        (mapping(Point(10.0, 45.0)), dict(FOREST, name="Node")),
    ]
    feats = landuse_builder.build_landuse_features(iter(source), region="aa")
    assert {p["region"] for _, p, _ in feats} == {"aa"}
    assert {p.get("name") for _, p, _ in feats} == {"Example Forest"}


def test_the_pack_and_the_overlay_draw_a_parcel_the_same_way(regions):
    """The pack runs the overlay's pipeline, not a copy of it: uncut and with
    no region asked for, build_landuse_features gives what collect_feature and
    dissolve_groups give."""
    parcels = [(FOREST, _square(10.0, 45.0, 3000)), (FOREST, box(10.8, 45.0, 10.81, 45.01)),
               (WILDERNESS, box(9.9, 44.9, 10.1, 45.1)), (BLM, _square(12.0, 45.0, 30))]
    via_pack = landuse_builder.build_landuse_features((mapping(g), t) for t, g in parcels)
    via_overlay = _dissolve(*parcels)
    assert [(g.wkt, p, mz) for g, p, mz in via_pack] == [(g.wkt, p, mz) for g, p, mz in via_overlay]


def test_a_clip_cuts_the_parcels_but_not_their_region(regions):
    """Given an area's ground, the entry point cuts as an overlay does, and
    still tags each piece with its whole parcel's region."""
    owned = box(11, 44, 13, 47)

    def clip(g):
        cut = g.intersection(owned)
        return None if cut.is_empty else cut

    feats = landuse_builder.build_landuse_features(
        [(box(9.2, 45.0, 11.3, 45.5), FOREST)], clip=clip)
    assert feats
    assert all(owned.buffer(1e-9).contains(g) for g, _, _ in feats)
    assert {p["region"] for _, p, _ in feats} == {"aa"}
