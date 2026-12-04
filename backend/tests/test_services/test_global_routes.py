# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The long-trail overview: a crawl of the whole world through Overpass,
an hour or more, that must survive being cut short and is not made again
for a build that only changes how trails are cut or drawn."""

import json
import os
import time

import pytest

from app.config import settings
from app.services import global_routes
from app.services.overpass_client import spread as real_spread
from app.services.trail_registry import Trail


@pytest.fixture
def crawl(monkeypatch, tmp_path):
    """Two curated trails and two sweep cells, each fetch counted; the
    tiles written as a marker file."""
    monkeypatch.setattr(settings, "map_data_dir", str(tmp_path))
    # One mirror, so the fetches run in order and each is counted once.
    monkeypatch.setattr(global_routes, "OVERPASS_MIRRORS", ["mirror"])
    monkeypatch.setattr(global_routes, "spread",
                        lambda jobs, **kw: real_spread(jobs, delay_s=0, backoff_s=0, **kw))
    monkeypatch.setattr(global_routes, "TRAILS", [Trail("a", "Trail A", "A", (0, 0, 1, 1)),
                                                  Trail("b", "Trail B", "B", (0, 0, 1, 1))])
    monkeypatch.setattr(global_routes, "_split_bbox", lambda bbox, deg: [(0, 0, 1, 1), (1, 0, 2, 1)])
    monkeypatch.setattr(global_routes, "_trail_to_features",
                        lambda t, sections=None: ([("line", t["name"])], [], {"id": t["id"], "name": t["name"]}))
    monkeypatch.setattr(global_routes, "write_route_index", lambda entry: None)
    monkeypatch.setattr(global_routes, "merge_trails", lambda trails, name: dict(trails[0], name=name))
    monkeypatch.setattr(global_routes, "_long_candidates",
                        lambda els: [{"rid": e["id"], "trail": {"id": str(e["id"]), "name": f"r{e['id']}",
                                                                "sections": []}} for e in els])
    calls = {"curated": [], "cells": [], "fail": set()}

    def hierarchy(regex, bbox, run=None):
        calls["curated"].append(regex)
        if regex in calls["fail"]:
            raise RuntimeError("504 Gateway Timeout")
        return [{"id": regex, "name": regex, "sections": []}]

    def routes(cell, networks=None, run=None):
        calls["cells"].append(cell)
        if cell in calls["fail"]:
            raise RuntimeError("504 Gateway Timeout")
        return [{"id": int(cell[0]) + 10}]

    monkeypatch.setattr(global_routes, "fetch_route_hierarchy", hierarchy)
    monkeypatch.setattr(global_routes, "fetch_routes", routes)
    monkeypatch.setattr(global_routes, "_write_tiles",
                        lambda feats, out, lo, hi, report: open(out, "w").write(str(len(feats))))
    return calls


def test_a_build_cut_short_resumes_where_it_stopped(crawl, tmp_path):
    """It began again from the first trail on every restart, and a server
    restarted more often than the crawl takes never got its long trails."""
    def stop_at_second_cell(cell, networks=None, run=None):
        if cell == (1, 0, 2, 1):
            raise SystemExit("restart")
        return [{"id": 10}]
    real = global_routes.fetch_routes
    global_routes.fetch_routes = stop_at_second_cell
    try:
        with pytest.raises(SystemExit):
            global_routes.build_global_routes(str(tmp_path / "out.pmtiles"))
    finally:
        global_routes.fetch_routes = real
    crawl["curated"].clear()
    global_routes.build_global_routes(str(tmp_path / "out.pmtiles"))
    assert crawl["curated"] == [], "both curated trails came back from the first run"
    assert crawl["cells"] == [(1, 0, 2, 1)], "only the cell it stopped at is fetched"
    assert (tmp_path / "out.pmtiles").read_text() == "4"


def test_a_fetch_that_failed_is_tried_again(crawl, tmp_path):
    """A failure kept as a result would leave that trail out of every resumed
    build until the kept steps aged out."""
    crawl["fail"].update({"B", (1, 0, 2, 1)})
    real = global_routes._write_tiles
    global_routes._write_tiles = lambda *a: (_ for _ in ()).throw(SystemExit("restart"))
    try:
        with pytest.raises(SystemExit):
            global_routes.build_global_routes(str(tmp_path / "out.pmtiles"))
    finally:
        global_routes._write_tiles = real
    crawl["fail"].clear()
    crawl["curated"].clear()
    crawl["cells"].clear()
    global_routes.build_global_routes(str(tmp_path / "out.pmtiles"))
    assert crawl["curated"] == ["B"]
    assert crawl["cells"] == [(1, 0, 2, 1)]


def _age_steps(days):
    then = time.time() - days * 86400
    for f in global_routes._steps_dir().iterdir():
        os.utime(f, (then, then))


def test_a_rebuild_cuts_from_what_the_last_build_fetched(crawl, tmp_path):
    """A change in how trails are cut or drawn rebuilt them from an hour's
    crawl of the whole world, to cut the same lines again."""
    global_routes.build_global_routes(str(tmp_path / "out.pmtiles"))
    crawl["curated"].clear()
    crawl["cells"].clear()
    global_routes.build_global_routes(str(tmp_path / "out.pmtiles"))
    assert crawl["curated"] == [] and crawl["cells"] == []
    assert (tmp_path / "out.pmtiles").read_text() == "4"


def test_a_trail_fetched_over_a_month_ago_is_fetched_again(crawl, tmp_path):
    """Kept for ever, a trail would never pick up what OSM's mappers did."""
    global_routes.build_global_routes(str(tmp_path / "out.pmtiles"))
    _age_steps(31)
    crawl["curated"].clear()
    global_routes.build_global_routes(str(tmp_path / "out.pmtiles"))
    assert crawl["curated"] == ["A", "B"]


