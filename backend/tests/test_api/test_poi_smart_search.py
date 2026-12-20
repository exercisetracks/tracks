# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the search box understands beyond "find a place with this name".

A search that only matches names is a gazetteer lookup. These cover the five
other shapes of question people actually type — a coordinate, an address, a
category, a category somewhere else, and a street corner — and, just as importantly, the
cases where each must *not* fire: "Coffee Creek" is a place, "bed and
breakfast" is not a junction, and answering either the clever way would be
confidently wrong.
"""
import pytest

from app.models.poi_search import PoiSearch
from app.models.streets import StreetAddress, StreetJunction
from app.services import search_words


@pytest.fixture
def headers(client):
    resp = client.post("/auth/setup", json={
        "username": "admin", "name": "Admin", "password": "testpass123",
        "enable_garmin_sync": False,
    })
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


_next_id = iter(range(1, 10_000))


def _poi(db, name, kind="spring", lat=40.0, lng=-150.0, min_zoom=12, kind_detail=None):
    row = PoiSearch(id=next(_next_id), name=name, kind=kind, kind_detail=kind_detail,
                    lat=lat, lng=lng, min_zoom=min_zoom)
    db.add(row)
    db.flush()
    return row


def _junction(db, node_id, names, lat, lng):
    from app.routes.poi.streets import street_tokens
    tokens = sorted({t for n in names for t in street_tokens(n)})
    row = StreetJunction(id=node_id, lat=lat, lng=lng, names=names, tokens=tokens)
    db.add(row)
    db.flush()
    return row


_next_address = iter(range(1, 10_000))


def _address(db, number, street, lat, lng, city=None, postcode=None):
    from app.routes.poi.streets import street_tokens
    from app.services.street_addresses import number_value
    row = StreetAddress(id=next(_next_address) * 2, number=number, number_value=number_value(number),
                        street=street, tokens=street_tokens(street), city=city, postcode=postcode,
                        lat=lat, lng=lng)
    db.add(row)
    db.flush()
    return row


def _range(db, street, line, left=None, right=None, zipcode="00001"):
    """A block of the Census Bureau's address ranges: `line` as [(lng, lat),
    …], and `left` and `right` each (first number, last number, parity),
    the first at the line's first point."""
    from app.models.streets import AddressRange
    from app.routes.poi.streets import street_tokens
    from app.services.address_ranges import along, encode_line
    lng, lat = along(line, 0.5)
    sides = {}
    for side, numbers in (("left", left), ("right", right)):
        if numbers:
            first, last, parity = numbers
            sides.update({f"{side}_from": first, f"{side}_to": last,
                          f"{side}_parity": parity, f"{side}_zip": zipcode})
    row = AddressRange(street=street, tokens=street_tokens(street), line=encode_line(line),
                       lat=round(lat, 6), lng=round(lng, 6), **sides)
    db.add(row)
    db.flush()
    return row


def _texts(resp):
    return [f["text"] for f in resp.json()["features"]]


# A small box, so "near" means something.
_BBOX = "bbox=-150.35,39.95,-150.15,40.10"


class TestCoordinateQueries:
    def test_a_pasted_coordinate_becomes_a_pin(self, client, headers, db):
        resp = client.get("/maps/poi/search?q=39.7392,-149.9903", headers=headers)

        features = resp.json()["features"]
        assert len(features) == 1
        assert features[0]["geometry"]["coordinates"] == [-149.9903, 39.7392]
        assert features[0]["properties"]["kind"] == "coordinate"

    def test_degrees_minutes_seconds_work_too(self, client, headers, db):
        resp = client.get("/maps/poi/search?q=39%C2%B045%2723%22N 150%C2%B013%2710%22W",
                          headers=headers)

        features = resp.json()["features"]
        assert len(features) == 1
        lng, lat = features[0]["center"]
        assert round(lat, 3) == 39.756 and round(lng, 3) == -150.219

    def test_a_coordinate_needs_no_data_at_all(self, client, headers, db):
        """Nothing in the table, and it still answers — the point is that this
        is not a lookup."""
        resp = client.get("/maps/poi/search?q=0,0", headers=headers)
        assert len(resp.json()["features"]) == 1


