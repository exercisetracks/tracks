# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Open on phone: a route planned on the web reaches the phone as a setting.

The phone offers it once and then clears it, so the stops are not kept; both
halves of that ride on ordinary settings sync, which is what these hold to.
"""
from app.models.user_settings import UserSettings

from .helpers import Phone, pull_all, push, setup_admin

# A stop with no name is sent without one: the update drops nulls.
ROUTE = {
    "stops": [{"lng": 10.0, "lat": 45.0, "name": "Trailhead"}, {"lng": 10.1, "lat": 45.05}],
    "mode": "hiking",
    "allow_4x4": False,
    "at": 1_700_000_000_000,
}


def _pulled_route(client, h):
    changes, _ = pull_all(client, h)
    settings = [c for c in changes if c["entity"] == "settings" and "phone_route" in c["fields"]]
    return settings[-1]["fields"]["phone_route"][0] if settings else None


def test_a_route_sent_from_the_web_is_pulled_by_the_phone(client, db):
    """The whole offer arrives as one map, stops and mode together."""
    h = setup_admin(client)
    resp = client.patch("/users/me/settings", headers=h, json={"phone_route": ROUTE})
    assert resp.status_code == 200, resp.text
    assert resp.json()["phone_route"] == ROUTE
    assert _pulled_route(client, h) == ROUTE


def test_the_phone_clears_an_offer_it_has_taken(client, db):
    """A cleared offer must not come back: the web reads it as gone."""
    h = setup_admin(client)
    client.patch("/users/me/settings", headers=h, json={"phone_route": ROUTE})
    phone = Phone("c" * 16)
    uid = db.query(UserSettings).one().uid
    result = push(client, h, phone.change("settings", uid=uid, phone_route=None))
    assert all(r["status"] == "applied" for r in result["results"]), result
    assert client.get("/users/me/settings", headers=h).json()["phone_route"] is None


def test_the_web_can_take_an_offer_back(client, db):
    """A null from the web clears it too, rather than being read as 'not sent'."""
    h = setup_admin(client)
    client.patch("/users/me/settings", headers=h, json={"phone_route": ROUTE})
    resp = client.patch("/users/me/settings", headers=h, json={"phone_route": None})
    assert resp.json()["phone_route"] is None


def test_a_malformed_route_is_refused():
    """The phone acts on what it pulls; a mode it has no profile for, one stop,
    or a stop off the earth would reach it as an offer it cannot route."""
    from pydantic import ValidationError

    from app.schemas.user_settings import UserSettingsUpdate

    bad = [
        {**ROUTE, "mode": "boat"},
        {**ROUTE, "stops": ROUTE["stops"][:1]},
        {**ROUTE, "stops": [{"lng": 200.0, "lat": 45.0}, ROUTE["stops"][1]]},
        {**ROUTE, "extra": 1},
    ]
    for route in bad:
        try:
            UserSettingsUpdate(phone_route=route)
        except ValidationError:
            continue
        raise AssertionError(f"accepted {route}")
