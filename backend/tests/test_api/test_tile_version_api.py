# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Who may ask /tiles/version.

Its `cells` list every z8 cell the server holds map data in. Open to anyone
who could reach the server, as the tiles are, one request said where the
household had downloaded its areas, which is roughly where its people live."""

import pytest

from app.config import settings
from app.services import region_registry


@pytest.fixture
def map_dir(tmp_path, monkeypatch):
    """An empty map volume of the test's own: the route writes the manifest
    when there is none, and the real one is this machine's."""
    monkeypatch.setattr(settings, "map_data_dir", str(tmp_path))
    monkeypatch.setattr(region_registry, "list_active", lambda: [])
    return tmp_path


def _admin(client):
    r = client.post("/auth/setup", json={"username": "admin", "name": "Admin",
                                         "password": "testpass123", "enable_garmin_sync": False})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_the_tile_versions_need_a_sign_in(client, user, map_dir):
    headers = _admin(client)
    assert client.get("/tiles/version").status_code == 401
    resp = client.get("/tiles/version", headers=headers)
    assert resp.status_code == 200, resp.text
    assert "cells" in resp.json()


def test_before_setup_the_map_still_has_its_versions(client, user, map_dir):
    """Until the admin sets a password the server is open (auth.require_auth),
    and the map shown during setup reads its versions like any other page."""
    assert client.get("/tiles/version").status_code == 200