class TestCategoryQueries:
    def test_a_category_returns_things_of_that_kind(self, client, headers, db):
        """The headline case: "coffee" finds the cafe, not only the place with
        Coffee in its name."""
        _poi(db, "Ozo", kind="cafe", lat=40.02, lng=-150.27)
        _poi(db, "Trident", kind="cafe", lat=40.018, lng=-150.28)
        _poi(db, "Granite Peak", kind="peak", lat=40.25, lng=-150.6)
        db.commit()

        resp = client.get(f"/maps/poi/search?q=coffee&{_BBOX}", headers=headers)

        assert sorted(_texts(resp)) == ["Ozo", "Trident"]

    def test_a_category_with_none_indexed_falls_back_to_names(self, client, headers, db):
        """With no cafes indexed at all, "cafe" answered with an empty list;
        a place with Cafe in its name is still worth showing."""
        _poi(db, "Cafe Meadow", kind="meadow", lat=40.02, lng=-150.27)
        db.commit()

        resp = client.get(f"/maps/poi/search?q=cafe&{_BBOX}", headers=headers)

        assert _texts(resp) == ["Cafe Meadow"]

    def test_categories_are_ordered_by_distance(self, client, headers, db):
        """"Coffee" means the nearest one. Importance is the wrong axis here —
        nobody wants the most famous cafe in the state."""
        _poi(db, "Far", kind="cafe", lat=40.09, lng=-150.17, min_zoom=2)
        _poi(db, "Near", kind="cafe", lat=40.025, lng=-150.25, min_zoom=18)
        db.commit()

        resp = client.get(f"/maps/poi/search?q=coffee&{_BBOX}", headers=headers)

        assert _texts(resp)[0] == "Near"

    def test_hot_springs_are_only_the_hot_ones(self, client, headers, db):
        """"hot springs" answered with every spring in view: GNIS has one
        class for all of them, so the category took the whole class."""
        _poi(db, "Steam Basin", kind="spring", kind_detail="hot_spring", lat=40.0, lng=-150.29)
        _poi(db, "Cold Spring", kind="spring", kind_detail="Spring", lat=40.0, lng=-150.3)
        _poi(db, "Bear Spring", kind="spring", lat=40.01, lng=-150.3)
        db.commit()

        resp = client.get(f"/maps/poi/search?q=hot+springs&{_BBOX}", headers=headers)

        assert _texts(resp) == ["Steam Basin"]

    def test_both_importers_answer_one_category(self, client, headers, db):
        """GNIS calls it "Summit", OSM calls it "peak"; "peaks" wants both."""
        _poi(db, "Ridge Mountain", kind="peak", lat=40.0, lng=-150.29)
        _poi(db, "Eagle Peak", kind="summit", kind_detail="Summit", lat=40.0, lng=-150.3)
        db.commit()

        resp = client.get(f"/maps/poi/search?q=peaks&{_BBOX}", headers=headers)

        assert sorted(_texts(resp)) == ["Eagle Peak", "Ridge Mountain"]

    def test_an_unnamed_feature_is_labelled_by_its_category(self, client, headers, db):
        """OSM rarely names a public toilet. "The nearest toilets" is still a
        useful answer, so it is shown by what it is rather than dropped."""
        _poi(db, "", kind="toilets", lat=40.02, lng=-150.27)
        db.commit()

        resp = client.get(f"/maps/poi/search?q=bathroom&{_BBOX}", headers=headers)

        assert len(resp.json()["features"]) == 1
        assert _texts(resp)[0] != ""

    def test_a_place_named_like_a_category_is_still_a_place(self, client, headers, db):
        """Coffee Creek is in California. This is the guard that keeps a
        category from hijacking a name search."""
        _poi(db, "Coffee Creek", kind="stream", lat=41.1, lng=-122.7)
        _poi(db, "Ozo", kind="cafe", lat=40.02, lng=-150.27)
        db.commit()

        resp = client.get(f"/maps/poi/search?q=coffee creek&{_BBOX}", headers=headers)

        assert _texts(resp) == ["Coffee Creek"]

    def test_filler_words_do_not_stop_a_category(self, client, headers, db):
        _poi(db, "Conoco", kind="fuel", lat=40.02, lng=-150.27)
        db.commit()

        resp = client.get(f"/maps/poi/search?q=find me the nearest gas station&{_BBOX}",
                          headers=headers)

        assert _texts(resp) == ["Conoco"]


class TestNearAPlace:
    def test_a_category_can_be_asked_for_somewhere_else(self, client, headers, db):
        """"coffee near Riverside" should search around Riverside, not around the map.
        The cafe by Riverside wins even though the viewport is over the harbor."""
        _poi(db, "Riverside", kind="locality", lat=40.07, lng=-150.51, min_zoom=10)
        _poi(db, "Harbor Cafe", kind="cafe", lat=40.018, lng=-150.28)
        _poi(db, "Riverside Coffee Hut", kind="cafe", lat=40.072, lng=-150.512)
        db.commit()

        resp = client.get(f"/maps/poi/search?q=coffee near Riverside&{_BBOX}", headers=headers)

        assert _texts(resp)[0] == "Riverside Coffee Hut"

    def test_near_me_means_the_map_not_a_place_called_me(self, client, headers, db):
        _poi(db, "Harbor Cafe", kind="cafe", lat=40.018, lng=-150.28)
        db.commit()

        resp = client.get(f"/maps/poi/search?q=coffee near me&{_BBOX}", headers=headers)

        assert _texts(resp) == ["Harbor Cafe"]

    def test_an_unresolvable_place_falls_back_rather_than_failing(self, client, headers, db):
        """"coffee near Zzyzx" when there is no Zzyzx: still answer with
        coffee, around the map, rather than returning nothing."""
        _poi(db, "Harbor Cafe", kind="cafe", lat=40.018, lng=-150.28)
        db.commit()

        resp = client.get(f"/maps/poi/search?q=coffee near Zzyzxqq&{_BBOX}", headers=headers)

        assert resp.status_code == 200
        assert _texts(resp) == ["Harbor Cafe"]


