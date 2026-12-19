# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The famous long trails, as one list: `TRAILS`.

The trails themselves are written in long_trails/, one file per region, with
a README there for adding one; this joins them, in the order
long_trails.REGIONS gives, and adds what the build looked up about each.

The tile build fetches each trail from OSM by its relation ids
(trail_osm.json, from app.scripts.trail_ids), or by `regex` within `bbox`
where those are gone, and merges them into one trail; its id, colour and
badge letters are baked into every tile feature, so the web map and the
phone draw a trail from what its tiles say rather than guessing from its
name (the web used to match names by substring, and "nct" found "Junction").

`id` is permanent: it names the trail's detail file, its logo
(trail_logo_defaults/<id>.png) and its route id in the tiles. Renaming one
orphans all three.
"""

from __future__ import annotations

import json
from pathlib import Path

from app.services.long_trails import REGIONS
from app.services.long_trails.model import Alt, Trail

__all__ = ["OSM_IDS_PATH", "TRAILS", "Alt", "Trail", "osm_ids"]

# Every trail, region by region. A route is drawn as the first whose pattern
# takes its name (route_registry.trail_for), so the order is part of what
# each entry means; the tests check no trail is taken by an earlier one.
TRAILS: tuple[Trail, ...] = tuple(t for region in REGIONS for t in region.TRAILS)

# Each trail's top OSM relations, written by app.scripts.trail_ids. The build
# fetches trails by these; `regex` and `bbox` find them in the first place,
# and again for a trail whose relations have since been deleted or replaced.
OSM_IDS_PATH = Path(__file__).with_name("trail_osm.json")
try:
    _OSM_IDS: dict[str, list[int]] = json.loads(OSM_IDS_PATH.read_text())
except (OSError, ValueError):
    _OSM_IDS = {}


def osm_ids(trail_id: str) -> tuple[int, ...]:
    """The trail's top relations in OSM, or () if never looked up."""
    return tuple(_OSM_IDS.get(trail_id, ()))
