# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Trail emblems: bundled with the image, overridable by the admin."""

import pytest
from fastapi import HTTPException

from app.config import settings
from app.routes import trail_logos


@pytest.fixture
def dirs(monkeypatch, tmp_path):
    bundled = tmp_path / "bundled"
    bundled.mkdir()
    monkeypatch.setattr(trail_logos, "_BUNDLED", bundled)
    monkeypatch.setattr(settings, "map_data_dir", str(tmp_path / "map-data"))
    (bundled / "ct.png").write_bytes(b"bundled")
    (bundled / "pct.png").write_bytes(b"bundled")
    return bundled, tmp_path / "map-data" / "trail_logos"


def test_a_logo_added_in_a_release_reaches_an_existing_install(dirs):
    """Logos were copied into map-data only while it was empty, so an
    install that had the first seven never received another."""
    _, override = dirs
    override.mkdir(parents=True)
    (override / "at.png").write_bytes(b"admin")
    assert trail_logos.list_trail_logos() == {"ids": ["at", "ct", "pct"]}
    assert trail_logos.logo_path("ct").read_bytes() == b"bundled"


def test_the_admins_copy_wins(dirs):
    _, override = dirs
    override.mkdir(parents=True)
    (override / "ct.png").write_bytes(b"admin")
    assert trail_logos.logo_path("ct").read_bytes() == b"admin"


@pytest.mark.parametrize("bad", ["../secrets", "ct.png", ".hidden", "CT", ""])
def test_an_id_that_is_not_a_trail_slug_never_reaches_the_filesystem(dirs, bad):
    with pytest.raises(HTTPException) as e:
        trail_logos.get_trail_logo(bad)
    assert e.value.status_code == 404


def test_a_trail_without_a_logo_is_a_404_for_the_badge_to_stand_in(dirs):
    with pytest.raises(HTTPException):
        trail_logos.get_trail_logo("hayduke")
