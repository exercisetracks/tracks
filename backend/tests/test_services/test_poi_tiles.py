# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The map's places as tiles, ranked once on the server."""

import math
import os
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from app.services import machine, poi_tiles

# conftest stubs this for every test, so no test starts a real rebuild; the
# real one, captured at import, before any fixture has run.
_request_rebuild = poi_tiles.request_rebuild


def _place(lng, lat, kind="peak", min_zoom=10, ele=None, name="x"):
    return {"lng": lng, "lat": lat, "rank_ele": ele,
            "properties": {"kind": kind, "min_zoom": min_zoom, "name": name}}


def test_the_highest_peak_around_shows_first():
    """GNIS gives every summit the same grade; height is what tells a range's
    main peak from the knoll beside it."""
    low = _place(-116.000, 47.000, ele=900, name="Knoll")
    high = _place(-116.001, 47.001, ele=2100, name="Big Peak")
    poi_tiles.rank([low, high])
    assert high["properties"]["icon_zoom"] == 10
    assert low["properties"]["icon_zoom"] > high["properties"]["icon_zoom"]


def test_a_more_important_grade_wins_whatever_its_height():
    camp = _place(-116.0, 47.0, kind="camp_site", min_zoom=9, ele=None)
    peak = _place(-116.0005, 47.0005, ele=3000)
    poi_tiles.rank([peak, camp])
    assert camp["properties"]["icon_zoom"] == 9


def test_names_wait_for_their_own_room_and_never_before_z12():
    a = _place(-116.0, 47.0, ele=2000)
    b = _place(-116.0002, 47.0002, ele=1900)
    poi_tiles.rank([a, b])
    assert a["properties"]["label_zoom"] == 12
    assert b["properties"]["label_zoom"] > 12


def test_places_far_apart_both_show_at_their_grade():
    a = _place(-116.0, 47.0)
    b = _place(-110.0, 40.0)
    poi_tiles.rank([a, b])
    assert a["properties"]["icon_zoom"] == b["properties"]["icon_zoom"] == 10


def test_a_place_that_never_fits_is_left_out_of_the_tiles():
    """Hidden at every zoom costs bytes in every tile for nothing -- except the
    kinds drawn whatever their rank, such as springs and lake names."""
    assert poi_tiles._tile_min_zoom({"kind": "stream", "icon_zoom": poi_tiles.NEVER,
                                     "label_zoom": poi_tiles.NEVER}) is None
    assert poi_tiles._tile_min_zoom({"kind": "spring", "icon_zoom": poi_tiles.NEVER,
                                     "label_zoom": poi_tiles.NEVER}) == 10
    assert poi_tiles._tile_min_zoom({"kind": "peak", "icon_zoom": 16, "label_zoom": 15}) == poi_tiles.MAX_ZOOM


class _Threads:
    def __init__(self):
        self.started = []

    def __call__(self, target=None, **kw):
        started = self.started

        class T:
            def start(self):
                started.append(kw.get("name"))
        return T()


def test_a_child_process_leaves_the_rebuild_to_its_parent(monkeypatch):
    """A rebuild asked inside an area's build process ran on a thread that
    died with the process, before its debounce was up: the index grew with
    every area and the map's places never did. Trailheads searchable but
    drawn nowhere is what that looked like."""
    threads = _Threads()
    monkeypatch.setattr(poi_tiles.threading, "Thread", threads)
    monkeypatch.setattr(poi_tiles, "_running", False)
    monkeypatch.setattr(machine, "IS_CHILD", True)
    _request_rebuild()
    assert threads.started == []
    monkeypatch.setattr(machine, "IS_CHILD", False)
    _request_rebuild()
    assert threads.started == ["poi-tiles"]


def _indexed(db, source, at):
    db.execute(text(
        "INSERT INTO poi_search (name, kind, lat, lng, source, created_at) "
        "VALUES ('Invented Trailhead', 'trailhead', 0.5, -140.5, :s, :at)"),
        {"s": source, "at": at})


def _archive(tmp_path, at):
    f = tmp_path / "master_pois.pmtiles"
    f.write_bytes(b"x")
    os.utime(f, (at.timestamp(), at.timestamp()))
    return f


def test_an_archive_older_than_a_place_in_the_index_is_rebuilt(db, tmp_path):
    """A server whose rebuilds were lost (above) is put right at its next
    start, rather than only when another area happens to be added."""
    now = datetime.now(timezone.utc)
    archive = _archive(tmp_path, now - timedelta(days=3))
    _indexed(db, "osm_poi", now - timedelta(days=4))
    assert not poi_tiles._behind_index(db, archive)
    _indexed(db, "osm_poi", now - timedelta(days=1))
    assert poi_tiles._behind_index(db, archive)