class TestAddresses:
    def test_a_street_still_being_typed_is_found(self, client, headers, db):
        """Typed into a search box, the street is half there when the house
        is wanted: "123 map" is 123 Maple Street, not nothing."""
        _address(db, "123", "Maple Street", 40.02, -150.27, city="Fairview")
        _address(db, "123", "Cedar Street", 40.03, -150.27, city="Fairview")
        search_words.refresh(db)

        resp = client.get(f"/maps/poi/search?q=123 map&{_BBOX}", headers=headers)

        assert _texts(resp) == ["123 Maple Street, Fairview"]

    def test_a_half_typed_word_is_not_taken_for_a_town(self, client, headers, db):
        """"123 North Ma" is North Main being typed. Read as North in a town
        called Ma, it found 123 North Oak, nearer the map."""
        _address(db, "123", "North Main Street", 40.08, -150.20, city="Ashby")
        _address(db, "123", "North Oak Street", 40.02, -150.27, city="Fairview")
        search_words.refresh(db)

        resp = client.get(f"/maps/poi/search?q=123 North Ma&{_BBOX}", headers=headers)

        assert _texts(resp)[0] == "123 North Main Street, Ashby"

    def test_the_town_without_a_comma_still_picks_the_street(self, client, headers, db):
        _address(db, "12", "Main Street", 40.02, -150.27, city="Fairview")
        _address(db, "12", "Main Street", 41.0, -151.0, city="Ashby")
        search_words.refresh(db)

        resp = client.get(f"/maps/poi/search?q=12 Main St Ashby&{_BBOX}", headers=headers)

        assert _texts(resp)[0] == "12 Main Street, Ashby"

    def test_a_slip_in_the_street_is_found(self, client, headers, db):
        _address(db, "123", "Maple Street", 40.02, -150.27, city="Fairview")
        search_words.refresh(db)

        resp = client.get(f"/maps/poi/search?q=123 Mpale St&{_BBOX}", headers=headers)

        assert _texts(resp) == ["123 Maple Street, Fairview"]

    def test_a_block_of_flats_is_one_address(self, client, headers, db):
        """A point per entrance is several rows of one number on one street;
        the list says it once. The same number in another town is another
        house, and stays."""
        _address(db, "40", "Cedar Avenue", 40.02, -150.27, city="Fairview")
        _address(db, "40", "Cedar Avenue", 40.0202, -150.2701, city="Fairview")
        _address(db, "40", "Cedar Avenue", 40.0201, -150.2703, city="Fairview")
        _address(db, "40", "Cedar Avenue", 40.09, -150.20, city="Ashby")

        resp = client.get(f"/maps/poi/search?q=40 Cedar Ave&{_BBOX}", headers=headers)

        assert sorted(_texts(resp)) == ["40 Cedar Avenue, Ashby", "40 Cedar Avenue, Fairview"]

    def test_two_houses_of_one_number_on_one_street_are_both_shown(self, client, headers, db):
        """A long street numbered twice over, in two hamlets with no town
        recorded: a kilometre apart, they are two houses, and which one is
        meant is for the person to say."""
        _address(db, "12", "Main Street", 40.024, -150.27)
        _address(db, "12", "Main Street", 40.034, -150.27)
        db.commit()

        resp = client.get(f"/maps/poi/search?q=12 Main St&{_BBOX}", headers=headers)

        assert [f["center"][1] for f in resp.json()["features"]] == [40.024, 40.034]

    def test_a_mapped_house_is_found_by_its_number_and_street(self, client, headers, db):
        _address(db, "123", "Maple Street", 40.02, -150.27, city="Fairview")
        _address(db, "125", "Maple Street", 40.0201, -150.2702, city="Fairview")
        db.commit()

        resp = client.get(f"/maps/poi/search?q=123 Maple St&{_BBOX}", headers=headers)

        features = resp.json()["features"]
        assert [f["text"] for f in features] == ["123 Maple Street, Fairview"]
        assert features[0]["properties"]["kind"] == "address"
        assert features[0]["properties"]["approximate"] is False
        assert features[0]["center"] == [-150.27, 40.02]

    def test_a_number_nobody_mapped_is_estimated_between_its_neighbours(self, client, headers, db):
        """Most houses are not mapped one by one. 110 lies halfway between 100
        and 120 on the same side of the road; 115, across it, is ignored."""
        _address(db, "100", "Maple Street", 40.000, -150.27)
        _address(db, "120", "Maple Street", 40.002, -150.27)
        _address(db, "115", "Maple Street", 40.0015, -150.2705)
        db.commit()

        resp = client.get(f"/maps/poi/search?q=110 Maple Street&{_BBOX}", headers=headers)

        features = resp.json()["features"]
        assert len(features) == 1
        assert features[0]["properties"]["approximate"] is True
        assert features[0]["text"].startswith("≈ 110 Maple Street")
        lng, lat = features[0]["center"]
        assert round(lat, 4) == 40.001 and lng == -150.27

    def test_the_town_after_a_comma_picks_the_street(self, client, headers, db):
        """Main Street is in every town; "…, Ashby" means Ashby's, even when
        another town's is nearer the map."""
        _address(db, "12", "Main Street", 40.02, -150.27, city="Fairview")
        _address(db, "12", "Main Street", 41.0, -151.0, city="Ashby")
        db.commit()

        resp = client.get(f"/maps/poi/search?q=12 Main St, Ashby&{_BBOX}", headers=headers)

        assert _texts(resp)[0] == "12 Main Street, Ashby"

    def test_a_town_without_a_comma_is_still_a_town(self, client, headers, db):
        _address(db, "12", "Main Street", 41.0, -151.0, city="Ashby")
        db.commit()

        resp = client.get(f"/maps/poi/search?q=12 Main Street Ashby&{_BBOX}", headers=headers)

        assert _texts(resp) == ["12 Main Street, Ashby"]

    def test_a_flat_number_does_not_hide_the_building(self, client, headers, db):
        _address(db, "40", "Cedar Avenue", 40.02, -150.27)
        db.commit()

        resp = client.get(f"/maps/poi/search?q=40 Cedar Ave Apt 3B&{_BBOX}", headers=headers)

        assert _texts(resp) == ["40 Cedar Avenue"]

    def test_a_name_that_starts_with_a_number_is_still_a_name(self, client, headers, db):
        """"7 Eleven" proposes house 7 on Eleven street, finds none, and the
        ordinary name search answers."""
        _poi(db, "7 Eleven", kind="convenience", lat=40.02, lng=-150.27)
        db.commit()

        resp = client.get(f"/maps/poi/search?q=7 Eleven&{_BBOX}", headers=headers)

        assert _texts(resp) == ["7 Eleven"]

    def test_an_abbreviated_directional_finds_the_spelled_out_street(self, client, headers, db):
        """"1234 N Juniper St" is how US addresses are written, and the map
        spells it "North Juniper Street": the "N" had to be a street word,
        and every house on a street with a directional went unfound."""
        _address(db, "1234", "North Juniper Street", 40.02, -150.27, city="Fairview")
        _address(db, "1234", "South Juniper Street", 40.03, -150.27, city="Fairview")
        db.commit()

        for q in ("1234 N Juniper St", "1234 n juniper st, Fairview", "1234 N Juniper St Fairview"):
            resp = client.get(f"/maps/poi/search?q={q}&{_BBOX}", headers=headers)
            assert _texts(resp) == ["1234 North Juniper Street, Fairview"], q

    def test_a_spelled_out_directional_finds_a_street_mapped_short(self, client, headers, db):
        _address(db, "88", "NE Harbor Way", 40.02, -150.27, city="Fairview")
        db.commit()

        resp = client.get(f"/maps/poi/search?q=88 Northeast Harbor Way&{_BBOX}", headers=headers)

        assert _texts(resp) == ["88 NE Harbor Way, Fairview"]

    def test_a_directional_the_map_left_off_still_finds_the_street(self, client, headers, db):
        """Some streets are mapped without the directional people use."""
        _address(db, "300", "Harbor Boulevard", 40.02, -150.27, city="Fairview")
        db.commit()

        resp = client.get(f"/maps/poi/search?q=300 N Harbor Blvd&{_BBOX}", headers=headers)

        assert _texts(resp) == ["300 Harbor Boulevard, Fairview"]

    def test_dropping_a_directional_never_lands_on_another_street(self, client, headers, db):
        """North Harbor and South Harbor are different streets, and so is
        Old Harbor: the house on them is not the one asked for."""
        _address(db, "300", "South Harbor Boulevard", 40.02, -150.27, city="Fairview")
        _address(db, "300", "Old Harbor Boulevard", 40.03, -150.27, city="Fairview")
        db.commit()

        resp = client.get(f"/maps/poi/search?q=300 N Harbor Blvd&{_BBOX}", headers=headers)

        assert not any("Harbor" in t for t in _texts(resp))

    def test_a_directional_alone_is_not_a_street(self, client, headers, db):
        """With "park blvd fairview" read as a town, "N" was left as the
        street, and house 300 on any North street answered."""
        _address(db, "300", "North Cedar Street", 40.02, -150.27, city="Ashby")
        db.commit()

        resp = client.get(f"/maps/poi/search?q=300 N Zzpark Blvd Fairview&{_BBOX}", headers=headers)

        assert not any("Cedar" in t for t in _texts(resp))

    def test_no_estimate_on_the_street_in_another_named_town(self, client, headers, db):
        """"…, Fairview" with nothing mapped on that street there was given
        an estimate on the street of that name two towns away."""
        _address(db, "100", "Harbor Boulevard", 41.000, -151.0, city="Ashby")
        _address(db, "120", "Harbor Boulevard", 41.002, -151.0, city="Ashby")
        db.commit()

        resp = client.get(f"/maps/poi/search?q=110 Harbor Blvd, Fairview&{_BBOX}", headers=headers)
        assert not any("Harbor" in t for t in _texts(resp))

        resp = client.get(f"/maps/poi/search?q=110 Harbor Blvd, Ashby&{_BBOX}", headers=headers)
        assert _texts(resp)[0].startswith("≈ 110 Harbor Boulevard, Ashby")

    def test_no_estimate_on_a_street_of_another_type(self, client, headers, db):
        """Asked for Harbor Boulevard, an estimate on Harbor Lane is a guess
        about another street; a house mapped with that number still shows,
        since people misremember a street's type."""
        _address(db, "100", "Harbor Lane", 40.000, -150.27)
        _address(db, "120", "Harbor Lane", 40.002, -150.27)
        db.commit()

        resp = client.get(f"/maps/poi/search?q=110 Harbor Blvd&{_BBOX}", headers=headers)
        assert not any("Harbor" in t for t in _texts(resp))

        resp = client.get(f"/maps/poi/search?q=120 Harbor Blvd&{_BBOX}", headers=headers)
        assert _texts(resp) == ["120 Harbor Lane"]

    def test_a_number_past_every_mapped_house_finds_the_street(self, client, headers, db):
        """A number no neighbour brackets found nothing at all. The street is
        still worth going to, and the label says the number was not found
        on it, so nobody takes the point for the house."""
        _address(db, "100", "Maple Street", 40.000, -150.27, city="Fairview")
        _address(db, "102", "Maple Street", 40.0002, -150.27, city="Fairview")
        db.commit()

        resp = client.get(f"/maps/poi/search?q=9000 Maple St&{_BBOX}", headers=headers)

        features = resp.json()["features"]
        assert [f["text"] for f in features] == ["Maple Street"]
        assert features[0]["properties"]["kind"] == "street"
        assert features[0]["place_name"].startswith("Maple Street, Street · 9000 not found")

    def test_a_street_with_no_houses_is_found_by_its_corners(self, client, headers, db):
        """Most streets have no house mapped on them at all; where one meets
        another, the map still knows where it runs."""
        _junction(db, 1, ["North Park Boulevard", "Elm Street"], 40.03, -150.26)
        db.commit()

        resp = client.get(f"/maps/poi/search?q=3211 N Park Blvd&{_BBOX}", headers=headers)

        features = resp.json()["features"]
        assert [f["text"] for f in features] == ["North Park Boulevard"]
        assert features[0]["center"] == [-150.26, 40.03]

    def test_only_the_street_of_those_words_is_offered(self, client, headers, db):
        """An address-shaped name is not a street that merely contains its
        words: "12 Maple" is not Maple Grove Road, and with no Maple Street
        the ordinary search answers."""
        _junction(db, 1, ["Maple Grove Road", "Elm Street"], 40.03, -150.26)
        _poi(db, "12 Maple", kind="restaurant", lat=40.02, lng=-150.27)
        db.commit()

        resp = client.get(f"/maps/poi/search?q=12 Maple&{_BBOX}", headers=headers)

        assert _texts(resp) == ["12 Maple"]

    def test_the_street_is_looked_for_in_the_town_named(self, client, headers, db):
        """Main Street runs through every town: "…, Ashby" is Ashby's, not
        the one nearer the map, and the list says which town it is in."""
        _poi(db, "Ashby", kind="locality", lat=41.0, lng=-151.0, min_zoom=10)
        _poi(db, "Fairview", kind="locality", lat=40.02, lng=-150.27, min_zoom=10)
        _junction(db, 1, ["Main Street", "Elm Street"], 41.001, -151.001)
        _junction(db, 2, ["Main Street", "Oak Street"], 40.021, -150.271)
        db.commit()

        resp = client.get(f"/maps/poi/search?q=900 Main St, Ashby&{_BBOX}", headers=headers)

        features = resp.json()["features"]
        assert [f["center"] for f in features] == [[-151.001, 41.001]]
        assert features[0]["properties"]["context"] == "Ashby"

    def test_one_street_is_offered_once_per_stretch(self, client, headers, db):
        """Corners every block along one street are one answer, nearest the
        map; the same street's name in a town far off is another."""
        for i in range(5):
            _junction(db, 10 + i, ["Cedar Avenue", f"{i + 1}th Street"], 40.02 + i * 0.001, -150.27)
        _junction(db, 20, ["Cedar Avenue", "Elm Street"], 40.5, -150.9)
        db.commit()

        resp = client.get(f"/maps/poi/search?q=77 Cedar Ave&{_BBOX}", headers=headers)

        centers = [f["center"] for f in resp.json()["features"]]
        assert centers == [[-150.27, 40.024], [-150.9, 40.5]]


