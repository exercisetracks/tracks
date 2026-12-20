# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The public-land builder: what an area is, which parcels an area's build
keeps, the zoom each piece is drawn from, and the zoom its name shows from
(docs/public-lands-plan.md).

All geometry here is synthetic. The towns the names are ranked against come
from a synthetic planet basemap, or from none.
"""

import json
import math

import pytest
from shapely.geometry import LineString, Point, Polygon, box, mapping, shape

from app.config import settings
from app.services import landuse_builder, landuse_labels, map_store, osm_source, poi_builder, tippecanoe_writer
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
    return [(g, p, mz) for g, p, mz in feats if g.geom_type in ("Polygon", "MultiPolygon")]


def _lines(feats):
    return [(g, p, mz) for g, p, mz in feats if g.geom_type in ("LineString", "MultiLineString")]


def _labels(feats):
    return [(g, p, mz) for g, p, mz in feats if p.get("label") == 1]


def _first_labels(feats):
    """Each area's ranked name: its first label point, ahead of the ones added
    further in (written after it, and never at an earlier zoom)."""
    first: dict = {}
    for g, p, mz in _labels(feats):
        if p["name"] not in first or p["label_z"] < first[p["name"]][1]["label_z"]:
            first[p["name"]] = (g, p, mz)
    return list(first.values())


def _px_apart(a, b, z):
    """How far apart two points are on screen at zoom `z` (512 px tiles)."""
    wa, wb = landuse_builder._to_world(a), landuse_builder._to_world(b)
    return wa.distance(wb) * 512 * 2 ** z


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


def test_a_field_office_dissolves_into_the_blm_land_around_it():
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


@pytest.mark.parametrize("tags,land_type", [
    ({"boundary": "protected_area", "leisure": "nature_reserve",
      "name": "Example National Recreation Area", "operator": "National Park Service",
      "protection_title": "National Recreation Area"}, "National Recreation Area"),
    ({"boundary": "protected_area", "leisure": "nature_reserve",
      "name": "Example National Preserve", "operator": "National Park Service"},
     "National Preserve"),
    ({"boundary": "protected_area", "name": "Example Ranch",
      "operator": "National Park Service"}, "National Park Service land"),
])
def test_every_park_service_unit_is_a_park_drawn_from_z4(tags, land_type):
    """A national recreation area or preserve is the Park Service's as much
    as a national park is. Tagged as a nature reserve or a bare protected
    area, they were filed as reserves (from z7) or protected areas (from z8),
    and a recreation area the size of a county came in long after the
    national forests around it."""
    assert landuse_builder.classify_landuse(tags) == ("park", land_type, "public", 4)


def test_a_wilderness_the_park_service_runs_is_still_a_wilderness():
    """The Park Service rule comes after the wilderness one, so a park's
    wilderness keeps its own colour inside the park."""
    tags = {"boundary": "protected_area", "name": "Example Wilderness",
            "operator": "National Park Service", "protection_title": "Wilderness Area"}
    assert landuse_builder.classify_landuse(tags)[0] == "wilderness"


@pytest.mark.parametrize("name", ["Example State Park", "Example State Beach"])
def test_a_state_park_tagged_as_a_national_park_is_state_land(name):
    """OSM tags some state parks boundary=national_park, and they were drawn
    and named in the click panel as National Parks."""
    got = landuse_builder.classify_landuse({"boundary": "national_park", "name": name})
    assert got[:2] == ("state", "State public land")


@pytest.mark.parametrize("tags", [
    {"boundary": "aboriginal_lands", "name": "Example Reservation"},
    {"landuse": "military"},
])
def test_tribal_and_military_land_keep_their_later_floor(tags):
    """The overview is about land open to the public; these categories are
    not that."""
    assert landuse_builder.classify_landuse(tags)[3] == 7


@pytest.mark.parametrize("tags", [
    {"leisure": "nature_reserve", "name": "Example Preserve"},
    {"leisure": "nature_reserve", "name": "Example Preserve", "ownership": "private"},
])
@pytest.mark.parametrize("km2,zoom", [(5000, 7), (40, 8), (5, 9), (2, 10), (0.1, 11)])
def test_nature_reserves_are_graded_from_z7(tags, km2, zoom):
    """The maintainer asked for nature reserves sooner: from z9 they came in
    long after the forests around them. A large one now shows from z7, and the
    area grade still keeps the smaller ones back, since "nature reserve" tags
    anything down to a pocket park."""
    [(_, props, mz)] = _polygons(_dissolve((tags, _square(10.0, 40.0, km2))))
    assert props["min_zoom"] == mz == zoom


# ── Zooms ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("km2,zoom", [
    (landuse_builder.GRADE_Z4_KM2_AT_40N * 1.1, 4),
    (landuse_builder.GRADE_Z4_KM2_AT_40N * 0.9, 5),
    (landuse_builder.GRADE_Z5_KM2_AT_40N * 1.1, 5),
    (landuse_builder.GRADE_Z5_KM2_AT_40N * 0.9, 6),
])
def test_grades_4_and_5_are_given_by_size_at_40_north(km2, zoom):
    """The two overview grades: a part of at least GRADE_Z4_KM2_AT_40N (at
    40° N) is drawn from z4, one of GRADE_Z5_KM2_AT_40N from z5, and anything
    smaller from z6 on, as before."""
    [(_, props, mz)] = _polygons(_dissolve((FOREST, _square(10.0, 40.0, km2))))
    assert props["min_zoom"] == mz == zoom


def test_each_part_of_an_area_is_graded_by_its_own_size():
    """Graded by the whole area, a forest's detached scrap took the forest's
    zoom and was drawn as a speck at overview; each part now has its own."""
    feats = _dissolve((FOREST, _square(10.0, 45.0, 3000)), (FOREST, box(10.8, 45.0, 10.81, 45.01)))
    polygons = sorted(_polygons(feats), key=lambda f: f[2])
    assert [(p["min_zoom"], mz) for _, p, mz in polygons] == [(4, 4), (10, 10)]
    assert polygons[0][0].area > polygons[1][0].area


def test_parts_of_one_grade_are_drawn_as_one_feature():
    """Parts are regrouped by grade, so a forest of a dozen big blocks is still
    one wash and one outline, not a dozen features in every tile."""
    feats = _dissolve((FOREST, _square(9.5, 45.0, 3000)), (FOREST, _square(10.5, 45.0, 3000)))
    [(geom, props, mz)] = _polygons(feats)
    assert geom.geom_type == "MultiPolygon" and len(geom.geoms) == 2
    assert props["min_zoom"] == mz == 4


def test_the_centre_label_sits_in_the_largest_part_and_takes_its_zoom():
    """The name belongs to the part it is printed in: taking the area's best
    grade, it would float over empty ground before its part is drawn."""
    big, scrap = _square(10.0, 45.0, 500), box(10.8, 45.0, 10.81, 45.01)
    [(point, props, mz)] = _first_labels(_dissolve((FOREST, big), (FOREST, scrap)))
    assert big.contains(point)
    assert props["min_zoom"] == 5
    # With nothing beside it, the name shows from its part's grade; the
    # point is written at its label_z.
    assert props["label_z"] == mz == 5


def test_edge_points_are_only_in_the_tiles_that_draw_them():
    """Boundary labels are drawn from z12.5 only, on the web and the phone; a
    forest's ring is sampled every 3.6 km, so from its own grade on its edge
    points were most of each tile's weight and drew nothing until z12."""
    feats = _dissolve((FOREST, _square(10.0, 45.0, 3000)), (WILDERNESS, _square(10.0, 45.0, 50)))
    own, hosts = _edges(feats), _edges(feats, host=True)
    assert own and hosts
    # Each still carries its part's grade; only its tile minzoom moves.
    assert {p["min_zoom"] for _, p, _ in own} == {4, 8}
    tile_zooms = {tippecanoe_writer.overlay_min_zoom("landuse", mz, 12) for _, _, mz in own + hosts}
    assert tile_zooms == {landuse_builder._EDGE_MIN_ZOOM} == {12}


