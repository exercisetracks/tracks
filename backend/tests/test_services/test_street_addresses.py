# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""House numbers kept per downloaded area: read from the addresses file
beside each extract, replaced inside the area's box, dropped with it.

Coordinates are open ocean, as elsewhere in these tests.
"""
import shutil

import pytest
from shapely.geometry import box

from app.models.streets import StreetAddress
from app.services import street_addresses
from app.services.osm_source import osmium_runner

BOX = (-150.5, 39.5, -149.5, 40.5)


def _osm(path, nodes, ways=()):
    """OSM XML: nodes {id: (lat, lon, tags)}, ways [(id, [refs], tags)]."""
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', '<osm version="0.6" generator="test">']
    for nid, (lat, lon, tags) in nodes.items():
        lines.append(f'<node id="{nid}" version="1" lat="{lat}" lon="{lon}">')
        lines += [f'<tag k="{k}" v="{v}"/>' for k, v in tags.items()]
        lines.append('</node>')
    for wid, refs, tags in ways:
        lines.append(f'<way id="{wid}" version="1">')
        lines += [f'<nd ref="{r}"/>' for r in refs]
        lines += [f'<tag k="{k}" v="{v}"/>' for k, v in tags.items()]
        lines.append('</way>')
    lines.append('</osm>')
    path.write_text("\n".join(lines))
    return path


def _house(number, street="Maple Street", **more):
    return {"addr:housenumber": number, "addr:street": street, **more}


def _rows(db):
    return {(a.number, a.street): (round(a.lat, 4), round(a.lng, 4))
            for a in db.query(StreetAddress).all()}


def test_houses_and_buildings_are_both_addresses(db, tmp_path):
    """A house can be mapped as a point or as its building's outline; the
    outline is placed at its middle."""
    pbf = _osm(tmp_path / "a.osm", {
        1: (40.0, -150.0, _house("12", **{"addr:city": "Fairview"})),
        2: (40.01, -150.01, {}), 3: (40.01, -150.0, {}), 4: (40.02, -150.0, {}), 5: (40.02, -150.01, {}),
    }, [(10, [2, 3, 4, 5, 2], {"building": "house", **_house("14")})])

    assert street_addresses.build_addresses([str(pbf)], BOX) == 2
    assert _rows(db) == {("12", "Maple Street"): (40.0, -150.0),
                         ("14", "Maple Street"): (40.015, -150.005)}
    row = db.query(StreetAddress).filter_by(number="12").one()
    assert row.city == "Fairview" and row.tokens == ["maple"] and row.number_value == 12


def test_only_the_houses_inside_the_area_are_kept(db, tmp_path):
    pbf = _osm(tmp_path / "a.osm", {1: (40.0, -150.0, _house("12")),
                                    2: (40.0, -140.0, _house("14"))})
    street_addresses.build_addresses([str(pbf)], BOX)
    assert list(_rows(db)) == [("12", "Maple Street")]


def test_a_rural_address_names_its_place_instead_of_a_street(db, tmp_path):
    pbf = _osm(tmp_path / "a.osm", {1: (40.0, -150.0, {"addr:housenumber": "3",
                                                       "addr:place": "Willow Hollow"})})
    street_addresses.build_addresses([str(pbf)], BOX)
    assert list(_rows(db)) == [("3", "Willow Hollow")]


def test_a_rebuild_replaces_the_houses_in_the_box_and_leaves_the_rest(db, tmp_path):
    db.add(StreetAddress(id=998, number="1", street="Gone Road", tokens=["gone"], lat=40.2, lng=-150.2))
    db.add(StreetAddress(id=996, number="2", street="Far Road", tokens=["far"], lat=10.0, lng=10.0))
    db.flush()
    pbf = _osm(tmp_path / "a.osm", {1: (40.0, -150.0, _house("12"))})
    street_addresses.build_addresses([str(pbf)], BOX)
    street_addresses.build_addresses([str(pbf)], BOX)
    assert sorted(_rows(db)) == [("12", "Maple Street"), ("2", "Far Road")]


def test_removing_an_area_keeps_the_houses_another_area_covers(db):
    db.add(StreetAddress(id=2, number="1", street="A Road", tokens=["a"], lat=40.0, lng=-150.0))
    db.add(StreetAddress(id=4, number="2", street="B Road", tokens=["b"], lat=40.0, lng=-149.6))
    db.flush()
    gone = street_addresses.drop_addresses(box(*BOX), box(-149.7, 39.5, -149.5, 40.5))
    assert gone == 1
    assert list(_rows(db)) == [("2", "B Road")]


def test_an_area_without_its_addresses_file_has_none_yet(monkeypatch):
    """None, not 0, so the area is tried again rather than marked done."""
    monkeypatch.setattr(osmium_runner, "ensure_addresses", lambda bbox, cancel=None: [])
    assert street_addresses.build_for_area(BOX) is None


@pytest.mark.skipif(shutil.which("osmium") is None, reason="needs the osmium tool")
def test_the_addresses_file_keeps_numbered_houses_with_their_outlines(tmp_path):
    raw = _osm(tmp_path / "x.raw.osm", {
        1: (40.0, -150.0, _house("12")), 2: (40.0, -150.001, {"amenity": "bench"}),
        3: (40.01, -150.01, {}), 4: (40.01, -150.0, {}), 5: (40.02, -150.0, {}),
    }, [(10, [3, 4, 5, 3], _house("14")), (11, [2, 3], {"highway": "footway"})])
    out = osmium_runner.addresses_path(tmp_path / "x.filtered.osm.pbf")
    assert out.name == "x.addresses.osm.pbf"
    osmium_runner._slim_addresses(raw, out)

    import osmium
    seen = set()

    class Read(osmium.SimpleHandler):
        def node(self, n):
            seen.add(("n", n.id))

        def way(self, w):
            seen.add(("w", w.id))

    Read().apply_file(str(out))
    assert seen == {("n", 1), ("n", 3), ("n", 4), ("n", 5), ("w", 10)}
