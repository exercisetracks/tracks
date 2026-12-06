# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fetching the Census Bureau's address ranges: only for US areas, only the
counties an area touches, from the newest year with both files.

census.gov is never asked: its answers are stood in for here, and the
county outlines are written with invented counties in open ocean.
"""
import json
import time
from datetime import datetime, timezone

import httpx
import pytest

from app.config import settings
from app.services import tiger
from tests.shapefiles import write_zip

OCEAN = (-150.5, 39.5, -149.5, 40.5)
# Around Mount Katahdin, the Appalachian Trail's northern end.
KATAHDIN = (-69.0, 45.85, -68.85, 45.95)


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "map_data_dir", str(tmp_path))
    return tmp_path / "tiger"


@pytest.fixture
def census(monkeypatch):
    """census.gov as a dict of url → bytes (a file) or None (404); every
    request made is recorded."""
    files, asked = {}, []

    def exists(url):
        asked.append(("HEAD", url))
        return any(u == url or u.startswith(url) for u in files if files[u] is not None)

    def download(url, dest, cancel=None):
        asked.append(("GET", url))
        if files.get(url) is None:
            return False
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(files[url])
        return True

    monkeypatch.setattr(tiger, "_exists", exists)
    monkeypatch.setattr(tiger, "_download", download)
    return files, asked


def _outlines(tmp_path, counties):
    """A county outlines zip: counties as {code: (west, south, east, north)}."""
    records = [({"GEOID": code}, [[(w, s), (e, s), (e, n), (w, n), (w, s)]])
               for code, (w, s, e, n) in counties.items()]
    return write_zip(tmp_path / "outlines.zip", [("GEOID", 5)], records, kind=5).read_bytes()


def _year():
    return datetime.now(timezone.utc).year


def test_an_area_in_the_united_states_is_told_from_one_elsewhere():
    assert tiger.touches_the_us(KATAHDIN)
    assert tiger.touches_the_us((175.0, 52.0, 176.0, 53.0)), "the Aleutians, past the antimeridian"
    assert not tiger.touches_the_us(OCEAN)
    assert not tiger.touches_the_us((10.0, 50.0, 11.0, 51.0))


def test_the_newest_year_with_both_files_is_used(store, census):
    """The outlines come out after the ranges: the newest ranges, a year
    ahead of any outlines, are not used, or a county's code could name
    another county."""
    files, _ = census
    year = _year()
    files[tiger._ranges_index_url(year)] = b""
    files[tiger._ranges_index_url(year - 1)] = b""
    files[tiger._outlines_url(year - 1)] = b""
    assert tiger.vintage() == year - 1


def test_the_year_is_asked_again_only_after_a_month(store, census):
    files, asked = census
    year = _year()
    files[tiger._ranges_index_url(year)] = files[tiger._outlines_url(year)] = b""
    assert tiger.vintage() == year
    asked.clear()
    assert tiger.vintage() == year
    assert asked == []
    path = store / "vintage.json"
    path.write_text(json.dumps({"year": year, "checked": time.time() - 31 * 86400}))
    assert tiger.vintage() == year
    assert asked, "asked again"


def test_census_gov_not_answering_keeps_the_year_found_before(store, monkeypatch):
    store.mkdir(parents=True)
    (store / "vintage.json").write_text(json.dumps({"year": 2001, "checked": time.time() - 90 * 86400}))
    monkeypatch.setattr(tiger, "_exists", lambda url: None)
    assert tiger.vintage() == 2001


def test_with_no_year_found_and_census_gov_silent_nothing_is_fetched(store, monkeypatch):
    monkeypatch.setattr(tiger, "_exists", lambda url: None)
    assert tiger.vintage() is None
    assert tiger.county_files(KATAHDIN) is None


def test_a_new_year_removes_what_was_kept_for_the_old(store, census):
    files, _ = census
    year = _year()
    files[tiger._ranges_index_url(year)] = files[tiger._outlines_url(year)] = b""
    (store / str(year - 3)).mkdir(parents=True)
    (store / str(year - 3) / "counties.json").write_text("[]")
    (store / "vintage.json").write_text(json.dumps({"year": year - 3, "checked": 0}))
    assert tiger.vintage() == year
    assert not (store / str(year - 3)).exists()


def test_counties_are_read_once_from_the_outlines_and_kept_as_boxes(store, census, tmp_path):
    files, asked = census
    files[tiger._outlines_url(2001)] = _outlines(tmp_path, {"99001": (-150.4, 39.6, -150.2, 39.8)})
    assert tiger.counties(2001) == [["99001", -150.4, 39.6, -150.2, 39.8]]
    assert not (store / "2001" / "outlines.zip").exists(), "only the boxes are kept"
    asked.clear()
    assert tiger.counties(2001) == [["99001", -150.4, 39.6, -150.2, 39.8]]
    assert asked == []


def test_a_county_code_that_is_not_five_digits_is_never_used(store, census, tmp_path):
    """The code goes into a URL; one that is not a county's code is not let
    near it."""
    files, _ = census
    files[tiger._outlines_url(2001)] = _outlines(tmp_path, {
        "99001": (-150.4, 39.6, -150.2, 39.8), "../x": (-150.4, 39.6, -150.2, 39.8)})
    assert [row[0] for row in tiger.counties(2001)] == ["99001"]


def test_only_the_counties_an_area_touches_are_fetched(store, census, tmp_path):
    """A county just outside the box still counts (the outlines are drawn
    generalised); one well away is never asked for."""
    files, asked = census
    year = _year()
    files[tiger._ranges_index_url(year)] = b""
    files[tiger._outlines_url(year)] = _outlines(tmp_path, {
        "99001": (-150.4, 39.6, -150.2, 39.8),       # inside
        "99002": (-149.495, 39.6, -149.3, 39.8),     # 500 m past the east edge
        "99003": (-140.0, 39.6, -139.8, 39.8),       # far away
        "99004": (-150.2, 40.0, -150.0, 40.2),       # inside, but no ranges published
    })
    for code in ("99001", "99002"):
        files[tiger._ranges_url(year, code)] = b"ranges " + code.encode()
    tiger.vintage()
    tiger.counties(year)
    asked.clear()
    got = tiger.county_files(OCEAN)
    assert [p.name for p in got] == [f"tl_{year}_99001_addrfeat.zip", f"tl_{year}_99002_addrfeat.zip"]
    fetched = [url for method, url in asked if method == "GET"]
    assert fetched == [tiger._ranges_url(year, c) for c in ("99001", "99002", "99004")]
    tiger.discard(got)
    assert not any(p.exists() for p in got)


def test_a_county_that_could_not_be_fetched_leaves_the_area_for_later(store, census, tmp_path, monkeypatch):
    """Stored short of a county, the area would be marked done with a hole
    in it."""
    files, _ = census
    year = _year()
    files[tiger._ranges_index_url(year)] = b""
    files[tiger._outlines_url(year)] = _outlines(tmp_path, {"99001": (-150.4, 39.6, -150.2, 39.8)})
    tiger.vintage()
    tiger.counties(year)

    def broken(url, dest, cancel=None):
        raise RuntimeError("connection reset")
    monkeypatch.setattr(tiger, "_download", broken)
    assert tiger.county_files(OCEAN) is None


def test_a_redirect_off_census_gov_is_refused_before_it_is_followed(store, tmp_path, monkeypatch):
    """The files are trusted for where they come from: a redirect elsewhere
    is not fetched, nor tried again."""
    seen = []

    def answer(request):
        seen.append(request.url.host)
        return httpx.Response(302, headers={"Location": "https://files.example.org/county.zip"})
    real = tiger._client
    monkeypatch.setattr(tiger, "_client", lambda: real(transport=httpx.MockTransport(answer)))
    with pytest.raises(tiger.Refused):
        tiger._download(tiger._ranges_url(2001, "99001"), tmp_path / "c.zip")
    assert seen == ["www2.census.gov"]
    assert not (tmp_path / "c.zip").exists() and not (tmp_path / "c.zip.part").exists()


def test_a_redirect_within_census_gov_is_followed(store, tmp_path, monkeypatch):
    def answer(request):
        if request.url.host == "www2.census.gov":
            return httpx.Response(301, headers={"Location": "https://www.census.gov/county.zip"})
        return httpx.Response(200, content=b"zip")
    real = tiger._client
    monkeypatch.setattr(tiger, "_client", lambda: real(transport=httpx.MockTransport(answer)))
    assert tiger._download(tiger._ranges_url(2001, "99001"), tmp_path / "c.zip") is True
    assert (tmp_path / "c.zip").read_bytes() == b"zip"


def test_a_missing_file_is_told_from_a_failed_fetch(store, tmp_path, monkeypatch):
    real = tiger._client
    monkeypatch.setattr(tiger, "_client", lambda: real(transport=httpx.MockTransport(
        lambda request: httpx.Response(404))))
    assert tiger._download(tiger._ranges_url(2001, "99001"), tmp_path / "c.zip") is False
    monkeypatch.setattr(tiger, "_client", lambda: real(transport=httpx.MockTransport(
        lambda request: httpx.Response(503))))
    with pytest.raises(RuntimeError):
        tiger._download(tiger._ranges_url(2001, "99001"), tmp_path / "c.zip")