class TestCensusRanges:
    """Numbers placed along their block from the Census Bureau's address
    ranges, for the US streets where few houses are mapped."""

    # A block running 222 m north along longitude -150.27.
    JUNIPER = [(-150.27, 40.020), (-150.27, 40.022)]

    def test_a_number_is_placed_along_the_block_whose_range_holds_it(self, client, headers, db):
        """150 is halfway through 100–198 on its side: halfway along."""
        _range(db, "Juniper Ln", self.JUNIPER, left=(101, 199, "O"), right=(100, 198, "E"))
        db.commit()

        resp = client.get(f"/maps/poi/search?q=150 Juniper Lane&{_BBOX}", headers=headers)

        features = resp.json()["features"]
        assert [f["text"] for f in features] == ["≈ 150 Juniper Ln"]
        assert features[0]["properties"]["approximate"] is True
        assert features[0]["center"] == [-150.27, 40.02102]

    def test_each_number_is_placed_by_its_own_sides_range(self, client, headers, db):
        """Odd numbers one side and even the other, and here numbered in
        opposite directions, as blocks often are: 110 is near the far end,
        111 near the start. Read by the other side's range, or by its
        numbers in rising order, 110 lands at the wrong end of the block."""
        _range(db, "Juniper Ln", self.JUNIPER, left=(101, 199, "O"), right=(198, 100, "E"))
        db.commit()

        even = client.get(f"/maps/poi/search?q=110 Juniper Ln&{_BBOX}", headers=headers).json()
        odd = client.get(f"/maps/poi/search?q=111 Juniper Ln&{_BBOX}", headers=headers).json()

        assert even["features"][0]["center"] == [-150.27, 40.021796]
        assert odd["features"][0]["center"] == [-150.27, 40.020204]

    def test_a_mapped_house_is_shown_rather_than_its_block(self, client, headers, db):
        _address(db, "150", "Juniper Lane", 40.0211, -150.2702, city="Fairview")
        _range(db, "Juniper Ln", self.JUNIPER, right=(100, 198, "E"))
        db.commit()

        resp = client.get(f"/maps/poi/search?q=150 Juniper Ln&{_BBOX}", headers=headers)

        assert _texts(resp) == ["150 Juniper Lane, Fairview"]

    @pytest.mark.parametrize("north, number, expected", [
        (40.002, "110", 40.001),          # 222 m apart, a town block
        (40.0225, "1000", 40.010658),     # 2.5 km apart, a rural road
    ], ids=["close together", "far apart"])
    def test_an_estimate_between_houses_beats_the_block(self, client, headers, db, north, number, expected):
        """Placed again as if nobody had mapped them, real mapped houses
        landed nearer between their neighbours than along their block,
        with the neighbours 100 m apart or 3 km (docs/search.md): the
        houses stand where the street was built, and a range is the numbers
        a block could have."""
        _address(db, "100", "Maple Street", 40.000, -150.27)
        _address(db, "120" if number == "110" else "2000", "Maple Street", north, -150.27)
        _range(db, "Maple St", [(-150.27, 40.001), (-150.27, 40.0012)], right=(100, 198, "E"))
        _range(db, "Maple St", [(-150.27, 40.011), (-150.27, 40.012)], right=(1000, 1098, "E"))
        db.commit()

        resp = client.get(f"/maps/poi/search?q={number} Maple St&{_BBOX}", headers=headers)

        features = resp.json()["features"]
        assert [f["text"] for f in features] == [f"≈ {number} Maple Street"]
        assert features[0]["center"] == [-150.27, expected]

    def test_the_block_places_a_number_its_houses_do_not_reach(self, client, headers, db):
        """The street's mapped houses stop short of 1050; its block still
        holds it."""
        _address(db, "100", "Maple Street", 40.000, -150.27)
        _address(db, "120", "Maple Street", 40.002, -150.27)
        _range(db, "Maple St", [(-150.27, 40.011), (-150.27, 40.012)], right=(1000, 1098, "E"))
        db.commit()

        resp = client.get(f"/maps/poi/search?q=1050 Maple St&{_BBOX}", headers=headers)

        features = resp.json()["features"]
        assert [f["text"] for f in features] == ["≈ 1050 Maple St"]
        assert features[0]["center"] == [-150.27, 40.01151]

    def test_a_house_placed_near_the_map_comes_before_one_mapped_far_away(self, client, headers, db):
        """The same number is on Main Street in every town. A house mapped
        two towns away was the only answer, over the Main Street in view,
        where the ranges place it."""
        _address(db, "12", "Main Street", 41.0, -151.0, city="Ashby")
        _range(db, "Main St", [(-150.25, 40.025), (-150.25, 40.026)], right=(10, 98, "E"))
        db.commit()

        resp = client.get(f"/maps/poi/search?q=12 Main St&{_BBOX}", headers=headers)

        assert _texts(resp) == ["≈ 12 Main St", "12 Main Street, Ashby"]

    def test_the_census_spellings_are_found_by_the_words_people_type(self, client, headers, db):
        """The ranges write "Juniper Holw" and "Co Rd 30"; nobody types
        either. The same reading finds the map's spelling from theirs."""
        _range(db, "Juniper Holw", self.JUNIPER, right=(100, 198, "E"))
        _range(db, "Co Rd 30", [(-150.26, 40.03), (-150.26, 40.032)], left=(3800, 3898, "E"))
        _address(db, "12", "Mount Vernon Avenue", 40.02, -150.27)
        db.commit()

        for q, found in (("150 Juniper Hollow", "≈ 150 Juniper Holw"),
                         ("3810 County Road 30", "≈ 3810 Co Rd 30"),
                         ("12 Mt Vernon Ave", "12 Mount Vernon Avenue")):
            resp = client.get(f"/maps/poi/search?q={q}&{_BBOX}", headers=headers)
            assert _texts(resp) == [found], q

    def test_a_postcode_named_keeps_the_block_to_it(self, client, headers, db):
        _range(db, "Maple St", [(-150.27, 40.020), (-150.27, 40.022)], right=(100, 198, "E"), zipcode="00001")
        _range(db, "Maple St", [(-150.30, 40.080), (-150.30, 40.082)], right=(100, 198, "E"), zipcode="00002")
        db.commit()

        both = client.get(f"/maps/poi/search?q=110 Maple St&{_BBOX}", headers=headers).json()
        named = client.get(f"/maps/poi/search?q=110 Maple St, 00002&{_BBOX}", headers=headers).json()

        assert len(both["features"]) == 2
        assert [f["center"][1] for f in named["features"]] == [40.080204]

    def test_a_block_outside_the_town_named_is_not_offered(self, client, headers, db):
        """The ranges name no town, only ZIP codes: "…, Ashby" keeps them
        to Ashby's reach, where a town's own houses are held to its name."""
        _poi(db, "Ashby", kind="locality", lat=41.0, lng=-151.0, min_zoom=10)
        _poi(db, "Fairview", kind="locality", lat=40.02, lng=-150.27, min_zoom=10)
        _range(db, "Maple St", [(-150.27, 40.020), (-150.27, 40.022)], right=(100, 198, "E"))
        _range(db, "Maple St", [(-151.0, 41.000), (-151.0, 41.002)], right=(100, 198, "E"))
        db.commit()

        resp = client.get(f"/maps/poi/search?q=110 Maple St, Ashby&{_BBOX}", headers=headers)

        features = resp.json()["features"]
        assert [f["center"][1] for f in features] == [41.000204]
        assert features[0]["properties"]["context"] == "Ashby"

    def test_a_number_outside_every_range_finds_the_street_by_its_blocks(self, client, headers, db):
        """Where no house or corner of the street is mapped, its blocks
        still say where it runs."""
        _range(db, "Alder Ct", [(-150.26, 40.03), (-150.262, 40.03)], left=(1, 49, "O"))
        db.commit()

        resp = client.get(f"/maps/poi/search?q=9000 Alder Ct&{_BBOX}", headers=headers)

        features = resp.json()["features"]
        assert [f["text"] for f in features] == ["Alder Ct"]
        assert features[0]["properties"]["kind"] == "street"
        assert features[0]["center"] == [-150.261, 40.03]

    def test_one_street_spelt_two_ways_is_offered_once(self, client, headers, db):
        """The map writes Alder Court and the ranges Alder Ct: one street,
        a few metres apart, is one answer."""
        _junction(db, 1, ["Alder Court", "Elm Street"], 40.0302, -150.2612)
        _range(db, "Alder Ct", [(-150.26, 40.03), (-150.262, 40.03)], left=(1, 49, "O"))
        db.commit()

        resp = client.get(f"/maps/poi/search?q=9000 Alder Ct&{_BBOX}", headers=headers)

        assert len(resp.json()["features"]) == 1


