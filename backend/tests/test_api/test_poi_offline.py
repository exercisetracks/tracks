# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""GET /maps/poi/offline — the compact export a phone downloads once and
searches locally, with no server to ask a live question of afterwards.

Deliberately not exercising ranking or bias the way `test_api`'s (absent)
`/search` coverage would: this endpoint returns everything that matches the
bbox and the same coarse filters `/features` already applies, and leaves
scoring to the phone. The tests that matter are about what gets left in or
out of that export, and about the size guard that keeps a phone from asking
for a state at once (it asks in pieces instead).
"""
import pytest

from app.models.poi_search import PoiSearch


@pytest.fixture
def headers(client):
    resp = client.post("/auth/setup", json={
        "username": "admin", "name": "Admin", "password": "testpass123",
        "enable_garmin_sync": False,
    })
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


_next_id = iter(range(1, 10_000))


def _poi(db, name="Spring", kind="spring", lat=40.0, lng=-150.0, min_zoom=12, kind_detail=None):
    # An explicit id, from a counter: the tests compare against each row's own
    # id, so any unique value serves.
    row = PoiSearch(id=next(_next_id), name=name, kind=kind, kind_detail=kind_detail,
                    lat=lat, lng=lng, min_zoom=min_zoom)
    db.add(row)
    db.flush()
    return row


class TestOfflinePoi:
    def test_returns_points_inside_the_bbox(self, client, headers, db):
        inside = _poi(db, name="Crescent Lake", lat=39.65, lng=-150.5)
        db.commit()

        resp = client.get("/maps/poi/offline?bbox=-150.6,39.6,-150.4,39.7", headers=headers)

        assert resp.status_code == 200, resp.text
        points = resp.json()["points"]
        assert [p["id"] for p in points] == [inside.id]
        assert points[0]["name"] == "Crescent Lake"

    def test_excludes_points_outside_the_bbox(self, client, headers, db):
        _poi(db, name="Far Away", lat=10.0, lng=10.0)
        db.commit()

        resp = client.get("/maps/poi/offline?bbox=-150.6,39.6,-150.4,39.7", headers=headers)

        assert resp.json()["points"] == []

    def test_excludes_blank_names(self, client, headers, db):
        # An unlabelled point — a met tower, a substation — can never be typed
        # to in a text search, so exporting it is only ever wasted bandwidth.
        _poi(db, name="", lat=39.65, lng=-150.5)
        named = _poi(db, name="Trailhead", lat=39.65, lng=-150.5)
        db.commit()

        resp = client.get("/maps/poi/offline?bbox=-150.6,39.6,-150.4,39.7", headers=headers)

        assert [p["id"] for p in resp.json()["points"]] == [named.id]

    def test_excludes_administrative_and_place_label_kinds(self, client, headers, db):
        # Same exclusion /features applies: these are basemap label furniture,
        # not something a person is searching an app for.
        _poi(db, name="Pine County", kind="county", lat=39.65, lng=-150.5)
        _poi(db, name="Fairview", kind="locality", lat=39.65, lng=-150.5)
        real = _poi(db, name="Hollowbrook Trailhead", kind="trailhead", lat=39.65, lng=-150.5)
        db.commit()

        resp = client.get("/maps/poi/offline?bbox=-150.6,39.6,-150.4,39.7", headers=headers)

        assert [p["id"] for p in resp.json()["points"]] == [real.id]

    def test_a_detail_is_sent_only_where_it_says_more_than_the_kind(self, client, headers, db):
        """"pizza" is a category the phone can only match on kind_detail; but
        GNIS's "Summit" under "peak" says nothing new, and sending it on
        every row would nearly double the export for nothing."""
        pizza = _poi(db, name="Slice", kind="restaurant", kind_detail="pizza", lat=39.65, lng=-150.5)
        peak = _poi(db, name="Bald Top", kind="peak", kind_detail="Peak", lat=39.65, lng=-150.5)
        db.commit()

        resp = client.get("/maps/poi/offline?bbox=-150.6,39.6,-150.4,39.7", headers=headers)

        by_id = {p["id"]: p for p in resp.json()["points"]}
        assert by_id[pizza.id]["detail"] == "pizza"
        assert "detail" not in by_id[peak.id]

    def test_the_category_table_comes_with_the_points(self, client, headers):
        """Offline, the phone reads "cafes" from this rather than from a copy
        of its own, which would drift from the server's the first time a
        phrase was added to one and not the other."""
        body = client.get("/maps/poi/offline?bbox=-150.6,39.6,-150.4,39.7", headers=headers).json()

        assert body["categories"]["coffee"] == ["cafe", "coffee_shop"]
        assert "nearest" in body["filler"]

    def test_the_street_corners_in_the_box_come_with_the_points(self, client, headers, db):
        """Offline, "High St and Monroe Ave" can only be found from a copy on
        the phone; a corner outside the box belongs to another download."""
        from app.models.streets import StreetJunction
        db.add(StreetJunction(id=5, lat=39.65, lng=-150.5, names=["High Street", "Monroe Avenue"],
                              tokens=["high", "monroe"]))
        db.add(StreetJunction(id=6, lat=10.0, lng=-160.0, names=["Far Road", "Away Lane"], tokens=["far", "away"]))
        db.commit()
        body = client.get("/maps/poi/offline?bbox=-150.6,39.6,-150.4,39.7", headers=headers).json()

        assert body["corners"] == [{"id": 5, "lat": 39.65, "lng": -150.5,
                                    "names": ["High Street", "Monroe Avenue"]}]

    def test_the_house_numbers_in_the_box_come_with_the_points(self, client, headers, db):
        """Offline, "123 Maple Street" can only be found from a copy on the phone."""
        from app.models.streets import StreetAddress
        db.add(StreetAddress(id=8, number="123", street="Maple Street", tokens=["maple"],
                             city="Fairview", lat=39.65, lng=-150.5))
        db.add(StreetAddress(id=10, number="9", street="Far Road", tokens=["far"], lat=10.0, lng=-160.0))
        db.commit()
        body = client.get("/maps/poi/offline?bbox=-150.6,39.6,-150.4,39.7", headers=headers).json()

        assert body["addresses"] == [{"id": 8, "n": "123", "s": "Maple Street", "c": "Fairview",
                                      "lat": 39.65, "lng": -150.5}]

    def test_an_area_still_indexing_is_reported_as_pending(self, client, headers, tmp_path, monkeypatch):
        """A phone that kept a half-indexed export as complete would never
        ask for the rest: it is told to ask again."""
        from shapely.geometry import box

        from app.services import map_builds, map_store, region_registry
        monkeypatch.setattr(region_registry, "list_active", lambda: [{"id": 1, "status": "installed"}])
        monkeypatch.setattr(region_registry, "region_geom", lambda r: box(-151, 39, -150, 40))
        monkeypatch.setattr(map_store, "area_dir", lambda rid: tmp_path)
        url = "/maps/poi/offline?bbox=-150.6,39.6,-150.4,39.7"

        assert client.get(url, headers=headers).json()["pending"] is True
        for name, (version, _build) in map_builds.AREA_INDEXES.items():
            (tmp_path / f"{name}.version").write_text(str(version))
        assert client.get(url, headers=headers).json()["pending"] is False
        assert client.get("/maps/poi/offline?bbox=10,10,11,11", headers=headers).json()["pending"] is False

    def test_rejects_an_area_too_large_to_export(self, client, headers):
        resp = client.get("/maps/poi/offline?bbox=-155,35,-145,45", headers=headers)
        assert resp.status_code == 400

    def test_rejects_a_malformed_bbox(self, client, headers):
        resp = client.get("/maps/poi/offline?bbox=not,a,bbox", headers=headers)
        assert resp.status_code == 400

    def test_requires_authentication(self, client, headers):
        # `headers` still runs setup, taking the app out of open-access mode —
        # a request with none of its own must then be refused.
        resp = client.get("/maps/poi/offline?bbox=-150.6,39.6,-150.4,39.7")
        assert resp.status_code == 401


class TestOfflineRanges:
    """GET /maps/poi/offline/ranges: the Census Bureau's blocks, a page at a
    time, for the phone's offline address search."""

    def _block(self, db, street, lat, lng, left=None, right=None):
        from app.models.streets import AddressRange
        from app.services.address_ranges import encode_line
        row = AddressRange(street=street, tokens=[street.split()[0].lower()],
                           line=encode_line([(lng, lat), (lng, lat + 0.001)]), lat=lat, lng=lng)
        for side, numbers in (("left", left), ("right", right)):
            if numbers:
                first, last, parity = numbers
                setattr(row, f"{side}_from", first)
                setattr(row, f"{side}_to", last)
                setattr(row, f"{side}_parity", parity)
        db.add(row)
        db.flush()
        return row

    def test_the_blocks_in_the_box_come_a_page_at_a_time(self, client, headers, db, monkeypatch):
        """A state's blocks run past a million: no request holds them all,
        and each page starts after the last id the one before sent."""
        from app.routes.poi import endpoints
        monkeypatch.setattr(endpoints, "_RANGES_PAGE", 2)
        ids = [self._block(db, name, 39.65, -150.5, left=(1, 99, "O")).id
               for name in ("Juniper Ln", "Alder Ct", "Maple St")]
        self._block(db, "Far Rd", 10.0, -160.0, left=(1, 99, "O"))
        db.commit()
        url = "/maps/poi/offline/ranges?bbox=-150.6,39.6,-150.4,39.7"

        first = client.get(url, headers=headers).json()
        second = client.get(f"{url}&after={first['next']}", headers=headers).json()

        assert [r["id"] for r in first["ranges"]] == ids[:2] and first["next"] == ids[1]
        assert [r["id"] for r in second["ranges"]] == ids[2:] and second["next"] is None

    def test_each_block_carries_its_line_and_only_the_sides_with_numbers(self, client, headers, db):
        from app.services.address_ranges import decode_line
        self._block(db, "Juniper Ln", 39.65, -150.5, right=(198, 100, "E"))
        self._block(db, "Alder Ct", 39.66, -150.5, left=(1, 9, None))
        db.commit()

        body = client.get("/maps/poi/offline/ranges?bbox=-150.6,39.6,-150.4,39.7", headers=headers).json()

        juniper, alder = body["ranges"]
        assert {k: v for k, v in juniper.items() if k not in ("id", "l")} == {
            "s": "Juniper Ln", "lat": 39.65, "lng": -150.5, "rf": 198, "rt": 100, "rp": "E"}
        assert decode_line(juniper["l"]) == [(-150.5, 39.65), (-150.5, 39.651)]
        assert (alder["lf"], alder["lt"]) == (1, 9) and "lp" not in alder and "rf" not in alder

    def test_rejects_an_area_too_large_to_export(self, client, headers):
        resp = client.get("/maps/poi/offline/ranges?bbox=-155,35,-145,45", headers=headers)
        assert resp.status_code == 400

    def test_requires_authentication(self, client, headers):
        resp = client.get("/maps/poi/offline/ranges?bbox=-150.6,39.6,-150.4,39.7")
        assert resp.status_code == 401
