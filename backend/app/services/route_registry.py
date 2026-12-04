# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Per-route identity, and the constants of the long-trail build.

The curated trails themselves are in trail_registry. A route that is one of
them (by its name) is drawn as that trail; anything else gets a colour and
badge letters made from its name, below.
"""

from __future__ import annotations

import colorsys
import hashlib
import re

from app.services.trail_registry import TRAILS, Trail

# Every long-trail route line shares ONE min_zoom so they all fade in together at
# overview zoom (no trail "renders slightly after" the rest). Network class no
# longer gates the global overview — length/curation already qualified them. z3 =
# one zoom level earlier than the rest of the map detail (the archive is z3-12).
ROUTE_MIN_ZOOM = 3

# Default coverage for the broad US network sweep (contiguous US).
GLOBAL_ROUTES_BBOX = (-125.0, 24.0, -66.5, 49.5)
GLOBAL_ROUTE_CELL_DEG = 10.0
GLOBAL_ROUTE_NETWORKS = "iwn|nwn|rwn"  # international/national/regional (skip lwn)

# The broad sweep pulls in many short regional loops; require this total length so
# only genuine thru-hikes survive. Curated trails bypass it (hand-vetted).
LONG_TRAIL_MIN_M = 112000.0  # ~70 miles

# Badge fan-out slots so where several long trails share one tread (PCT + Tahoe
# Rim) their shields don't stack; and the along-trail spacing of anchored badges.
ROUTE_BADGE_SLOTS = 5
BADGE_INTERVAL_M = 12000.0   # one emblem every ~12 km of trail (anchored, tiered)

_ABBR_STOP = {"the", "trail", "track", "way", "path", "route", "de", "du", "of",
              "la", "le", "des", "national", "scenic", "da", "del", "grande",
              "sentiero", "camino", "und", "and"}

_TRAIL_RES = [(t, re.compile(t.regex, re.I)) for t in TRAILS]


_BY_ID = {t.id: t for t in TRAILS}


def trail_for(name: str, at: tuple[float, float] | None = None) -> Trail | None:
    """The curated trail a route relation's name belongs to, or None.

    Names repeat: there is a Foothills Trail in South Carolina and another
    in Washington, a Highline Trail in Utah, Arizona and Montana. Given
    where the route is (`at`, lng/lat), only a trail whose box holds it
    counts; without it, the name alone decides."""
    for trail, rx in _TRAIL_RES:
        if rx.search(name or "") and (at is None or _inside(at, trail.bbox)):
            return trail
    return None


def _inside(at, bbox) -> bool:
    w, s, e, n = bbox
    return w <= at[0] <= e and s <= at[1] <= n


def route_identity(name: str, at: tuple[float, float] | None = None,
                   trail_id: str | None = None) -> dict:
    """What a route's tile features carry to be drawn as their trail: the
    curated trail's id, colour and badge letters, or for any other route a
    colour and letters made from its name (and no id). A known `trail_id`
    settles it; otherwise the name, checked against where the route is."""
    trail = _BY_ID.get(trail_id) if trail_id else None
    trail = trail or trail_for(name, at)
    if trail is not None:
        return {"trail_id": trail.id, "color": trail.color or _route_color(trail.name),
                "abbr": trail.abbr or _route_abbr(trail.name), "slot": _route_slot(trail.name)}
    return {"trail_id": "", "color": _route_color(name), "abbr": _route_abbr(name),
            "slot": _route_slot(name)}


def _route_color(name: str) -> str:
    """Deterministic, pleasant per-route colour (stable hash of the name → hue)."""
    h = int(hashlib.md5((name or "route").encode("utf-8")).hexdigest()[:8], 16)
    r, g, b = colorsys.hls_to_rgb((h % 360) / 360.0, 0.42, 0.62)
    return "#%02X%02X%02X" % (int(r * 255), int(g * 255), int(b * 255))


def _route_abbr(name: str) -> str:
    """Short uppercase badge label derived from the route name."""
    words = [w for w in re.split(r"[^A-Za-z0-9]+", name or "") if w and w.lower() not in _ABBR_STOP]
    if not words:
        return (name[:3].upper() if name else "TR")
    if len(words) == 1:
        return words[0][:3].upper()
    return "".join(w[0] for w in words[:4]).upper()


def _route_slot(name: str) -> int:
    h = int(hashlib.md5((name or "route").encode("utf-8")).hexdigest()[:8], 16)
    return h % ROUTE_BADGE_SLOTS