def test_a_trail_that_cannot_be_fetched_again_keeps_its_last_copy(crawl, tmp_path):
    """With every mirror down, a refresh would have taken the trail off the
    map until the next build."""
    global_routes.build_global_routes(str(tmp_path / "out.pmtiles"))
    _age_steps(31)
    crawl["fail"].add("B")
    global_routes.build_global_routes(str(tmp_path / "out.pmtiles"))
    assert (tmp_path / "out.pmtiles").read_text() == "4"


def test_a_trail_whose_pattern_changed_is_fetched_again(crawl, tmp_path, monkeypatch):
    """Read back under its old pattern, a trail fixed in the registry would
    keep the relations it was fixed to leave out."""
    global_routes.build_global_routes(str(tmp_path / "out.pmtiles"))
    crawl["curated"].clear()
    monkeypatch.setattr(global_routes, "TRAILS", [Trail("a", "Trail A", "A", (0, 0, 1, 1)),
                                                  Trail("b", "Trail B", "B2", (0, 0, 1, 1))])
    global_routes.build_global_routes(str(tmp_path / "out.pmtiles"))
    assert crawl["curated"] == ["B2"]
    assert len(list(global_routes._steps_dir().iterdir())) == 4, "the old pattern's copy is dropped"


def test_a_reset_stops_the_build_at_its_next_step(crawl, tmp_path):
    """A reset could not stop the crawl, so it was refused until the crawl
    ended. And the step in flight is not kept: the reset forgot the kept
    steps, and this one would slip back in after it."""
    stop = []
    real = global_routes.fetch_route_hierarchy

    def first_then_reset(regex, bbox, run=None):
        stop.append(True)
        return real(regex, bbox)
    global_routes.fetch_route_hierarchy = first_then_reset
    try:
        with pytest.raises(global_routes.BuildSuperseded):
            global_routes.build_global_routes(str(tmp_path / "out.pmtiles"), cancelled=lambda: bool(stop))
    finally:
        global_routes.fetch_route_hierarchy = real
    assert crawl["curated"] == ["A"]
    assert not list(global_routes._steps_dir().glob("*"))
    assert not (tmp_path / "out.pmtiles").exists()


@pytest.fixture
def background(monkeypatch, tmp_path):
    """start_global_routes_build with the crawl replaced, and its side
    effects kept off this machine's real map volume."""
    import threading

    from app.services import global_download_tracker as tracker_mod
    from app.services import region_merger, route_profile
    monkeypatch.setattr(settings, "map_data_dir", str(tmp_path))
    monkeypatch.setattr(global_routes, "IN_CHILD", False)
    monkeypatch.setattr(tracker_mod, "_STATE_FILE", tmp_path / ".download_state.json")
    monkeypatch.setattr(region_merger, "write_reload_trigger", lambda: None)
    monkeypatch.setattr(route_profile, "precompute_route_profiles", lambda: None)
    builds, release, finished = [], threading.Event(), threading.Event()

    def build(path, progress_cb=None, cancelled=lambda: False):  # noqa: ARG001
        builds.append(path)
        if len(builds) == 1:
            assert release.wait(5)
            if cancelled():
                raise global_routes.BuildSuperseded()
        open(path, "w").write("tiles")
        finished.set()
        return 1
    monkeypatch.setattr(global_routes, "build_global_routes", build)
    return builds, release, finished


def _wait_until_no_build_runs():
    """Until the build lock is free: the last build has renamed its archive
    into place and started whatever follows it."""
    import os
    import time
    for _ in range(200):
        fd = global_routes._try_lock()
        if fd is not None:
            os.close(fd)
            return
        time.sleep(0.025)
    raise AssertionError("a build never let go of its lock")


