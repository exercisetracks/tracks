# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The admin endpoints for the public-lands packs (routes/regions/publiclands.py)."""

import shutil
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.config import settings
from app.routes.regions import publiclands
from app.services import global_download_tracker as tracker_module
from app.services import map_store, region_registry
from app.services import publiclands_packs as plp
from tests.test_services.test_publiclands_packs import make_pack


@pytest.fixture
def packs(tmp_path, monkeypatch):
    """A map directory of its own with the index off, so nothing is fetched,
    and a tracker that writes there rather than into the real /map-data."""
    monkeypatch.setattr(settings, "map_data_dir", str(tmp_path / "map-data"))
    monkeypatch.setattr(settings, "publiclands_index_url", "")
    monkeypatch.setattr(tracker_module, "_STATE_FILE", tmp_path / "download_state.json")
    monkeypatch.setattr(region_registry, "list_active", lambda: [])
    monkeypatch.setattr(map_store, "write_reload_trigger", lambda: None)
    return tmp_path


def _install(packs, region="us"):
    plp.import_dir().mkdir(parents=True, exist_ok=True)
    shutil.copyfile(make_pack(packs / "built" / f"{region}.pmtiles", region),
                    plp.import_dir() / f"{region}.pmtiles")
    plp.ensure_publiclands()


def _admin(client):
    r = client.post("/auth/setup", json={"username": "admin", "name": "Admin",
                                         "password": "testpass123", "enable_garmin_sync": False})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_only_an_admin_can_see_refresh_or_remove_the_packs(packs):
    """The packs are the instance's, shared by every account, and a refresh
    starts downloads of gigabytes: none of it is for any signed-in user."""
    nobody = SimpleNamespace(is_admin=False)
    for call in (lambda: publiclands.publiclands_status(user=nobody),
                 lambda: publiclands.publiclands_refresh(user=nobody),
                 lambda: publiclands.publiclands_remove("us", user=nobody)):
        with pytest.raises(HTTPException) as e:
            call()
        assert e.value.status_code == 403


def test_an_admin_sees_the_installed_packs_and_the_regions_served(client, user, packs):
    """What the settings page needs: what is installed, what the map serves
    from it, and the index's state."""
    _install(packs)
    body = client.get("/maps/publiclands", headers=_admin(client)).json()
    assert [p["region"] for p in body["installed"]] == ["us"]
    assert body["regions"] == ["us"]
    assert body["index_url"] is None and body["offered"] == []


def test_a_refresh_starts_an_explicit_check_in_the_background(client, user, packs, monkeypatch):
    """A refresh can download gigabytes, so it returns at once and the
    progress shows where every map download's does."""
    asked = []
    monkeypatch.setattr(plp, "request_refresh", lambda **kw: asked.append(kw))
    r = client.post("/maps/publiclands/refresh", headers=_admin(client))
    assert r.status_code == 202, r.text
    assert asked == [{"explicit": True}]


def test_removing_a_pack_rebuilds_the_master_without_it(client, user, packs):
    """The pack goes, and so does what the map serves from it; a second
    removal, or one of a region never installed, is a 404."""
    _install(packs)
    headers = _admin(client)
    r = client.delete("/maps/publiclands/us", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json() == {"removed": "us", "regions": []}
    assert not plp.master_path().exists()
    assert client.delete("/maps/publiclands/us", headers=headers).status_code == 404
    assert client.delete("/maps/publiclands/USA", headers=headers).status_code == 404


def test_a_removal_while_a_check_runs_is_a_conflict(client, user, packs):
    """The check may be writing the master; the admin is told to wait rather
    than racing it."""
    _install(packs)
    headers = _admin(client)
    with plp._exclusive():
        assert client.delete("/maps/publiclands/us", headers=headers).status_code == 409