@pytest.mark.parametrize("km2,zoom", [(150, 6), (30, 8), (5, 9), (1, 10), (0.2, 11)])
def test_small_parcels_wait_until_they_are_a_mark_worth_reading(km2, zoom):
    """At z7 a 4 km² parcel was a 3 px fleck, and a region's small state and
    BLM pieces came in as confetti over the forests around them."""
    [(_, props, mz)] = _polygons(_dissolve((FOREST, _square(10.0, 40.0, km2))))
    assert props["min_zoom"] == mz == zoom


# ── Edges ────────────────────────────────────────────────────────────────────

def _seams(feats):
    return [f for f in _lines(feats) if f[1].get("seam")]


def _hard(feats):
    return [f for f in _lines(feats) if not f[1].get("seam")]


def test_two_forests_side_by_side_draw_their_edge_once_and_a_soft_seam_between():
    """Each area's own outline drew every seam at full strength, and zoomed
    out the seams were most of the ink on the map; then the seam went
    altogether, and two wildernesses side by side read as one, their names
    either side of a border that was not drawn. The edge is drawn where the
    kind of land changes, and the border between the two as a seam."""
    west = dict(FOREST, name="Example West Forest")
    east = dict(FOREST, name="Example East Forest")
    feats = _dissolve((west, box(10.0, 45.0, 10.5, 45.5)), (east, box(10.5, 45.0, 11.0, 45.5)))
    [(line, props, _)] = _hard(feats)
    assert props["cat"] == "forest" and props["edge"] == 1
    # The outer ring of both together, 1 + 0.5 + 1 + 0.5 degrees: not the shared side.
    assert line.length == pytest.approx(3.0, rel=1e-6)
    [(seam, props, _)] = _seams(feats)
    assert props["cat"] == "forest"
    # The shared side once, give or take the ends where it meets the edge.
    assert seam.length == pytest.approx(0.5, abs=0.01)
    assert seam.distance(LineString([(10.5, 45.0), (10.5, 45.5)])) < 1e-9
    assert all(abs(x - 10.5) < 0.01 for x, _ in getattr(seam, "coords", []))