def test_towns_put_back_at_every_start_do_not_make_the_archive_stale(db, tmp_path):
    """Natural Earth's towns are deleted and inserted again at each start;
    counting them would rebuild the whole archive on every restart."""
    now = datetime.now(timezone.utc)
    archive = _archive(tmp_path, now - timedelta(days=3))
    _indexed(db, "natural_earth", now)
    assert not poi_tiles._behind_index(db, archive)
    _indexed(db, None, now)
    assert poi_tiles._behind_index(db, archive), "a place with no source still counts"


def _loaded(name, kind, lng, lat, source="osm_poi", detail="", ele=None):
    return {"lng": lng, "lat": lat, "rank_ele": None,
            "properties": {"name": name, "kind": kind, "kind_detail": detail,
                           "ele_ft": ele, "source": source, "min_zoom": 12}}


# About 111 m a thousandth of a degree, at the equator these sit on.
M = 1 / 111320


def test_a_place_in_both_the_basemap_and_the_places_download_is_drawn_once():
    """Every area's basemap repeats the trailheads the OSM download has, a
    few metres off: without this each was two icons and two labels. The copy
    that says more is the one kept."""
    plain = _loaded("Invented Trailhead", "trailhead", -140.5, 0.5, source="pois")
    rich = _loaded("Invented Trailhead", "trailhead", -140.5 + 8 * M, 0.5,
                   detail="trailhead")
    kept = poi_tiles._one_of_each([plain, rich])
    assert kept == [rich]


def test_namesakes_apart_or_of_another_kind_or_unnamed_are_all_kept():
    """Two trailheads of one name at either end of a trail are two places; so
    is a trailhead and the lot named after it; and unnamed springs a few
    metres apart are each a spring."""
    a = _loaded("Invented Trailhead", "trailhead", -140.5, 0.5)
    far = _loaded("Invented Trailhead", "trailhead", -140.5 + 500 * M, 0.5)
    lot = _loaded("Invented Trailhead", "parking", -140.5, 0.5)
    s1 = _loaded("", "spring", -140.4, 0.5)
    s2 = _loaded("", "spring", -140.4 + 3 * M, 0.5)
    assert len(poi_tiles._one_of_each([a, far, lot, s1, s2])) == 5


def test_a_lot_named_for_a_trailhead_is_drawn_as_one():
    """Many trailheads are mapped only as their car park or board; drawn as
    parking, they looked like no trailhead at all."""
    lot = _loaded("Invented Creek Trailhead", "parking", -140.5, 0.5)
    board = _loaded("Invented Ridge Trail Head", "information", -140.3, 0.5, detail="board")
    shop = _loaded("Trailhead Coffee", "cafe", -140.1, 0.5)
    poi_tiles._promote_trailheads([lot, board, shop])
    assert lot["properties"]["kind"] == "trailhead"
    assert board["properties"]["kind"] == "trailhead"
    assert shop["properties"]["kind"] == "cafe"


def test_a_trailheads_own_lot_and_board_do_not_make_more_icons():
    """A tagged trailhead with its lot and board beside it, or an untagged
    one whose lot and board are both named, is one icon."""
    tagged = _loaded("Invented Trailhead", "trailhead", -140.5, 0.5)
    its_lot = _loaded("Invented Trailhead Parking", "parking", -140.5 + 150 * M, 0.5)
    lot = _loaded("Other Invented Trailhead", "parking", -140.3, 0.5)
    its_board = _loaded("Other Invented Trailhead", "information", -140.3 + 40 * M, 0.5)
    poi_tiles._promote_trailheads([tagged, its_lot, its_board, lot])
    assert its_lot["properties"]["kind"] == "parking"
    assert lot["properties"]["kind"] == "trailhead", "the lot, not the board"
    assert its_board["properties"]["kind"] == "information"


def test_twins_are_found_far_from_the_equator_too():
    """Grid cells are narrower in metres the further north, so a twin a cell
    or two east must still be looked for."""
    a = _loaded("Invented Hut", "shelter", 20.0, 78.0)
    b = _loaded("Invented Hut", "shelter", 20.0 + 20 * M / math.cos(math.radians(78)), 78.0)
    assert len(poi_tiles._one_of_each([a, b])) == 1
