# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Directions from the server's BRouter, for `POST /maps/route/directions`.

Two refusals come before BRouter is asked (docs/navigation-plan.md):

- **500 km**, measured as the straight-line legs between stops. BRouter is not
  a hierarchical router and runs in 256 MB here; a cross-country car route is
  a question for later, and refusing it plainly beats a minute of searching
  that ends in an out-of-memory error.
- **Downloaded areas only.** Every stop must lie in an installed area. That
  keeps routes, names, times and the phone's offline copy on the same
  ground, where the tiles that name the streets are.
"""

from __future__ import annotations

import asyncio
import logging

import httpx

from app.config import settings
from app.services import brouter_downloader, region_registry
from app.services.navigation import names, pace
from app.services.navigation.steps import build_document, haversine_m

logger = logging.getLogger(__name__)

MAX_ROUTE_M = 500_000
MAX_STOPS = 25
MODES = tuple(brouter_downloader.NAVIGATION_PROFILES)


class Refused(Exception):
    """A request directions cannot answer, with a code a client can act on."""

    def __init__(self, code: str, message: str, status: int = 422):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def check(stops, mode: str) -> list[list[float]]:
    """The stops as [lng, lat] floats, or Refused."""
    if mode not in MODES:
        raise Refused("unknown_mode", f"Mode must be one of {', '.join(MODES)}", 400)
    try:
        points = [[float(s[0]), float(s[1])] for s in stops]
    except (TypeError, ValueError, IndexError):
        raise Refused("bad_stops", "Stops must be [lng, lat] pairs", 400)
    if not 2 <= len(points) <= MAX_STOPS:
        raise Refused("bad_stops", f"Between 2 and {MAX_STOPS} stops", 400)
    if any(not (-180 <= x <= 180 and -90 <= y <= 90) for x, y in points):
        raise Refused("bad_stops", "A stop is not on the earth", 400)
    legs = sum(haversine_m(a, b) for a, b in zip(points, points[1:]))
    if legs > MAX_ROUTE_M:
        raise Refused("too_far", f"Routes are limited to {MAX_ROUTE_M // 1000} km for now")
    covered = region_registry.coverage()
    if covered is None or covered.is_empty:
        raise Refused("outside_areas", "Download a map area to get directions in it")
    from shapely.geometry import Point
    if any(not covered.covers(Point(x, y)) for x, y in points):
        raise Refused("outside_areas", "Directions are only available inside downloaded areas")
    return points


async def directions(stops, mode: str, options: dict | None = None, pace_for=None) -> dict:
    """The directions document between `stops` for `mode`, or Refused.

    `pace_for()`, when given, returns the pace model the times are priced
    with (app.services.navigation.pace); it is asked only once BRouter has
    found a route, since it reads the person's activities."""
    points = check(stops, mode)
    options = options or {}
    params = {
        "lonlats": "|".join(f"{x:.6f},{y:.6f}" for x, y in points),
        "profile": brouter_downloader.NAVIGATION_PROFILES[mode].removesuffix(".brf"),
        "format": "geojson",
        "alternativeidx": 0,
        # Any mode but 0 adds the voice hints the steps are built from; the
        # hint array is the same in each.
        "timode": 2,
    }
    if mode == "overland" and options.get("allow_4x4"):
        params["profile:allow_4x4"] = "1"
    # An installed area does not hold every routing cell its stops need (a
    # route can cross into a neighbouring 5° cell), so fetch any that are
    # missing first, a little past the stops for a route that bends out of
    # their box. Blocking downloads: off the event loop.
    lngs, lats = [p[0] for p in points], [p[1] for p in points]
    await asyncio.to_thread(brouter_downloader.ensure_segments,
                            [min(lngs) - 0.2, min(lats) - 0.2, max(lngs) + 0.2, max(lats) + 0.2])
    try:
        async with httpx.AsyncClient(timeout=90) as client:
            resp = await client.get(f"{settings.brouter_url}/brouter", params=params)
    except httpx.HTTPError:
        logger.error("BRouter unreachable for directions", exc_info=True)
        raise Refused("routing_failed", "The routing service is not answering", 502)
    if resp.status_code != 200 or not resp.text.startswith("{"):
        # BRouter answers a routing failure as plain text ("from-position not
        # mapped in existing datafile", "target island detected"): logged, not
        # passed on, since it can name the server's own paths.
        logger.warning("BRouter refused directions (%s): %s", resp.status_code, resp.text[:300])
        raise Refused("no_route", "No route was found between these stops")
    answer = resp.json()
    doc = build_document(answer, mode)
    if pace_for is not None and mode in pace.PERSONAL_MODES:
        try:
            model = await asyncio.to_thread(pace_for)
            await asyncio.to_thread(pace.apply, doc, answer, model)
        except Exception:
            # BRouter's own time is a fair answer; no time at all is not.
            logger.warning("Pricing directions from the person's pace failed", exc_info=True)
    try:
        # Tile reads and the matching are blocking work: off the event loop.
        await asyncio.to_thread(names.name_steps, doc)
    except Exception:
        # Unnamed steps still get someone there; a route refused because a
        # tile would not decode would not.
        logger.warning("Naming directions' steps failed", exc_info=True)
    return doc
