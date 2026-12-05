# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Where a long trail's emblem badges go, and from which zoom each shows.

Badges were counted along the trail, first halved only every second zoom
out, then every zoom: either way a trail came out with badges crowded on
screen, because its pieces come in the order OSM lists them and badges even
in that order were clumped on the map. These pin a trail's badges to one
spacing on screen, measured across the map. The trails are invented, out in
the open ocean."""

import math
import random

from app.services.route_hierarchy import (
    BADGE_FULL_ZOOM, BADGE_MIN_ZOOM, BADGE_SPACING_PX, _badge_points, _badge_spacing, _mercator,
)


def _meridian(lat0: float, km: float, lng: float = -150.0, step_km: float = 0.25) -> list[list[float]]:
    """A straight run north along a meridian, a vertex every `step_km`."""
    n = int(km / step_km)
    return [[lng, lat0 + i * step_km / 111.32] for i in range(n + 1)]


def _shown(badges, zoom):
    return [_mercator(pt.x, pt.y) for pt, props, _ in badges if props["tier"] <= zoom]


def _px(a, b, zoom) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1]) / _badge_spacing(zoom) * BADGE_SPACING_PX


def _nearest_px(points, zoom) -> list[float]:
    return [min(_px(p, q, zoom) for q in points if q is not p) for p in points]


def test_a_trail_keeps_one_badge_spacing_on_screen_at_every_zoom():
    """Zoomed out, the badges were some 30 px apart; no zoom may bring two
    closer than the spacing, nor leave room for another between them."""
    badges = _badge_points([_meridian(-20.0, 4000)], {})
    for zoom in range(BADGE_MIN_ZOOM, BADGE_FULL_ZOOM + 1):
        near = _nearest_px(_shown(badges, zoom), zoom)
        assert min(near) >= BADGE_SPACING_PX, (zoom, min(near))
        assert max(near) < 2 * BADGE_SPACING_PX, (zoom, max(near))


def test_a_trail_in_jumbled_pieces_keeps_the_spacing():
    """OSM lists a trail's pieces in no particular order. Counted along
    them, badges evenly spaced in that order clumped on the map, half the
    spacing apart on every long trail."""
    run = _meridian(-20.0, 1500)
    pieces = [run[i:i + 81] for i in range(0, len(run), 80)]   # 20 km pieces
    random.Random(7).shuffle(pieces)
    badges = _badge_points(pieces, {})
    for zoom in range(BADGE_MIN_ZOOM, BADGE_FULL_ZOOM + 1):
        shown = _shown(badges, zoom)
        if len(shown) > 1:
            assert min(_nearest_px(shown, zoom)) >= BADGE_SPACING_PX, zoom


def test_a_trail_mapped_twice_over_gets_no_second_badge():
    """Where two pieces share one tread (both directions mapped, or a
    section in two relations), a badge stood on each, one on the other."""
    run = _meridian(-20.0, 300)
    once, twice = _badge_points([run], {}), _badge_points([run, run[::-1]], {})
    assert len(twice) == len(once)


def test_no_badge_shows_below_the_lowest_badge_zoom():
    badges = _badge_points([_meridian(-20.0, 4000)], {})
    assert min(props["tier"] for _, props, _ in badges) == BADGE_MIN_ZOOM == 6
    # In the tiles a zoom sooner, to fade in over the zoom before it shows.
    assert all(mz == props["tier"] - 1 for _, props, mz in badges)


def test_zooming_in_only_adds_badges():
    """Each zoom keeps the badges the one before showed, so none jumps."""
    badges = _badge_points([_meridian(-20.0, 800)], {})
    for zoom in range(BADGE_MIN_ZOOM, BADGE_FULL_ZOOM):
        before = {props["bidx"] for _, props, _ in badges if props["tier"] <= zoom}
        after = {props["bidx"] for _, props, _ in badges if props["tier"] <= zoom + 1}
        assert before <= after


def test_a_short_trail_shows_its_badge_once_it_is_big_enough_on_screen():
    """A 30 km trail drawn at zoom 6 is a few pixels long; a badge on it
    there is a shield with no trail under it."""
    assert min(p["tier"] for _, p, _ in _badge_points([_meridian(-20.0, 30)], {})) == 10
    assert min(p["tier"] for _, p, _ in _badge_points([_meridian(-20.0, 4000)], {})) == BADGE_MIN_ZOOM
