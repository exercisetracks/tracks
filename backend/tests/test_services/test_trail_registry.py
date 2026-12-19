# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The registry of famous trails: one list the tiles, the route index, the
logos and both clients key on."""

import json
import re
from pathlib import Path

import pytest

from app.services import long_trails
from app.services.route_registry import route_identity, trail_for
from app.services.trail_registry import OSM_IDS_PATH, TRAILS
from app.services.trail_segments import section_id


def test_every_trail_id_is_a_unique_slug():
    """The id names the logo file, the route index file and the trail in
    the tiles; the logo route refuses anything but a slug."""
    ids = [t.id for t in TRAILS]
    assert len(ids) == len(set(ids)), f"used twice: {sorted({i for i in ids if ids.count(i) > 1})}"
    for i in ids:
        assert re.fullmatch(r"[a-z0-9][a-z0-9-]{0,40}", i), (
            f"{i!r}: an id is lowercase letters, digits and hyphens, at most 41 long")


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
        found = trail_for(t.name, at=((w + e) / 2, (s + n) / 2))
        assert found is t, (
            f"{t.id}: its name {t.name!r} is taken by " + (f"{found.id!r}, earlier in the list: narrow that "
            "trail's regex or bbox, or this one's name" if found else "no trail: its regex must match its own name"))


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


# ── What a new entry gets wrong ──────────────────────────────────────────────
# Each message says what to change, for someone adding their first trail
# (backend/app/services/long_trails/README.md).

def test_every_trail_box_is_west_south_east_north():
    """A box written latitude first, or with its corners swapped, holds
    none of the trail: the build finds nothing and the trail silently
    never appears."""
    for t in TRAILS:
        w, s, e, n = t.bbox
        assert -180 <= w < e <= 180 and -90 <= s < n <= 90, (
            f"{t.id}: bbox {t.bbox} must be (west, south, east, north), longitude first, "
            "west less than east and south less than north")


def test_every_colour_is_a_hex_colour():
    """The colour is baked into every tile and the sprite; anything but
    #rrggbb draws the line in MapLibre's fallback black."""
    for t in TRAILS:
        assert t.color == "" or re.fullmatch(r"#[0-9a-fA-F]{6}", t.color), (
            f'{t.id}: color {t.color!r} must be "#rrggbb", or "" to have one made from the name')


def test_every_badge_fits_its_shield():
    """The badge's letters shrink at four and are cut off past five."""
    for t in TRAILS:
        assert t.abbr == "" or re.fullmatch(r"[A-Z0-9&-]{2,5}", t.abbr), (
            f'{t.id}: abbr {t.abbr!r} must be 2 to 5 capitals or digits, or "" to have it made from the name')


def test_every_pattern_compiles():
    """Every pattern is compiled when the server starts, so one bad entry
    would stop the whole server, not just its own trail."""
    for t in TRAILS:
        for field in ("regex", "main", "exclude", "alt_strip"):
            pattern = getattr(t, field)
            if pattern:
                try:
                    re.compile(pattern)
                except re.error as e:
                    pytest.fail(f"{t.id}: {field} {pattern!r} is not a valid regular expression ({e})")


def test_every_looked_up_trail_is_still_in_the_registry():
    """A removed trail's relation ids would be fetched by no one, and its
    entry would mislead whoever next reads trail_osm.json; removing a trail
    removes its ids too."""
    ids = {t.id for t in TRAILS}
    orphans = sorted(k for k in json.loads(OSM_IDS_PATH.read_text()) if k not in ids)
    assert orphans == [], f"remove {orphans} from trail_osm.json, or rerun app.scripts.trail_ids"


def test_every_region_file_is_read():
    """A region file left out of long_trails.REGIONS would be a list of
    trails that never reach the map, with nothing to say so."""
    read = {m.__name__.rsplit(".", 1)[1] for m in long_trails.REGIONS}
    files = {p.stem for p in Path(long_trails.__file__).parent.glob("*.py")} - {"__init__", "model"}
    assert files == read, f"add {sorted(files - read)} to REGIONS in long_trails/__init__.py"


def test_every_trail_lies_in_its_regions_bounds():
    """A box written latitude first is still a box, somewhere in the
    ocean: the order check passes it, the build finds nothing there, and the
    trail never appears. The region it was filed under says where it
    should be."""
    for region in long_trails.REGIONS:
        rw, rs, re_, rn = region.BOUNDS
        for t in region.TRAILS:
            w, s, e, n = t.bbox
            assert rw <= w and rs <= s and e <= re_ and n <= rn, (
                f"{t.id}: bbox {t.bbox} is outside {region.__name__.rsplit('.', 1)[1]}'s "
                f"{region.BOUNDS}: is it (west, south, east, north), longitude first, "
                "with western longitudes and southern latitudes negative?")