def test_an_area_split_by_its_mappers_has_no_seam():
    """Two parcels of one forest are one area: a line between them would say
    nothing."""
    feats = _dissolve((FOREST, box(10.0, 45.0, 10.5, 45.5)), (FOREST, box(10.5, 45.0, 11.0, 45.5)))
    assert _seams(feats) == []


def test_an_area_inside_another_of_its_kind_is_ringed_by_a_seam():
    """The outer area's edge never comes near the inner one's, so the seam is
    the inner one's own edge, from the zoom both are drawn at."""
    inner = dict(FOREST, name="Example Inner Forest")
    feats = _dissolve((FOREST, _square(10.0, 45.0, 3000)), (inner, _square(10.0, 45.0, 1)))
    [(seam, props, mz)] = _seams(feats)
    assert seam.length == pytest.approx(_square(10.0, 45.0, 1).length, rel=0.05)
    assert props["min_zoom"] == mz == 10


def test_a_wilderness_inside_a_forest_keeps_its_own_edge():
    """A wilderness is another kind of land, and where it ends is worth a line."""
    feats = _dissolve((FOREST, _square(10.0, 45.0, 3000)), (WILDERNESS, _square(10.0, 45.0, 500)))
    assert sorted(p["cat"] for _, p, _ in _lines(feats)) == ["forest", "wilderness"]


def test_an_inholding_is_edged_only_once_it_is_big_enough_to_read():
    """A forest's private inholdings are holes in it; edged from the forest's
    own grade, they made its outline into lace at overview."""
    forest = _square(10.0, 45.0, 3000).difference(_square(10.0, 45.0, 1))
    lines = sorted(_lines(_dissolve((FOREST, forest))), key=lambda f: f[2])
    assert [mz for _, _, mz in lines] == [4, 10]
    assert lines[1][0].length < lines[0][0].length


# ── Where names are printed ──────────────────────────────────────────────────

def _ring(km2_outer=2000, km2_hole=1200):
    return _square(10.0, 45.0, km2_outer).difference(_square(10.0, 45.0, km2_hole))


