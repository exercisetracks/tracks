# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The server's maps are an admin's to turn on, add to and rebuild.

Every account uses the maps, but what starts them costs the server: turning
them on fetches about 3.5 GB, a new area is gigabytes more and minutes of
building, and a reindex or a contour rebuild takes its CPU for minutes. Any
signed-in account could start all of it, so a member could fill the admin's
disk. These hold that only an admin can, and that a member still has
everything that only reads what is already there.
"""
import pytest

PASSWORD = "testpass123"
BOX = "-150.30,39.95,-150.15,40.10"


def _bearer(resp):
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


@pytest.fixture
def admin(client):
    return _bearer(client.post("/auth/setup", json={
        "username": "admin", "name": "Admin", "password": PASSWORD,
        "enable_garmin_sync": False}))


@pytest.fixture
def member(client, admin):
    made = client.post("/users/", headers=admin, json={
        "username": "member", "name": "Member", "password": PASSWORD})
    assert made.status_code == 201, made.text
    return _bearer(client.post("/auth/login", json={"username": "member", "password": PASSWORD}))


@pytest.fixture
def started(monkeypatch):
    """What turning maps on starts, recorded instead of downloaded."""
    from app.api import users
    from app.services import global_routes
    calls = []
    monkeypatch.setattr(users, "start_map_download", lambda: calls.append("overview"))
    monkeypatch.setattr(users, "start_dem_download", lambda: calls.append("dem"))
    monkeypatch.setattr(global_routes, "routes_current", lambda: True)
    return calls


class TestTheSwitch:
    def test_a_member_cannot_turn_the_servers_maps_on(self, client, member, started):
        """It starts the planet's overviews downloading onto the admin's disk."""
        resp = client.patch("/users/me/settings", headers=member, json={"map_enabled": True})

        assert resp.status_code == 403
        assert started == []
        body = client.get("/users/me/settings", headers=member).json()
        assert body["map_enabled"] is False
        assert body["maps_on"] is False

    def test_a_member_saving_a_whole_form_is_not_refused(self, client, member, started):
        """A form sends every field back, the switch included. The value it
        already had is not a change, or a member could never save anything."""
        resp = client.patch("/users/me/settings", headers=member,
                            json={"map_enabled": False, "weather_enabled": False})

        assert resp.status_code == 200, resp.text
        assert resp.json()["weather_enabled"] is False

    def test_the_admins_switch_turns_the_maps_on_for_every_account(
            self, client, admin, member, started):
        """A member's own switch stays off; maps_on is what their clients go by,
        so the map opens for them as soon as the admin's is on."""
        resp = client.patch("/users/me/settings", headers=admin, json={"map_enabled": True})

        assert resp.status_code == 200, resp.text
        assert started == ["overview", "dem"]
        body = client.get("/users/me/settings", headers=member).json()
        assert body["maps_on"] is True
        assert body["map_enabled"] is False


class TestServerJobs:
    @pytest.fixture(autouse=True)
    def jobs(self, tmp_path, monkeypatch):
        """Stand-ins for every job below. Should a gate ever go missing, the
        job must start here and not on real map data: the suite runs in the
        development backend container, whose /map-data is the developer's,
        and a contour rebuild there runs for as long as the whole DEM takes."""
        from app.config import settings
        from app.routes import contours, gnis
        from app.services import map_builds, poi_indexer
        ran = []
        monkeypatch.setattr(settings, "map_data_dir", str(tmp_path))
        monkeypatch.setattr(settings, "pmtiles_source_url", "")
        monkeypatch.setattr(contours, "regenerate_contours", lambda: ran.append("contours") or True)
        monkeypatch.setattr(gnis, "download_gnis_zip", lambda: ran.append("gnis"))
        monkeypatch.setattr(poi_indexer, "full_reindex", lambda: ran.append("pois"))
        monkeypatch.setattr(map_builds, "kick", lambda: ran.append("queue"))
        return ran

    @pytest.mark.parametrize("method,path", [
        ("get", f"/maps/regions/estimate?bbox={BOX}"),
        ("post", "/contours/regenerate"),
        ("post", "/maps/gnis/download"),
        ("post", "/maps/poi/reindex"),
        ("post", "/maps/poi/streets/reindex"),
        ("post", "/maps/basemap/reset"),
    ])
    def test_a_member_cannot_start_one(self, client, member, jobs, method, path):
        """Each fetches or rebuilds for the whole server. The estimate is only
        sizing, but it reads the remote sources and exists to start a download."""
        assert getattr(client, method)(path, headers=member).status_code == 403
        assert jobs == []

    def test_a_member_still_reads_what_is_there(self, client, member):
        """Using the maps is every account's: the areas, the search."""
        assert client.get("/maps/regions", headers=member).status_code == 200
        assert client.get("/maps/poi/search?q=spring", headers=member).status_code == 200
