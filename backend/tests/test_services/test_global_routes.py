# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The long-trail overview: a crawl of the whole world through Overpass,
an hour or more, that must survive being cut short."""

import pytest

from app.config import settings
from app.services import global_routes


@pytest.fixture
def crawl(monkeypatch, tmp_path):
    """Two curated trails and two sweep cells, each fetch counted; the
    tiles written as a marker file."""
    monkeypatch.setattr(settings, "map_data_dir", str(tmp_path))
    monkeypatch.setattr(global_routes, "POLITE_DELAY_S", 0)
    monkeypatch.setattr(global_routes, "CURATED_TRAILS", [("Trail A", "A", (0, 0, 1, 1)),
                                                          ("Trail B", "B", (0, 0, 1, 1))])
    monkeypatch.setattr(global_routes, "_split_bbox", lambda bbox, deg: [(0, 0, 1, 1), (1, 0, 2, 1)])
    monkeypatch.setattr(global_routes, "_trail_to_features",
                        lambda t: ([("line", t["name"])], [], {"id": t["id"], "name": t["name"]}))
    monkeypatch.setattr(global_routes, "write_route_index", lambda entry: None)
    monkeypatch.setattr(global_routes, "merge_trails", lambda trails, name: dict(trails[0], name=name))
    monkeypatch.setattr(global_routes, "_long_candidates",
                        lambda els: [{"rid": e["id"], "trail": {"id": str(e["id"]), "name": f"r{e['id']}",
                                                                "sections": []}} for e in els])
    calls = {"curated": [], "cells": [], "fail": set()}

    def hierarchy(regex, bbox):
        calls["curated"].append(regex)
        if regex in calls["fail"]:
            raise RuntimeError("504 Gateway Timeout")
        return [{"id": regex, "name": regex, "sections": []}]

    def routes(cell, networks=None):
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
    def stop_at_second_cell(cell, networks=None):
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


def test_a_finished_build_starts_the_next_one_afresh(crawl, tmp_path):
    """Kept steps are for a build cut short; the next full build must fetch
    the trails as they are now."""
    global_routes.build_global_routes(str(tmp_path / "out.pmtiles"))
    crawl["curated"].clear()
    global_routes.build_global_routes(str(tmp_path / "out.pmtiles"))
    assert crawl["curated"] == ["A", "B"]