def test_a_ring_shaped_forest_is_named_on_its_ring_not_in_its_hole():
    """A forest around a valley of private land has its middle in the valley;
    every one of its names has to be printed on the forest itself."""
    ring = _ring()
    labels = _labels(_dissolve((FOREST, ring)))
    assert labels and all(ring.contains(g) for g, _, _ in labels)


def test_the_name_sits_where_the_area_is_widest():
    """A forest of a broad block and a long thin arm: a point merely inside it
    can land in the arm, where the name spills over both edges. The name goes
    where it has the most room, deep in the block."""
    block = _square(10.0, 45.0, 400)
    arm = box(block.bounds[2], 44.99, block.bounds[2] + 0.8, 45.01)
    forest = block.union(arm)
    [(point, _, _)] = _first_labels(_dissolve((FOREST, forest)))
    room = forest.exterior.distance(point)
    assert block.contains(point) and room > 0.9 * block.exterior.distance(block.centroid)


def test_a_big_areas_names_stay_a_screen_apart_at_every_zoom():
    """Zoomed in on a big forest, a name shows wherever the first is off
    screen, but never two of one area's names on one desktop screen: from
    halfway through its fade-in, every name is LABEL_SPACING_PX from the rest."""
    labels = _labels(_dissolve((FOREST, _square(10.0, 45.0, 5000))))
    assert len(labels) > 4
    for z in range(landuse_builder.LABEL_Z_MIN, landuse_builder.LABEL_Z_MAX + 1):
        shown = [g for g, p, _ in labels if p["label_z"] <= z]
        for i, a in enumerate(shown):
            for b in shown[i + 1:]:
                assert _px_apart(a, b, z - 0.5) >= landuse_builder.LABEL_SPACING_PX - 1e-6


def test_an_added_name_is_printed_only_where_it_fits_inside():
    """A name is added at a point only from the zoom where that point is
    LABEL_CLEAR_PX inside the area, so the ring's names wait for the zoom where
    the ring is wide enough on screen to hold them."""
    ring = _ring()
    first, *more = sorted(_labels(_dissolve((FOREST, ring))), key=lambda l: l[1]["label_z"])
    assert more
    for g, p, mz in more:
        clear = landuse_builder._to_world(ring).exterior.distance(landuse_builder._to_world(g))
        clear = min(clear, *(landuse_builder._to_world(Polygon(h)).exterior.distance(landuse_builder._to_world(g))
                             for h in ring.interiors))
        assert clear * 512 * 2 ** p["label_z"] >= landuse_builder.LABEL_CLEAR_PX
        assert p["label_z"] == mz >= first[1]["label_z"]


def test_every_install_prints_an_areas_names_in_the_same_places():
    """The names are baked into the master each server builds from its own
    areas: one install with a forest and another with that forest and more
    land elsewhere must print the forest's names at the same points and zooms,
    or the map would differ from one install to the next."""
    forest = (FOREST, _square(10.0, 45.0, 3000))
    elsewhere = (dict(FOREST, name="Other Forest"), _square(14.0, 47.0, 3000))

    def names(feats):
        return sorted((round(g.x, 9), round(g.y, 9), p["label_z"])
                      for g, p, _ in _labels(feats) if p["name"] == "Example Forest")

    assert names(_dissolve(forest)) == names(_dissolve(elsewhere, forest)) != []



def test_a_forests_names_keep_clear_of_the_wilderness_inside_it():
    """A forest's ground takes in the wilderness within it, and its added
    names were printed hard against the wilderness's own, two names touching.
    Every added name keeps LABEL_APART_PX from the other area's names showing
    at its zoom."""
    feats = _dissolve((FOREST, _square(10.0, 45.0, 5000)), (WILDERNESS, _square(10.1, 45.05, 800)))
    labels = _labels(feats)
    firsts = {id(g) for g, _, _ in _first_labels(feats)}
    names = {p["name"] for _, p, _ in labels}
    assert names == {"Example Forest", "Example Wilderness"}
    for g, p, _ in labels:
        if id(g) in firsts:
            continue
        for og, op, _ in labels:
            if op["name"] != p["name"] and op["label_z"] <= p["label_z"]:
                assert _px_apart(g, og, p["label_z"]) >= landuse_builder.LABEL_APART_PX - 1e-6

