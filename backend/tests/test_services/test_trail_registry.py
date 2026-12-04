# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The registry of famous trails: one list the tiles, the route index, the
logos and both clients key on."""

import re

import pytest

from app.services.route_registry import route_identity, trail_for
from app.services.trail_registry import TRAILS
from app.services.trail_segments import section_id


def test_every_trail_id_is_a_unique_slug():
    """The id names the logo file, the route index file and the trail in
    the tiles; the logo route refuses anything but a slug."""
    ids = [t.id for t in TRAILS]
    assert len(ids) == len(set(ids))
    for i in ids:
        assert re.fullmatch(r"[a-z0-9][a-z0-9-]{0,40}", i), i


def test_every_section_id_is_unique_within_its_trail():
    for t in TRAILS:
        ids = [section_id(t.id, s, i) for i, s in enumerate(t.stops[:-1])]
        assert len(ids) == len(set(ids)), t.id


def test_a_segmented_trail_ends_on_a_mapped_stop():
    """The last stop is where the trail ends, not a segment; without a
    position the last segment could never be cut."""
    for t in TRAILS:
        if t.stops:
            assert t.stops[-1].lat is not None, t.id


@pytest.mark.parametrize("name,trail_id", [
    ("Pacific Crest Trail", "pct"),
    ("PCT - California Section A", "pct"),
    ("Continental Divide National Scenic Trail - New Mexico Section", "cdt"),
    ("Colorado Trail", "ct"),
    ("Collegiate West", "ct"),
    ("Great Divide Trail", "gdt"),
    ("Hayduke Trail", "hayduke"),
    ("GR 5", "gr5"),
])
def test_a_famous_trails_relations_are_drawn_as_it(name, trail_id):
    assert route_identity(name)["trail_id"] == trail_id


@pytest.mark.parametrize("name", ["Junction Creek Trail", "GR 51", "GR 53", "Alta Via 10",
                                  "Fairview Loop"])
def test_a_route_that_only_contains_a_famous_trails_letters_is_not_it(name):
    """The web matched by substring, and drew "Junction" trails with the
    North Country Trail's logo ("nct" is in it)."""
    ident = route_identity(name)
    assert ident["trail_id"] == ""
    assert ident["color"].startswith("#") and ident["abbr"]


def test_a_curated_trail_keeps_its_own_colour_and_letters():
    t = trail_for("Hayduke Trail")
    assert route_identity("Hayduke Trail")["color"] == t.color
    assert route_identity("Hayduke Trail")["abbr"] == "HDT"


def test_every_trail_is_found_by_its_own_name_in_its_own_box():
    """A trail whose name another trail's pattern caught first would be
    drawn with the other's emblem."""
    for t in TRAILS:
        w, s, e, n = t.bbox
        assert trail_for(t.name, at=((w + e) / 2, (s + n) / 2)) is t, t.id


def test_a_trail_of_the_same_name_elsewhere_is_not_the_famous_one():
    """There is a Foothills Trail in Washington too."""
    assert route_identity("Foothills Trail", at=(-83.0, 35.0))["trail_id"] == "foothills"
    assert route_identity("Foothills Trail", at=(-122.2, 47.1))["trail_id"] == ""


def test_a_known_trail_id_settles_its_identity():
    """The long-trail build knows which curated trail it is drawing; a name
    shared with another must not draw it as that one."""
    assert route_identity("Anything", trail_id="ct")["trail_id"] == "ct"


def test_every_bundled_logo_belongs_to_a_trail():
    """A logo is found by its trail's id; renaming an id would leave the
    logo in the image and the trail with a plain badge."""
    from app.services.sprite_builder.emblems import _BUNDLED
    ids = {t.id for t in TRAILS}
    orphans = sorted(p.stem for p in _BUNDLED.glob("*.png") if p.stem not in ids)
    assert orphans == []
