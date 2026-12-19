# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Highway shields in the sprite: every background the style can name exists,
since a name the sprite lacks draws the route number on nothing at all."""

import json
from pathlib import Path

from app.services.sprite_builder import road_shields

STYLE = Path(__file__).resolve().parents[2] / "app" / "static" / "map_style.json"


def _outputs(case):
    """The values a `case` expression can give: each branch's and the fallback."""
    assert case[0] == "case"
    return [*case[2:-1:2], case[-1]]


def test_every_shield_the_style_asks_for_is_in_the_sprite():
    """The style builds the name from the network and the number's length; a
    kind or width it can produce that the builder never drew is a blank shield."""
    layer = next(l for l in json.loads(STYLE.read_text())["layers"] if l["id"] == "road_shields")
    concat = layer["layout"]["icon-image"]
    assert concat[0] == "concat" and concat[1] == "shield-" and concat[3] == "-"
    asked = {f"shield-{k}-{w}" for k in _outputs(concat[2]) for w in _outputs(concat[4])}
    for ratio in (1, 2):
        assert asked <= set(road_shields.shield_images(ratio))


def test_shields_are_drawn_at_their_size_for_each_ratio():
    """A @2x shield drawn at @1x size would print half-size on a dense screen."""
    for ratio in (1, 2):
        for name, im in road_shields.shield_images(ratio).items():
            width = road_shields.WIDTHS[name.rsplit("-", 1)[1]]
            assert im.size == (width * ratio, road_shields.HEIGHT * ratio)