def test_a_stopped_build_hands_over_to_a_fresh_one(background):
    """The reset is served by any worker and the build runs in another, still
    holding its lock, so the reset cannot start the next build itself."""
    builds, release, finished = background
    assert global_routes.start_global_routes_build() is True
    global_routes.supersede_global_routes_build(rebuild=True)
    assert global_routes.start_global_routes_build() is False
    release.set()
    assert finished.wait(5)
    _wait_until_no_build_runs()
    assert len(builds) == 2
    assert global_routes.routes_path().read_text() == "tiles"


def test_with_downloads_off_a_stopped_build_is_not_replaced(background):
    builds, release, _ = background
    assert global_routes.start_global_routes_build() is True
    global_routes.supersede_global_routes_build(rebuild=False)
    release.set()
    _wait_until_no_build_runs()
    assert len(builds) == 1
    assert not global_routes.routes_path().exists()


def test_tiles_from_before_a_format_change_are_rebuilt(monkeypatch, tmp_path):
    """Tiles without trail_id drew every famous trail as an anonymous route
    once the clients stopped matching names; an update must rebuild them."""
    monkeypatch.setattr(settings, "map_data_dir", str(tmp_path))
    assert not global_routes.routes_current()
    global_routes.routes_path().write_text("tiles")
    assert not global_routes.routes_current(), "tiles with no format file are from before formats"
    global_routes._format_path().write_text("1")
    assert not global_routes.routes_current()
    global_routes._format_path().write_text(str(global_routes.ROUTES_FORMAT))
    assert global_routes.routes_current()


def test_the_route_index_in_use_is_kept_until_a_build_finishes(monkeypatch, tmp_path):
    """The index was rewritten in place, so a trail opened during an hour's
    build had a new id in an old archive, or no file at all."""
    monkeypatch.setattr(settings, "map_data_dir", str(tmp_path))
    live = global_routes._routes_index_dir()
    live.mkdir(parents=True)
    (live / "old.json").write_text("{}")
    global_routes.write_route_index({"id": "ct", "name": "Colorado Trail"})
    assert (live / "old.json").exists() and not (live / "ct.json").exists()
    global_routes._swap_in_index()
    assert (live / "ct.json").exists() and not (live / "old.json").exists()


def test_a_trails_osm_sections_are_listed_in_the_order_they_run():
    """OSM lists a trail's relations as its mappers added them, and the panel
    put Section 7 between 2 and 3."""
    from app.services.route_hierarchy import osm_sections

    def sec(name, lat0, lat1):
        return {"id": name, "name": name,
                "ways": [{"geometry": [{"lat": lat0, "lon": -150.0}, {"lat": lat1, "lon": -150.0}]}]}
    trail = {"name": "Test Trail", "sections": [sec("Test Trail C", 40.2, 40.3), sec("Test Trail A", 40.0, 40.1),
                                                sec("Test Trail D", 40.4, 40.3), sec("Test Trail B", 40.1, 40.2)]}
    names = [s["name"] for s in osm_sections(trail)]
    assert names in (list("ABCD"), list("DCBA")), names


def test_a_trails_alternates_in_osm_are_listed_after_it():
    """The Grand Enchantment Trail's forty alternatives were listed among
    its sections, in OSM's order."""
    from app.services.route_hierarchy import osm_sections

    def sec(name, lat0, lat1, lng=-150.0):
        return {"id": name, "name": name,
                "ways": [{"geometry": [{"lat": lat0, "lon": lng}, {"lat": lat1, "lon": lng}]}]}
    trail = {"name": "Test Trail", "sections": [
        sec("Test Trail Alternative 3", 40.1, 40.2, -150.05), sec("Test Trail A", 40.0, 40.1),
        sec("Test Trail B", 40.1, 40.2), sec("Test Trail C", 40.2, 40.3)]}
    out = osm_sections(trail)
    assert [s["alternate"] for s in out] == [False, False, False, True]


def test_a_section_whose_line_is_unchanged_keeps_its_elevation_profile(monkeypatch, tmp_path):
    """Every section's profile was sampled again after each build, minutes
    of work for lines that had not moved; a moved line needs a new one."""
    monkeypatch.setattr(settings, "map_data_dir", str(tmp_path))
    (tmp_path / "routes").mkdir()
    line = [[-150.0, 40.0], [-150.1, 40.1]]
    (tmp_path / "routes" / "t.json").write_text(json.dumps({"id": "t", "sections": [
        {"id": "s1", "coords": line, "profile": [1, 2]},
        {"id": "s2", "coords": line, "profile": [3, 4]}]}))
    global_routes.write_route_index({"id": "t", "sections": [
        {"id": "s1", "coords": line}, {"id": "s2", "coords": [[-150.0, 40.0], [-150.2, 40.2]]}]})
    new = json.loads((tmp_path / "routes.building" / "t.json").read_text())
    assert new["sections"][0]["profile"] == [1, 2]
    assert "profile" not in new["sections"][1]