class TestIntersections:
    def test_two_streets_that_meet(self, client, headers, db):
        _junction(db, 1, ["Maple Street", "North Broadway"], 40.019, -150.281)
        db.commit()

        resp = client.get(f"/maps/poi/search?q=Maple and Broadway&{_BBOX}", headers=headers)

        features = resp.json()["features"]
        assert len(features) == 1
        assert features[0]["properties"]["kind"] == "intersection"
        assert features[0]["geometry"]["coordinates"] == [-150.281, 40.019]
        assert set(features[0]["properties"]["streets"]) == {"Maple Street", "North Broadway"}

    def test_the_street_type_is_optional(self, client, headers, db):
        """"Maple St and Broadway" and "Maple and Broadway" are one question."""
        _junction(db, 1, ["Maple Street", "Broadway"], 40.019, -150.281)
        db.commit()

        # The ampersand is percent-encoded, as any real client must — bare, it
        # would end the `q` parameter and start a new one.
        for q in ("Maple St and Broadway", "Maple Street %26 Broadway",
                  "maple and broadway"):
            resp = client.get(f"/maps/poi/search?q={q}&{_BBOX}", headers=headers)
            assert len(resp.json()["features"]) == 1, q

    def test_a_corner_asked_for_as_an_intersection_is_found(self, client, headers, db):
        """The way people actually type it, which used to fall through to a
        name search for a place called "Intersection of High"."""
        _junction(db, 1, ["High Street", "Monroe Avenue"], 40.019, -150.281)
        db.commit()

        resp = client.get(f"/maps/poi/search?q=Intersection of high st and monroe ave&{_BBOX}", headers=headers)

        features = resp.json()["features"]
        assert len(features) == 1
        assert features[0]["properties"]["kind"] == "intersection"

    def test_numbered_streets_normalise(self, client, headers, db):
        _junction(db, 1, ["5th Street", "Walnut Street"], 40.017, -150.283)
        db.commit()

        resp = client.get(f"/maps/poi/search?q=5th and Walnut&{_BBOX}", headers=headers)

        assert len(resp.json()["features"]) == 1

    def test_a_corner_is_found_with_its_directionals_abbreviated(self, client, headers, db):
        _junction(db, 7, ["North Juniper Street", "West Alder Avenue"], 40.019, -150.281)
        db.commit()

        resp = client.get(f"/maps/poi/search?q=N Juniper St %26 W Alder Ave&{_BBOX}", headers=headers)

        assert _texts(resp)[0].startswith("North Juniper Street")

    def test_streets_that_never_meet_give_no_corner(self, client, headers, db):
        """Two real streets, no shared node. Inventing a midpoint would be a
        confident lie about where to stand."""
        _junction(db, 1, ["Maple Street", "Broadway"], 40.019, -150.281)
        _junction(db, 2, ["Lincoln Avenue", "Elm Street"], 40.014, -150.26)
        db.commit()

        resp = client.get(f"/maps/poi/search?q=Maple and Elm&{_BBOX}", headers=headers)

        assert resp.json()["features"] == []

    def test_a_phrase_containing_and_is_not_a_corner(self, client, headers, db):
        """"bed and breakfast" reaches the junction lookup, finds nothing, and
        falls through to the ordinary name search."""
        _poi(db, "Bed and Breakfast Inn", kind="hotel", lat=40.02, lng=-150.27)
        db.commit()

        resp = client.get(f"/maps/poi/search?q=bed and breakfast&{_BBOX}", headers=headers)

        assert _texts(resp) == ["Bed and Breakfast Inn"]

    def test_the_nearest_corner_wins_when_a_name_repeats(self, client, headers, db):
        """Main & 1st exists in a hundred towns. The one on screen is meant."""
        _junction(db, 1, ["Main Street", "1st Street"], 40.02, -150.27)
        _junction(db, 2, ["Main Street", "1st Street"], 38.0, -149.0)
        db.commit()

        resp = client.get(f"/maps/poi/search?q=Main and 1st&{_BBOX}", headers=headers)

        assert resp.json()["features"][0]["center"] == [-150.27, 40.02]