def test_a_small_area_keeps_its_one_name():
    """An area that fits on a screen at its name's own zoom needs no other."""
    assert len(_labels(_dissolve((FOREST, _square(10.0, 45.0, 20))))) == 1


# ── Names ────────────────────────────────────────────────────────────────────

def test_a_name_beside_a_town_waits_for_room_beside_the_town_name(map_data):
    """The towns are what the ranking keeps public-land names off; a town lost
    on the way into a build lets the name take the town's spot. Here the town
    sits on the forest's label point, so the name never finds room and lands
    on the last zoom."""
    forest = [(mapping(_square(10.0, 45.0, 100)), FOREST)]   # grade 6: the city (z5) is up
    [(_, props, _)] = _first_labels(landuse_builder.build_landuse_features(forest))
    assert props["min_zoom"] == props["label_z"] == 6
    write_planet(map_data / landuse_labels.PLANET_BASEMAP, [(10.0, 45.0, CITY)], zooms=range(4, 11))
    [(_, props, mz)] = _first_labels(landuse_builder.build_landuse_features(forest))
    assert props["min_zoom"] == 6 and props["label_z"] == mz == landuse_builder.LABEL_Z_MAX


def test_names_are_ranked_against_every_other_area_of_the_build():
    """Two forests' names 12 km apart cannot both show at z6. Ranked area by
    area, each would win its own grade's zoom and the two would print over
    each other; ranked together, the larger area's name shows first."""
    feats = _dissolve((dict(FOREST, name="Big Forest"), _square(10.0, 45.0, 120)),
                      (dict(FOREST, name="Small Forest"), _square(10.15, 45.0, 100)))
    zooms = {p["name"]: p["label_z"] for _, p, _ in _first_labels(feats)}
    assert {p["min_zoom"] for _, p, _ in _first_labels(feats)} == {6}
    assert zooms["Big Forest"] == 6 and zooms["Small Forest"] > 6


def test_the_towns_are_read_around_the_named_areas_on_each_side_of_the_antimeridian(monkeypatch):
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
    assert landuse_builder.label_towns({k: v for k, v in groups.items() if not k[3]}) == []
    assert asked == []


def _stream(tmp_path, monkeypatch, features, owned):
    """Run an area's streaming overlay build over `features` (GeoJSON Feature
    dicts, as `osmium export -u type_id` writes them) for the `owned` ground.
    Returns the layers it would have tiled, and its parcel file's features."""
    from app.routes.regions import thematic

    geojson = tmp_path / "area.geojsonl"
    geojson.write_text("".join("\x1e" + json.dumps(f) + "\n" for f in features))
    pbf = tmp_path / "area.osm.pbf"
    pbf.write_bytes(b"")
    monkeypatch.setattr(osm_source, "prepare_region_pbf", lambda *a, **k: pbf)
    monkeypatch.setattr(osm_source, "export_geojson", lambda *a, **k: geojson)
    monkeypatch.setattr(osm_source, "parse_route_relations", lambda *a, **k: [])
    monkeypatch.setattr(poi_builder, "flush_rows", lambda *a, **k: 0)
    written: dict = {}
    monkeypatch.setattr(thematic, "_tile_part", lambda ndjson, *a: written.update(
        {name: path.read_text() for name, path in ndjson.items() if path.exists()}))
    part = tmp_path / "overlay.pmtiles"
    assert thematic.build_overlay_part(owned, part)
    parcels = map_store.parcels_path(part)
    return written, [json.loads(line) for line in parcels.read_text().splitlines()]


