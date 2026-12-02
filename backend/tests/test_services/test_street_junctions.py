# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Street corners kept per downloaded area: built from the named-roads file
kept beside each extract, replaced inside the area's box, dropped with it.

Coordinates are open ocean, as elsewhere in these tests: the shapes matter,
not the place.
"""
import shutil

import pytest
from shapely.geometry import box

from app.models.streets import StreetJunction
from app.services import street_junctions
from app.services.osm_source import osmium_runner


def _osm(path, nodes, ways):
    """A tiny OSM XML file: nodes {id: (lat, lon)}, ways [(id, highway, name, [refs])]."""
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', '<osm version="0.6" generator="test">']
    for nid, (lat, lon) in nodes.items():
        lines.append(f'<node id="{nid}" version="1" lat="{lat}" lon="{lon}"/>')
    for wid, highway, name, refs in ways:
        lines.append(f'<way id="{wid}" version="1">')
        lines += [f'<nd ref="{r}"/>' for r in refs]
        lines.append(f'<tag k="highway" v="{highway}"/>')
        if name:
            lines.append(f'<tag k="name" v="{name}"/>')
        lines.append('</way>')
    lines.append('</osm>')
    path.write_text("\n".join(lines))
    return path


# Two corners of Maple Street: Broadway inside the box, Elm Street outside it.
NODES = {1: (40.0, -150.0), 2: (40.001, -150.0), 3: (40.0, -150.001),
         4: (40.0, -149.0), 5: (40.001, -149.0), 6: (40.0, -149.001)}
WAYS = [(10, "residential", "Maple Street", [3, 1, 6, 4]),
        (11, "primary", "Broadway", [1, 2]),
        (12, "residential", "Elm Street", [4, 5])]
BOX = (-150.5, 39.5, -149.5, 40.5)


def _corners(db):
    return {j.id: sorted(j.names) for j in db.query(StreetJunction).all()}


def test_only_the_corners_inside_the_area_are_kept(db, tmp_path):
    """An extract is a whole state; the area is a part of it. Corners beyond
    the area would answer searches over ground with no map under them."""
    pbf = _osm(tmp_path / "a.osm", NODES, WAYS)
    assert street_junctions.build_junctions(str(pbf), bbox=BOX) == 1
    assert _corners(db) == {1: ["Broadway", "Maple Street"]}


def test_a_rebuild_replaces_the_corners_in_the_box_and_leaves_the_rest(db, tmp_path):
    """A corner the new data no longer has must go, or a rebuild could only
    ever add; a corner outside the box belongs to another area."""
    db.add(StreetJunction(id=99, lat=40.2, lng=-150.2, names=["Gone Road", "Old Lane"], tokens=["gone", "old"]))
    db.add(StreetJunction(id=98, lat=10.0, lng=-160.0, names=["Far Road", "Away Lane"], tokens=["far", "away"]))
    db.commit()
    pbf = _osm(tmp_path / "a.osm", NODES, WAYS)
    street_junctions.build_junctions(str(pbf), bbox=BOX)
    assert set(_corners(db)) == {1, 98}


def test_a_corner_of_streets_from_two_extracts_is_found(db, tmp_path):
    """An area across a border reads both extracts; each holds one of the two
    streets meeting on the line, and neither alone has the corner."""
    a = _osm(tmp_path / "a.osm", {1: NODES[1], 3: NODES[3]}, [(10, "residential", "Maple Street", [3, 1])])
    b = _osm(tmp_path / "b.osm", {1: NODES[1], 2: NODES[2]}, [(11, "primary", "Broadway", [1, 2])])
    assert street_junctions.build_junctions([str(a), str(b)], bbox=BOX) == 1


def test_removing_an_area_keeps_the_corners_another_area_covers(db):
    """Overlapping areas share ground; the one left still needs its corners."""
    db.add(StreetJunction(id=1, lat=40.0, lng=-150.0, names=["A Street", "B Street"], tokens=["a", "b"]))
    db.add(StreetJunction(id=2, lat=40.0, lng=-149.2, names=["C Street", "D Street"], tokens=["c", "d"]))
    db.commit()
    removed = street_junctions.drop_junctions(box(-150.5, 39.5, -149, 40.5), box(-150.5, 39.5, -149.5, 40.5))
    assert removed == 1
    assert set(_corners(db)) == {1}


def test_an_area_without_its_named_roads_has_no_corners_yet(monkeypatch):
    """None, not 0: the build leaves the area unmarked and tries again later,
    rather than recording an empty index as done."""
    monkeypatch.setattr(osmium_runner, "ensure_roads", lambda bbox, cancel=None: [])
    assert street_junctions.build_for_area(BOX) is None


@pytest.mark.skipif(shutil.which("osmium") is None, reason="needs the osmium tool")
def test_the_named_roads_file_keeps_streets_and_drops_paths(tmp_path):
    """The trail file drops residential roads, which is most of a town's
    corners; the roads file is where they survive."""
    raw = _osm(tmp_path / "x.raw.osm", {**NODES, 7: (40.0, -150.002)},
               [*WAYS, (13, "footway", "Hidden Path", [3, 7])])
    roads = osmium_runner.roads_path(tmp_path / "x.filtered.osm.pbf")
    assert roads.name == "x.roads.osm.pbf"
    osmium_runner._slim_roads(raw, roads)

    import osmium
    names = set()

    class Ways(osmium.SimpleHandler):
        def way(self, w):
            names.add(w.tags.get("name"))

    Ways().apply_file(str(roads))
    assert names == {"Maple Street", "Broadway", "Elm Street"}