class TestRankingAndVariety:
    def test_proximity_breaks_a_tie_between_identical_names(self, client, headers, db):
        _poi(db, "Mill Creek", kind="stream", lat=40.02, lng=-150.27)
        _poi(db, "Mill Creek", kind="stream", lat=37.0, lng=-153.0)
        db.commit()

        resp = client.get(f"/maps/poi/search?q=Mill Creek&{_BBOX}", headers=headers)

        assert resp.json()["features"][0]["center"] == [-150.27, 40.02]

    def test_one_name_cannot_fill_the_whole_list(self, client, headers, db):
        """A state can have dozens of Spring Creeks. Ten of them is not an answer."""
        for i in range(8):
            _poi(db, "Spring Creek", kind="stream", lat=40.0 + i / 50, lng=-150.3 - i / 50)
        _poi(db, "Spring Creek Trailhead", kind="trailhead", lat=40.05, lng=-150.32)
        db.commit()

        resp = client.get(f"/maps/poi/search?q=Spring Creek&{_BBOX}", headers=headers)

        texts = _texts(resp)
        assert texts.count("Spring Creek") <= 3
        assert "Spring Creek Trailhead" in texts


class TestStreetReindexEndpoint:
    """The corner index is rebuilt from a path, so the path is attacker input."""

    def test_a_path_outside_map_data_is_refused(self, client, headers):
        resp = client.post("/maps/poi/streets/reindex?pbf=/etc/passwd", headers=headers)
        assert resp.status_code == 400

    def test_traversal_out_of_map_data_is_refused(self, client, headers):
        """Resolved, not just prefix-checked — "/map-data/../etc/x.pbf" starts
        with the right string and is not inside it."""
        resp = client.post(
            "/maps/poi/streets/reindex?pbf=/map-data/../etc/shadow.pbf", headers=headers)
        assert resp.status_code == 400

    def test_a_non_pbf_under_map_data_is_refused(self, client, headers):
        resp = client.post(
            "/maps/poi/streets/reindex?pbf=/map-data/planet_basemap.pmtiles",
            headers=headers)
        assert resp.status_code == 400

    def test_a_missing_extract_is_a_404_not_a_crash(self, client, headers):
        resp = client.post(
            "/maps/poi/streets/reindex?pbf=/map-data/osm/nope.osm.pbf", headers=headers)
        assert resp.status_code == 404

    def test_it_requires_authentication(self, client, headers):
        assert client.post("/maps/poi/streets/reindex").status_code == 401

    def test_with_no_path_every_area_is_indexed_again_inside_its_own_box(
            self, client, headers, monkeypatch, tmp_path):
        """Without a path the old route read the largest extract whole, which
        stored corners far beyond any downloaded area."""
        from app.config import settings
        from app.services import map_builds, map_store, region_registry
        monkeypatch.setattr(settings, "map_data_dir", str(tmp_path))
        monkeypatch.setattr(region_registry, "list_active",
                            lambda: [{"id": 7, "status": "installed"}, {"id": 8, "status": "queued"}])
        monkeypatch.setattr(map_builds, "kick", lambda: None)
        marker = map_store.area_dir(7) / "corners.version"
        marker.parent.mkdir(parents=True)
        marker.write_text("1")
        resp = client.post("/maps/poi/streets/reindex", headers=headers)
        assert resp.json() == {"status": "indexing", "areas": 1}
        assert not marker.exists(), "the backfill takes it up again"


