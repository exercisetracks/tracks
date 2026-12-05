# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Where a long trail's emblem badges go, and from which zoom each shows.

The rule this replaced halved a trail's badges only every second zoom, while
each zoom out halves the ground a pixel covers: zoomed out, a trail became a
string of overlapping shields. These pin a trail's badges to one spacing on
screen at every zoom. The trails are invented, out in the open ocean."""

from app.services.route_hierarchy import (
    BADGE_FULL_ZOOM, BADGE_MIN_ZOOM, _badge_points, _badge_spacing_m,
)
from app.services.route_geometry import _coords_length_m


def _meridian(lat0: float, km: float, lng: float = -150.0, step_km: float = 0.5) -> list[list[float]]:
    """A straight run north along a meridian, a vertex every `step_km`."""
    n = int(km / step_km)
    return [[lng, lat0 + i * step_km / 111.32] for i in range(n + 1)]


def _shown(badges, zoom):
    return [(pt, props) for pt, props, _ in badges if props["tier"] <= zoom]


def _along_km(run, pt) -> float:
    """How far along `run` a badge sits, by the vertex it was placed on."""
    k = next(i for i, c in enumerate(run) if abs(c[0] - pt.x) < 1e-9 and abs(c[1] - pt.y) < 1e-9)
    return _coords_length_m(run[:k + 1]) / 1000 if k else 0.0


def test_a_trail_keeps_one_badge_spacing_at_every_zoom():
    """Zoomed out, the badges were some 30 px apart: zoom 5 showed every
    eighth, where keeping pace with the map takes every sixty-fourth."""
    run = _meridian(-20.0, 4000)
    badges = _badge_points([run], {})
    for zoom in range(BADGE_MIN_ZOOM, BADGE_FULL_ZOOM + 1):
        at = sorted(_along_km(run, pt) for pt, _ in _shown(badges, zoom))
        gaps = [b - a for a, b in zip(at, at[1:])]
        want = _badge_spacing_m(zoom) / 1000
        assert gaps and all(0.95 * want <= g <= 1.05 * want for g in gaps), (zoom, min(gaps), max(gaps), want)


def test_no_badge_shows_below_the_lowest_badge_zoom():
    badges = _badge_points([_meridian(-20.0, 4000)], {})
    assert min(props["tier"] for _, props, _ in badges) == BADGE_MIN_ZOOM == 6
    # In the tiles a zoom sooner, to fade in over the zoom before it shows.
    assert all(mz == props["tier"] - 1 for _, props, mz in badges)


def test_zooming_in_only_adds_badges():
    """Each zoom keeps the badges the one before showed, so none jumps."""
    badges = _badge_points([_meridian(-20.0, 800)], {})
    for zoom in range(BADGE_MIN_ZOOM, BADGE_FULL_ZOOM):
        before = {props["bidx"] for _, props in _shown(badges, zoom)}
        after = {props["bidx"] for _, props in _shown(badges, zoom + 1)}
        assert before <= after


def test_a_short_trail_shows_its_badge_once_it_is_big_enough_on_screen():
    """A 30 km trail drawn at zoom 6 is a few pixels long; a badge on it
    there is a shield with no trail under it."""
    assert _badge_points([_meridian(-20.0, 30)], {})[0][1]["tier"] == 9
    assert _badge_points([_meridian(-20.0, 4000)], {})[0][1]["tier"] == BADGE_MIN_ZOOM


def test_a_trail_in_pieces_gets_no_badge_at_each_piece():
    """Gaps in OSM leave a trail in many runs, and each run's start had a
    badge of its own: a cluster wherever the pieces were short."""
    pieces = [_meridian(-20.0 + i * 3 / 111.32, 2) for i in range(50)]  # 50 × 2 km, 1 km apart
    badges = _badge_points(pieces, {})
    assert 8 <= len(badges) <= 10   # 100 km of trail, one each 12 km
