# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fetching OSM data: which extracts, and surviving a dropped connection."""

import contextlib

import pytest

from app.services.osm_source import geofabrik, osmium_runner


def _feature(ident, w, s, e, n):
    return {"properties": {"id": ident, "urls": {"pbf": f"https://x/{ident}.pbf"}},
            "geometry": {"type": "Polygon", "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]}}


@pytest.fixture
def index(monkeypatch):
    feats = [
        _feature("us-west", -125, 31, -102, 49),
        _feature("washington", -125, 45.5, -116.9, 49),
        _feature("idaho", -117.3, 42, -111, 49),
    ]
    monkeypatch.setattr(geofabrik, "_load_index", lambda: feats)


def test_a_box_across_a_state_line_uses_both_states_not_their_region(index):
    """us-west is several times the two states; downloading and reading it for
    a box on the WA/ID line was most of a small area's build (audit F21)."""
    cover = geofabrik.find_cover((-117.6, 46.5, -116.8, 46.8))
    assert sorted(c[0] for c in cover) == ["idaho", "washington"]


def test_a_box_inside_one_state_uses_that_state(index):
    assert [c[0] for c in geofabrik.find_cover((-121, 46, -120, 47))] == ["washington"]


def _outline(ident, *ring):
    return {"properties": {"id": ident, "urls": {"pbf": f"https://x/{ident}.pbf"}},
            "geometry": {"type": "Polygon", "coordinates": [[*ring, ring[0]]]}}


@pytest.fixture
def border_country(monkeypatch):
    """A country whose bounding box reaches far south of its border, as
    Canada's does; the states under that box; and a region holding them
    all, offshore water included."""
    feats = [
        # An L: the north across the top, and a long arm far to the east
        # that brings its bounding box down over the states.
        _outline("country", (-130, 49), (-100, 49), (-100, 40), (-95, 40), (-95, 60), (-130, 60)),
        _feature("north-america", -170, 10, -50, 85),
        _feature("province", -126, 49, -114, 60),
        *[_feature(f"state{i}", w, 42, w + 4, 49) for i, w in enumerate(range(-124, -108, 4))],
    ]
    monkeypatch.setattr(geofabrik, "_load_index", lambda: feats)


def test_the_single_extract_must_hold_the_box_by_its_outline(border_country):
    """By bounding box alone, a country whose box reaches south over the
    states "held" a box mostly over the states, and the area downloaded the
    country and none of the states."""
    assert geofabrik.find_extract((-124, 45, -110, 51))[0] == "north-america"


def test_a_big_area_is_covered_by_many_small_extracts_not_a_continent(border_country):
    """A cover of more than four used to be given up for the one extract
    holding the whole box, which for a box across a border is a country or
    a continent."""
    cover = sorted(c[0] for c in geofabrik.find_cover((-124, 45, -110, 51)))
    # The province holds the north-west; the country, the north-east beyond it.
    assert cover == ["country", "province", "state0", "state1", "state2", "state3"]


def test_a_sliver_of_open_sea_does_not_call_for_a_bigger_extract(border_country):
    """The states' outlines follow the coast; a coastal box's sliver of sea
    beyond them, which only the big regions reach, made the cover look
    incomplete and pulled in the region."""
    cover = sorted(c[0] for c in geofabrik.find_cover((-124.05, 45, -116, 48)))
    assert cover == ["state0", "state1"]


class _Stream:
    """One response of a fake download: serves `body` from the Range asked for,
    and can drop the connection after `fail_after` bytes."""
    def __init__(self, body, headers, fail_after=None):
        start = 0
        rng = headers.get("Range")
        if rng:
            start = int(rng.split("=")[1].rstrip("-"))
        self.status_code = 206 if rng else 200
        self.data = body[start:]
        self.headers = {"content-length": str(len(self.data))}
        self.fail_after = fail_after

    def raise_for_status(self):
        pass

    def iter_bytes(self, n):
        sent = 0
        for i in range(0, len(self.data), 4):
            if self.fail_after is not None and sent >= self.fail_after:
                raise ConnectionError("connection reset")
            yield self.data[i:i + 4]
            sent += 4


def test_a_dropped_download_resumes_where_it_stopped(tmp_path, monkeypatch):
    """Any failure used to throw away everything fetched so far — gigabytes,
    for a large extract — and there was no timeout to notice a stall at all."""
    body = bytes(range(64))
    asked = []

    @contextlib.contextmanager
    def stream(method, url, headers=None, **kw):
        asked.append(headers.get("Range"))
        yield _Stream(body, headers, fail_after=24 if len(asked) == 1 else None)

    monkeypatch.setattr(osmium_runner.httpx, "stream", stream)
    dest = tmp_path / "x.raw.osm.pbf"
    osmium_runner._download_resumable("https://x/x.pbf", dest, "x")
    assert dest.read_bytes() == body
    assert asked == [None, "bytes=24-"]
