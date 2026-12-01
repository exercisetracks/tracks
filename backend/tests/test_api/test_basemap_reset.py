# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Deleting the basemap so a broken one can be fetched again."""
import pytest

from app.config import settings
from app.routes.regions import crud


@pytest.fixture
def map_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "map_data_dir", str(tmp_path))
    for name in ("planet_basemap.pmtiles", "master_overlay.pmtiles"):
        (tmp_path / name).write_bytes(b"x")
    (tmp_path / "fonts").mkdir()
    (tmp_path / "fonts" / "keep.pbf").write_bytes(b"x")
    monkeypatch.setattr(crud.region_registry, "list_active", lambda: [])
    # The tracker's state file is the real /map-data one (its path is fixed at
    # import), so a basemap downloading on this machine would make these 409.
    monkeypatch.setattr(crud.global_download_tracker, "get_all", lambda: [])
    monkeypatch.setattr("app.services.map_store.write_reload_trigger", lambda: None)
    monkeypatch.setattr("app.services.map_builds.kick", lambda: None)
    started = []
    monkeypatch.setattr("app.services.global_overview.start_map_download", lambda: started.append("map"))
    monkeypatch.setattr("app.services.global_dem.start_dem_download", lambda: started.append("dem"))
    monkeypatch.setattr("app.services.global_routes.start_global_routes_build", lambda: started.append("routes"))
    monkeypatch.setattr("app.services.global_routes.supersede_global_routes_build",
                        lambda rebuild: started.append(("stop routes", rebuild)))
    return tmp_path, started


def _admin(client):
    r = client.post("/auth/setup", json={"username": "admin", "name": "Admin",
                                         "password": "testpass123", "enable_garmin_sync": False})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_the_tiles_go_and_the_styles_assets_stay(client, user, db, map_dir):
    path, _ = map_dir
    resp = client.post("/maps/basemap/reset", headers=_admin(client))
    assert resp.status_code == 200, resp.text
    assert not (path / "planet_basemap.pmtiles").exists()
    assert not (path / "master_overlay.pmtiles").exists()
    assert (path / "fonts" / "keep.pbf").exists()


def test_with_downloads_on_the_basemap_is_fetched_again(client, user, db, map_dir):
    _, started = map_dir
    headers = _admin(client)
    from app.models.user_settings import UserSettings
    db.query(UserSettings).first().map_enabled = True
    db.commit()
    assert client.post("/maps/basemap/reset", headers=headers).json()["redownloading"] is True
    assert "map" in started


def test_every_archive_it_deletes_is_built_again(client, user, db, map_dir):
    """The reset deletes the long-trail overview with the rest of the basemap,
    and it was once left for the next restart to rebuild: long trails vanished
    and every route tile 404'd, while the download list still showed the old
    build as complete."""
    _, started = map_dir
    headers = _admin(client)
    from app.models.user_settings import UserSettings
    db.query(UserSettings).first().map_enabled = True
    db.commit()
    client.post("/maps/basemap/reset", headers=headers)
    assert "routes" in started


def test_it_is_refused_while_a_download_is_running(client, user, db, map_dir, monkeypatch):
    monkeypatch.setattr(crud.region_registry, "list_active",
                        lambda: [{"id": 1, "status": "downloading", "bbox": [0, 0, 1, 1]}])
    assert client.post("/maps/basemap/reset", headers=_admin(client)).status_code == 409


def test_a_long_trail_build_is_stopped_not_waited_for(client, user, db, map_dir, monkeypatch):
    """The overview crawls for an hour or more on a fresh install, and the
    reset was refused all that time: "delete all map data" did nothing."""
    _, started = map_dir
    monkeypatch.setattr(crud.global_download_tracker, "get_all",
                        lambda: [{"id": "routes", "status": "downloading"}])
    resp = client.post("/maps/basemap/reset", headers=_admin(client))
    assert resp.status_code == 200, resp.text
    assert ("stop routes", False) in started


def test_a_basemap_download_still_refuses_it(client, user, db, map_dir, monkeypatch):
    monkeypatch.setattr(crud.global_download_tracker, "get_all",
                        lambda: [{"id": "overview", "status": "downloading"}])
    assert client.post("/maps/basemap/reset", headers=_admin(client)).status_code == 409
