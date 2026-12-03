# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Searching somewhere else: "cafes in Fairview, GU", "cafes in LA".

The place after "in" is a town or a state, written however people write it,
and the answer is what is in it — not the nearest of that kind to the map,
and not a name that happens to contain the town's.

Towns are invented and placed in open ocean, as elsewhere in these tests.
The state codes are territories' (GU, AS), so that no test reads as being
about anywhere in particular; "LA" is the nickname under test.
"""
import pytest

from app.models.poi_search import PoiSearch
from app.routes.poi import places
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


def _poi(db, name, lat, lng, kind="cafe", state=None, min_zoom=12, kind_detail=None):
    db.add(PoiSearch(id=next(_ids), name=name, kind=kind, kind_detail=kind_detail, lat=lat, lng=lng,
                     min_zoom=min_zoom, state=state))
    db.flush()


def _town(db, name, lat, lng, state):
    _poi(db, name, lat, lng, kind="locality", kind_detail="Populated Place", state=state, min_zoom=10)


def _city(db, name, lat, lng, min_zoom):
    """A Natural Earth city: no state, ranked by size."""
    _poi(db, name, lat, lng, kind="locality", kind_detail="City", min_zoom=min_zoom)


# Views, as w,s,e,n.
_AT_FAIRVIEW_GU = "-150.4,39.9,-150.2,40.1"
_AT_FAIRVIEW_AS = "-150.4,40.9,-150.2,41.1"
_ELSEWHERE = "-140.1,29.9,-139.9,30.1"


def _search(client, headers, db, q, bbox=_ELSEWHERE, **params):
    search_words.refresh(db)
    resp = client.get("/maps/poi/search", params={"q": q, "bbox": bbox, **params}, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _names(body):
    return sorted(f["text"] for f in body["features"])


@pytest.fixture
def towns(db):
    """Two Fairviews 111 km apart, in two states, and Ashby 44 km from one."""
    _town(db, "Fairview", 40.0, -150.3, "GU")
    _poi(db, "Fairview Beans", 40.01, -150.3)
    _poi(db, "Main Street Coffee", 39.99, -150.31)
    _town(db, "Ashby", 40.4, -150.3, "GU")
    _poi(db, "Ashby Roasters", 40.4, -150.3)
    _town(db, "Fairview", 41.0, -150.3, "AS")
    _poi(db, "Harbour Cafe", 41.0, -150.3)


class TestTownAndState:
    def test_a_town_and_its_state_find_what_is_in_that_town(self, client, headers, db, towns):
        """The search used to look for names containing "fairview" and
        "gu", which none does, and fell back to cafes near the map."""
        for q in ("cafes in fairview, gu", "cafes in Fairview GU", "cafes in fairview guam",
                  "cafes in fairview, gu, usa"):
            body = _search(client, headers, db, q)
            assert _names(body) == ["Fairview Beans", "Main Street Coffee"], q
            assert body["category"] == "cafes"
            assert body["place"]["name"] == "Fairview, GU"

    def test_the_state_picks_among_namesakes(self, client, headers, db, towns):
        body = _search(client, headers, db, "cafes in fairview as", bbox=_AT_FAIRVIEW_GU)
        assert _names(body) == ["Harbour Cafe"]

    def test_without_a_state_the_namesake_near_the_view_is_meant(self, client, headers, db, towns):
        assert _names(_search(client, headers, db, "cafes in fairview", bbox=_AT_FAIRVIEW_AS)) == ["Harbour Cafe"]
        assert _names(_search(client, headers, db, "cafes in fairview", bbox=_AT_FAIRVIEW_GU)) == [
            "Fairview Beans", "Main Street Coffee"]

    def test_without_a_state_or_one_nearby_the_bigger_city_is_meant(self, client, headers, db, towns):
        """"portland" from across the country is the one with a million
        people, not the first of the hamlets of that name."""
        _city(db, "Fairview", 41.0, -150.3, min_zoom=3)
        body = _search(client, headers, db, "cafes in fairview")
        assert _names(body) == ["Harbour Cafe"]
        assert body["place"]["name"] == "Fairview, AS"

    def test_a_state_alone_is_its_towns_extent(self, client, headers, db, towns):
        assert _names(_search(client, headers, db, "cafes in guam")) == [
            "Ashby Roasters", "Fairview Beans", "Main Street Coffee"]

    def test_saint_and_st_are_one_town(self, client, headers, db):
        _town(db, "Saint Albans", 40.0, -150.3, "GU")
        _poi(db, "Albans Bakery Cafe", 40.0, -150.3)
        assert _names(_search(client, headers, db, "cafes in st. albans")) == ["Albans Bakery Cafe"]

    def test_a_misspelt_town_is_still_found(self, client, headers, db, towns):
        assert _names(_search(client, headers, db, "cafes in fairveiw gu")) == [
            "Fairview Beans", "Main Street Coffee"]

    def test_without_the_in_a_category_and_a_town_still_read_as_one(self, client, headers, db, towns):
        assert _names(_search(client, headers, db, "cafes fairview gu")) == [
            "Fairview Beans", "Main Street Coffee"]

    def test_without_the_in_names_with_some_of_the_words_do_not_win(self, client, headers, db, towns):
        """Three words, two of them in a name a state away: the name search
        offers it, and "cafes fairview gu" was answered with Fairview
        Creek instead of Fairview's cafes."""
        _poi(db, "Fairview Gu Creek", 45.0, -150.3, kind="stream")
        assert _names(_search(client, headers, db, "cafes fairview gu")) == [
            "Fairview Beans", "Main Street Coffee"]

    def test_a_name_that_says_it_is_still_the_name(self, client, headers, db, towns):
        _poi(db, "Cafe Ashby", 45.0, -150.3, kind="restaurant")
        assert _names(_search(client, headers, db, "cafe ashby")) == ["Cafe Ashby"]