class TestCategoriesOnTheMap:
    """A category searched with the map open marks every match in view, as a
    map search does — "campgrounds" is a request to see them, not a list."""

    def test_plurals_and_near_misses_are_still_the_category(self):
        from app.routes.poi.categories import match_category
        assert "camp_site" in match_category("campgrounds")
        assert "fuel" in match_category("gas stations")
        assert "restaurant" in match_category("resteraunts")
        # A name a letter or two off a category stays a name.
        assert match_category("coffee creek") is None

    def test_in_view_returns_everything_of_the_kind_inside_the_box(self, client, headers, db):
        for i in range(15):
            _poi(db, f"Camp {i}", kind="camp_site", lat=40.0 + i * 0.005, lng=-150.25)
        _poi(db, "Far Camp", kind="camp_site", lat=45.0, lng=-150.25)
        _poi(db, "Shell", kind="fuel", lat=40.02, lng=-150.25)
        resp = client.get(f"/maps/poi/search?q=campgrounds&in_view=true&{_BBOX}", headers=headers)
        body = resp.json()
        assert body["category"] == "campgrounds"
        names = _texts(resp)
        assert len(names) == 15
        assert "Far Camp" not in names and "Shell" not in names

    def test_every_branch_of_a_chain_is_marked(self, client, headers, db):
        for i in range(5):
            _poi(db, "Shell", kind="fuel", lat=40.0 + i * 0.01, lng=-150.25)
        resp = client.get(f"/maps/poi/search?q=gas&in_view=true&{_BBOX}", headers=headers)
        assert len(resp.json()["features"]) == 5

    def test_a_name_search_says_it_is_not_a_category(self, client, headers, db):
        _poi(db, "Granite Peak", kind="peak")
        resp = client.get(f"/maps/poi/search?q=Granite%20Peak&in_view=true&{_BBOX}", headers=headers)
        assert "category" not in resp.json()