def test_a_parcel_crossing_the_areas_edge_is_kept_whole(tmp_path, monkeypatch):
    """A small area inside a national forest must still show the forest. Cut
    to the area's ground, the forest drew a hole the shape of everything
    around the area; kept whole, by its OSM id, the master draws all of it
    and no other area draws it twice."""
    forest = _square(10.0, 45.0, 3000)                      # reaches far past the area
    inside = box(9.95, 44.95, 9.97, 44.97)                  # wholly inside the area
    elsewhere = _square(12.0, 45.0, 100)                    # nowhere near it
    features = [
        {"type": "Feature", "id": "a41", "geometry": mapping(forest), "properties": FOREST},
        {"type": "Feature", "id": "a20", "geometry": mapping(inside), "properties": BLM},
        {"type": "Feature", "id": "a22", "geometry": mapping(elsewhere), "properties": FOREST},
        {"type": "Feature", "id": "w30", "geometry": mapping(LineString([(9.9, 44.9), (10.0, 45.0)])),
         "properties": dict(FOREST, highway="track")},
    ]
    written, parcels = _stream(tmp_path, monkeypatch, features, box(9.9, 44.9, 10.0, 45.0))
    by_id = {p["id"]: p for p in parcels}
    assert set(by_id) == {"r20", "w10"}
    assert shape(by_id["r20"]["geometry"]).equals(forest)
    assert by_id["r20"]["properties"] == FOREST
    assert "landuse" not in written, "the overlay no longer draws public land"


def test_an_area_with_no_public_land_still_writes_its_parcel_file(tmp_path, monkeypatch):
    """Present and empty says the ground has none, so a rebuild that finds
    none replaces what an older build kept, rather than leaving it drawn."""
    _, parcels = _stream(tmp_path, monkeypatch, [], box(9.9, 44.9, 10.0, 45.0))
    assert parcels == []


@pytest.mark.parametrize("fid,pid", [
    ("a20", "w10"), ("a41", "r20"), ("w7", "w7"), ("r3", "r3"),
    ("n5", None), ("a", None), ("ax1", None), (None, None), (17, None),
])
def test_a_parcels_id_is_its_osm_objects(fid, pid):
    """osmium numbers an area by its source object, 2 x id for a way and
    2 x id + 1 for a relation; two areas' exports must name one parcel alike,
    or the master draws it twice."""
    assert landuse_builder.parcel_id(fid) == pid


# ── The master's entry point ────────────────────────────────────────────────

def test_the_master_draws_parcels_as_the_dissolve_does():
    """build_landuse_features is collect_feature and dissolve_groups over
    whole parcels, nothing else: lines and nodes with the same tags, and
    elements that are not public land, are left out."""
    parcels = [(FOREST, _square(10.0, 45.0, 3000)), (FOREST, box(10.8, 45.0, 10.81, 45.01)),
               (WILDERNESS, box(9.9, 44.9, 10.1, 45.1)), (BLM, _square(12.0, 45.0, 30))]
    noise = [(mapping(LineString([(9.5, 45.5), (10.5, 45.6)])), dict(FOREST, name="Line")),
             (mapping(Point(10.0, 45.0)), dict(FOREST, name="Node")),
             (mapping(_square(10.0, 46.0, 50)), {"highway": "track", "name": "Example Road"})]
    via_master = landuse_builder.build_landuse_features(
        [(mapping(g), t) for t, g in parcels] + noise)
    via_dissolve = _dissolve(*parcels)
    assert [(g.wkt, p, mz) for g, p, mz in via_master] == [(g.wkt, p, mz) for g, p, mz in via_dissolve]
    assert not any("region" in p for _, p, _ in via_master)


def test_nothing_beyond_the_box_is_read(tmp_path, monkeypatch):
    """A server short of memory reads its OSM extracts whole, most of a
    state or more: the places of all of it were indexed for ground no area
    holds, and every feature in it was classified for nothing."""
    from app.services import poi_builder as pois
    seen = []
    real = pois.collect_feature
    monkeypatch.setattr(pois, "collect_feature", lambda tags, geom, rows: seen.append(geom.bounds) or real(tags, geom, rows))
    near = Point(9.95, 44.95)
    far = Point(14.0, 47.0)
    features = [{"type": "Feature", "id": f"n{i}", "geometry": mapping(p), "properties": {"amenity": "shelter"}}
                for i, p in enumerate((near, far))]
    _stream(tmp_path, monkeypatch, features, box(9.9, 44.9, 10.0, 45.0))
    assert seen == [near.bounds]