class TestNicknames:
    def test_la_is_los_angeles_not_louisiana(self, client, headers, db):
        """And not a search for names with the word "la" in them."""
        _town(db, "Los Angeles", 40.0, -150.3, "CA")
        _city(db, "Los Angeles", 40.0, -150.3, min_zoom=3)
        _poi(db, "Spring Street Coffee", 40.1, -150.3)
        _town(db, "Bayou Town", 42.0, -150.3, "LA")
        _poi(db, "Bayou Cafe", 42.0, -150.3)
        body = _search(client, headers, db, "cafes in LA")
        assert _names(body) == ["Spring Street Coffee"]
        assert body["place"]["name"] == "Los Angeles, CA"
        assert _names(_search(client, headers, db, "cafes in bayou town la")) == ["Bayou Cafe"]

    def test_a_city_is_as_big_as_its_natural_earth_entry_says(self, db):
        """A metro's cafes are across the metro: 40 km for the biggest
        cities, a village's 10."""
        _town(db, "Los Angeles", 40.0, -150.3, "CA")
        _city(db, "Los Angeles", 40.0, -150.3, min_zoom=3)
        _town(db, "Fairview", 41.0, -150.3, "GU")
        assert places.resolve_place(db, "la", None).reach_km == 40.0
        assert places.resolve_place(db, "fairview", None).reach_km == 10.0


class TestOnlyThere:
    def test_a_town_with_none_answers_none(self, client, headers, db, towns):
        """Not the nearest cafes a state away, and not names with "cafe" in
        them: the client says there are none in Ashby."""
        _town(db, "Quiet Hollow", 40.7, -150.3, "GU")
        body = _search(client, headers, db, "cafes in quiet hollow")
        assert body["features"] == []
        assert body["category"] == "cafes"
        assert body["place"]["name"] == "Quiet Hollow, GU"

    def test_a_name_in_a_town_is_that_towns(self, client, headers, db, towns):
        _poi(db, "Granite Books", 40.0, -150.3, kind="shop")
        _poi(db, "Granite Books", 41.0, -150.3, kind="shop")
        body = _search(client, headers, db, "granite books in fairview as")
        assert [f["center"][1] for f in body["features"]] == [41.0]

    def test_the_map_marks_all_of_the_towns_wherever_the_view_is(self, client, headers, db, towns):
        body = _search(client, headers, db, "cafes in fairview gu", in_view=True)
        assert _names(body) == ["Fairview Beans", "Main Street Coffee"]
        assert body["category"] == "cafes"


class TestNamesWithIn:
    def test_a_name_with_in_it_is_a_name(self, client, headers, db, towns):
        """"Hole in the Wall" is not a search for holes near a wall."""
        _poi(db, "Hole in the Wall", 40.2, -150.3, kind="restaurant")
        assert _names(_search(client, headers, db, "hole in the wall")) == ["Hole in the Wall"]
        assert _names(_search(client, headers, db, "hole in the wa")) == ["Hole in the Wall"]

    def test_says_wants_the_words_in_order(self):
        assert places.says("Hole in the Wall", "hole in the wall")
        assert places.says("The Inn at Ashby", "inn at ashby")
        assert not places.says("Starbucks", "starbucks in fairview")


class TestSplitState:
    def test_a_trailing_state_is_read_however_it_is_written(self):
        assert places.split_state("fairview gu") == ("fairview", "GU")
        assert places.split_state("fairview guam") == ("fairview", "GU")
        assert places.split_state("fairview north carolina") == ("fairview", "NC")
        assert places.split_state("fairview gu usa") == ("fairview", "GU")
        assert places.split_state("guam") == ("", "GU")
        assert places.split_state("fairview") == ("fairview", None)
