# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Finding a place by a name typed the way people type it: half done, with
a slip, without its accents, with a word too many.

Each search here runs after search_words.refresh, as the map build queue runs
it after an area's places are indexed: corrections come from that list.
Coordinates are open ocean, as elsewhere in these tests.
"""
import pytest

from app.models.poi_search import PoiSearch
from app.models.streets import StreetAddress
from app.models.poi_search import SearchWord
from app.routes.poi import name_search
from app.services import search_words


@pytest.fixture
def headers(client):
    resp = client.post("/auth/setup", json={
        "username": "admin", "name": "Admin", "password": "testpass123",
        "enable_garmin_sync": False,
    })
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


_ids = iter(range(1, 100_000))


def _poi(db, name, lat=40.0, lng=-150.25, kind="peak", min_zoom=12, state=None):
    db.add(PoiSearch(id=next(_ids), name=name, kind=kind, lat=lat, lng=lng, min_zoom=min_zoom, state=state))
    db.flush()


def _features(client, headers, db, q, bbox="-150.35,39.95,-150.15,40.10"):
    search_words.refresh(db)
    resp = client.get("/maps/poi/search", params={"q": q, "bbox": bbox}, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()["features"]


def _search(client, headers, db, q, **kw):
    return [f["text"] for f in _features(client, headers, db, q, **kw)]


@pytest.fixture
def peaks(db):
    _poi(db, "Granite Peak")
    _poi(db, "Granite Falls", lat=40.02)
    _poi(db, "Eagle Peak", lat=40.04)
    _poi(db, "Starbucks", kind="cafe", lat=40.01)
    _poi(db, "Starbucks Reserve Roastery", kind="cafe", lat=40.01)


class TestSlips:
    def test_a_slip_in_one_word_of_two_still_finds_the_place(self, client, headers, db, peaks):
        """The trigram search this replaced found nothing here: one wrong
        letter moved the whole name's similarity less than "Granite Falls"
        sharing the other word did."""
        assert _search(client, headers, db, "graniet peak")[0] == "Granite Peak"
        assert _search(client, headers, db, "granite peka")[0] == "Granite Peak"

    def test_a_missing_letter_is_found(self, client, headers, db, peaks):
        assert _search(client, headers, db, "starbcks")[0] == "Starbucks"

    def test_a_slip_in_the_word_still_being_typed_is_found(self, client, headers, db, peaks):
        assert _search(client, headers, db, "granite paek")[0] == "Granite Peak"

    def test_two_slips_in_a_long_word_are_found(self, client, headers, db):
        _poi(db, "Hollowbrook Reservoir")
        assert _search(client, headers, db, "hollowbrok resevoir") == ["Hollowbrook Reservoir"]

    def test_a_common_word_is_not_read_as_a_slip(self, client, headers, db):
        """"lane" is one letter from "lake", and a word in many names is the
        word meant: Maple Lane not being mapped is no reason to offer a lake."""
        for i in range(name_search._KNOWN):
            _poi(db, f"Oak{i} Lane", lat=40.0 + i * 0.001)
        _poi(db, "Maple Lake")
        assert _search(client, headers, db, "maple lane") == []


class TestAsTyped:
    def test_a_half_typed_name_is_found(self, client, headers, db, peaks):
        assert _search(client, headers, db, "granite pe")[0] == "Granite Peak"

    def test_the_name_itself_ranks_above_longer_names_that_contain_it(self, client, headers, db, peaks):
        assert _search(client, headers, db, "starbucks")[:2] == ["Starbucks", "Starbucks Reserve Roastery"]

    def test_accents_need_not_be_typed(self, client, headers, db):
        _poi(db, "Piñon Flats")
        assert _search(client, headers, db, "pinon flats") == ["Piñon Flats"]
        assert _search(client, headers, db, "piñon flats") == ["Piñon Flats"]

    def test_an_abbreviation_in_the_name_is_found_by_the_full_word(self, client, headers, db):
        _poi(db, "Mt Rainier")
        assert _search(client, headers, db, "mount rainier") == ["Mt Rainier"]

    def test_a_word_too_many_still_finds_the_place(self, client, headers, db, peaks):
        """Three words or more, one of them in no name with the others: the
        place is offered rather than nothing."""
        assert _search(client, headers, db, "granite peak trailhead")[0] == "Granite Peak"

    def test_two_words_with_one_unmatched_find_nothing(self, client, headers, db, peaks):
        """With two words, dropping one leaves too little: "granite lodge" is
        not a request for Granite Falls."""
        assert _search(client, headers, db, "granite lodge") == []


class TestTowns:
    """Each result names the town it is in, so a list of namesakes can be
    told apart without picking each one."""

    def test_namesakes_are_told_apart_by_their_towns(self, client, headers, db):
        _poi(db, "Fairview", kind="locality", lat=40.0, lng=-150.30, state="ZZ")
        _poi(db, "Ashby", kind="locality", lat=40.08, lng=-150.20, state="ZZ")
        _poi(db, "Mill Creek", kind="stream", lat=40.005, lng=-150.30)
        _poi(db, "Mill Creek", kind="stream", lat=40.08, lng=-150.205)
        found = _features(client, headers, db, "mill creek")
        assert sorted(f["properties"]["context"] for f in found) == ["Ashby, ZZ", "Fairview, ZZ"]
        # The web geocoder shows what follows the name's comma under it.
        assert all(f["place_name"].startswith("Mill Creek, ") for f in found)
        assert any(f["place_name"].endswith(" · Fairview, ZZ") for f in found)

    def test_a_town_is_not_said_to_be_near_itself(self, client, headers, db):
        _poi(db, "Fairview", kind="locality", lat=40.0, lng=-150.30, state="ZZ")
        [town] = _features(client, headers, db, "fairview")
        assert town["properties"]["context"] == "ZZ"

    def test_nowhere_near_a_town_names_none(self, client, headers, db):
        _poi(db, "Fairview", kind="locality", lat=40.0, lng=-150.30, state="ZZ")
        _poi(db, "Lonely Butte", lat=41.0, lng=-150.30)
        [butte] = _features(client, headers, db, "lonely butte")
        assert "context" not in butte["properties"]


class TestWords:
    def test_the_list_holds_place_and_street_words_with_accents_folded(self, db):
        _poi(db, "Piñon Peak")
        _poi(db, "Piñon Flats")
        db.add(StreetAddress(id=2, number="1", street="North Maple Street", tokens=["north", "maple"],
                             lat=40.0, lng=-150.0))
        db.flush()
        search_words.refresh(db)
        words = {w.word: (w.folded, w.places, w.streets) for w in db.query(SearchWord).all()}
        assert words["piñon"] == ("pinon", 2, 0)
        assert words["maple"] == ("maple", 0, 1)
        # Street types are not street words: "street" says nothing about which.
        assert "street" not in words

    def test_a_refresh_replaces_the_list(self, db):
        _poi(db, "Granite Peak")
        search_words.refresh(db)
        db.query(PoiSearch).delete()
        _poi(db, "Eagle Peak")
        search_words.refresh(db)
        assert {w.word for w in db.query(SearchWord).all()} == {"eagle", "peak"}


class TestDistance:
    def test_a_swap_of_two_letters_is_one_slip(self):
        assert name_search._distance("graniet", "granite") == 1
        assert name_search._distance("starbcks", "starbucks") == 1
        assert name_search._distance("resevoir", "reservoir") == 1

    def test_a_word_shorter_than_what_was_typed_is_measured_whole(self):
        """It was measured against an empty range of its starts, and the
        search failed with an error."""
        assert name_search._prefix_distance("peaks", "pe") == 3
