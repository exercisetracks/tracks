# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Cutting a long trail into its official segments.

The ways here are invented lines in the open Pacific, running north along
one meridian: 0.01° of latitude is about 1.1 km.
"""

import pytest

from app.services.trail_segments import Stop, cut, label, section_id

LNG = -150.0


def _line(lat0, lat1, lng=LNG, step=0.005):
    n = round(abs(lat1 - lat0) / step)
    return [(lng, lat0 + (lat1 - lat0) * i / n) for i in range(n + 1)]


def _stops(*places, unit_ref=True):
    """A stop every 0.10° from 40.00, named as given; the last ends the trail."""
    return tuple(Stop(str(i + 1) if unit_ref else None, p, 40.0 + 0.1 * i, LNG)
                 for i, p in enumerate(places))


def _main(sections):
    return [s for s in sections if not s["alternate"]]


def test_a_trail_is_cut_at_its_stops_in_order():
    """The CT is 28 segments; the build listed what OSM had, which was not
    them."""
    ways = [(_line(40.0, 40.3), "Test Trail")]
    secs = cut("tt", ways, _stops("Ashby", "Fairview", "Lone Pine", "End"), "Segment")
    assert [s["id"] for s in secs] == ["tt-1", "tt-2", "tt-3"]
    assert [s["name"] for s in secs] == ["Segment 1 · Ashby to Fairview",
                                         "Segment 2 · Fairview to Lone Pine",
                                         "Segment 3 · Lone Pine to End"]
    for s in secs:
        assert s["mapped"] and not s["alternate"]
        assert s["distance_m"] == pytest.approx(11054, rel=0.02)


def test_the_official_route_is_followed_where_a_shorter_alternate_runs_beside_it():
    """The CDT's Gila River route is shorter than the main line it bypasses,
    and a plain shortest path took it as the segment."""
    detour = [(LNG, 40.0), *[(LNG + 0.03, 40.0 + 0.01 * i) for i in range(1, 10)], (LNG, 40.1)]
    ways = [(detour, "TT - Main Section"), (_line(40.0, 40.1), "Shortcut Route"),
            (_line(40.1, 40.2), "TT - Main Section")]
    secs = cut("tt", ways, _stops("Ashby", "Fairview", "End"), "", main=r"Main Section$")
    first = _main(secs)[0]
    assert first["distance_m"] > 12000, "took the shortcut"
    alts = [s for s in secs if s["alternate"]]
    assert [a["name"] for a in alts] == ["Alternate · Shortcut Route"]


def test_a_gap_in_the_mapping_is_crossed_but_not_counted():
    """A few kilometres missing from OSM split a section in two, and the
    whole rest of the trail went unlisted."""
    ways = [(_line(40.0, 40.08), "Test Trail"), (_line(40.12, 40.2), "Test Trail")]
    secs = cut("tt", ways, _stops("Ashby", "Fairview", "End"), "")
    assert all(s["mapped"] for s in secs)
    total = sum(s["distance_m"] for s in secs)
    assert total == pytest.approx(16 * 1105.4, rel=0.03), "the bridged gap was counted as trail"


def test_a_segment_not_in_openstreetmap_is_listed_unmapped_in_its_place():
    """The Hayduke's first eight sections are not mapped; leaving them out
    made a 14-section trail read as six."""
    stops = (Stop("1", "Arches", title="Arches"), Stop("2", "Ashby", 40.0, LNG),
             Stop("3", "Fairview", 40.1, LNG), Stop(None, "End", 40.2, LNG))
    secs = cut("hd", [(_line(40.0, 40.2), "Test Trail")], stops, "Section")
    assert [(s["id"], s["mapped"]) for s in secs] == [("hd-1", False), ("hd-2", True), ("hd-3", True)]
    assert secs[0]["runs"] == [] and secs[0]["distance_m"] == 0


def test_an_isolated_piece_holding_an_unmapped_segments_end_is_that_segment():
    """The Hayduke's last section is mapped only inside Zion, too far from the
    rest to bridge; it was listed as an alternate instead of as section 14."""
    ways = [(_line(40.0, 40.1), "Test Trail"), (_line(40.5, 40.6), "Test Trail")]
    stops = (Stop("1", "Ashby", 40.0, LNG), Stop("2", "Fairview", 40.1, LNG),
             Stop(None, "End", 40.6, LNG))
    secs = cut("tt", ways, stops, "")
    assert [s["mapped"] for s in secs] == [True, True]
    assert not any(s["alternate"] for s in secs)
    assert secs[1]["distance_m"] == pytest.approx(11054, rel=0.03)


def test_a_short_spur_of_the_trail_itself_is_not_an_alternate():
    """Side trails to trailheads, mapped in the trail's own relation, listed
    the CT with a dozen one-kilometre "alternates"."""
    spur = [(LNG, 40.05), (LNG + 0.03, 40.05)]
    ways = [(_line(40.0, 40.1), "Test Trail"), (spur, "Test Trail")]
    secs = cut("tt", ways, _stops("Ashby", "End"), "")
    assert not any(s["alternate"] for s in secs)


def test_an_alternate_is_named_by_the_registry_point_on_it():
    from app.services.trail_registry import Alt
    branch = [(LNG, 40.02), (LNG + 0.04, 40.05), (LNG, 40.08)]
    ways = [(_line(40.0, 40.1), "Test Trail"), (branch, "Test Trail 2")]
    secs = cut("tt", ways, _stops("Ashby", "End"), "",
               alternates=(Alt("River Route", 40.05, LNG + 0.04),))
    assert [s["name"] for s in secs if s["alternate"]] == ["Alternate · River Route"]


def test_an_alternate_with_only_a_code_for_a_name_is_named_for_where_it_is():
    """CDT alternates came out as "Alternate · CDT jefGH"."""
    branch = [(LNG, 40.005), (LNG + 0.03, 40.015), (LNG, 40.025)]
    ways = [(_line(40.0, 40.2), "TT - Main"), (branch, "TT jefGH")]
    secs = cut("tt", ways, (*_stops("Ashby"), Stop(None, "End", 40.2, LNG)), "", main=r"Main$", alt_strip=r"^TT\s*")
    assert [s["name"] for s in secs if s["alternate"]] == ["Alternate · near Ashby"]


@pytest.mark.parametrize("stop,expect", [
    (Stop("C", "Ashland", group="Oregon"), "pct-oregon-c"),
    (Stop("5", "Kenosha Pass"), "pct-5"),
    (Stop(None, "Lordsburg", group="New Mexico"), "pct-3"),
])
def test_section_ids_are_unique_where_letters_repeat(stop, expect):
    """California and Oregon both have a Section C; both were "pct-c"."""
    assert section_id("pct", stop, 2) == expect


def test_every_trail_is_labelled_in_one_style():
    assert label(Stop("A", "Campo", group="California", title=None), Stop("B", "Warner Springs"),
                 "Section") == "California Section A · Campo to Warner Springs"
    assert label(Stop("1", "Sierra Vista", title="Huachuca Mountains"), None,
                 "Passage") == "Passage 1 · Huachuca Mountains"
    assert label(Stop(None, "Lordsburg", group="New Mexico"), Stop(None, "Silver City"),
                 "") == "New Mexico · Lordsburg to Silver City"
