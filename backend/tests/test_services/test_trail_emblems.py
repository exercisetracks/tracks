# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Long-trail emblems in the sprite: one for every trail, so the map names
them and a phone carries them offline in its assets pack."""

import pytest
from PIL import Image

from app.config import settings
from app.services.sprite_builder import builder, emblems
from app.services.trail_registry import TRAILS


@pytest.fixture
def logos(monkeypatch, tmp_path):
    """An empty bundled set and an empty admin folder."""
    bundled = tmp_path / "bundled"
    bundled.mkdir()
    monkeypatch.setattr(emblems, "_BUNDLED", bundled)
    monkeypatch.setattr(settings, "map_data_dir", str(tmp_path / "map-data"))
    admin = tmp_path / "map-data" / "trail_logos"
    admin.mkdir(parents=True)
    return bundled, admin


def _png(path, color):
    Image.new("RGBA", (96, 96), color).save(path)


def test_every_trail_has_an_emblem_at_both_sizes(logos):
    """A trail with none drew no badge at all on the phone away from its server."""
    for ratio in (1, 2):
        images = emblems.emblem_images(ratio)
        assert set(images) == {f"traillogo-{t.id}" for t in TRAILS}
        assert {im.size for im in images.values()} == {(emblems.EMBLEM_PX * ratio,) * 2}


def test_a_trail_with_a_logo_is_drawn_with_it(logos):
    """The shield is for trails with no logo of their own."""
    bundled, _ = logos
    _png(bundled / "ct.png", (255, 0, 0, 255))
    ct = emblems.emblem_images(1)["traillogo-ct"]
    assert ct.getpixel((16, 16)) == (255, 0, 0, 255)


def test_the_admins_logo_wins_over_the_bundled_one(logos):
    """An admin replaces a logo without waiting for a release."""
    bundled, admin = logos
    _png(bundled / "ct.png", (255, 0, 0, 255))
    _png(admin / "ct.png", (0, 0, 255, 255))
    assert emblems.emblem_images(1)["traillogo-ct"].getpixel((16, 16)) == (0, 0, 255, 255)


def test_a_logo_added_later_rebuilds_the_sprite(logos, monkeypatch, tmp_path):
    """The sheet is rebuilt only when its version changes; a logo dropped in
    by an admin has to change it, or it would never appear."""
    _, admin = logos
    sd = tmp_path / "sprite"
    sd.mkdir()
    monkeypatch.setattr(builder, "_sprite_dir", lambda: sd)
    for name in builder.SHEET_FILES:
        (sd / name).write_text("x")
    (sd / f"{builder.SPRITE_NAME}.version").write_text(builder._wanted_version())
    assert builder._is_current()
    _png(admin / "pct.png", (0, 0, 255, 255))
    assert not builder._is_current()


def test_a_path_cannot_be_asked_for_as_a_trail_id(logos):
    """A trail id becomes a file name."""
    for bad in ("../secrets", "CT", "ct.png", ""):
        assert emblems.logo_path(bad) is None
