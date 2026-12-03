# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Where a search result is: the town it is in or near, as a map app's list
says it ("Cafe · Fairview, ZZ").

Without it, a list of three Mill Creeks or five Starbucks is a list of
identical lines, and the only way to tell them apart is to pick each and look
at the map. The town is the nearest populated place in the gazetteer (GNIS's
"Populated Place" rows and Natural Earth's cities, both kind 'locality'),
found per result by a nearest-neighbour search over a partial GiST index of
just those rows (idx_poi_search_towns, app.main) — a handful of index probes
for a list of ten.

Nothing here leaves the server: the towns are the downloaded gazetteer's own.
"""
from __future__ import annotations

import math

from sqlalchemy import text

# Further than this from any town, a result is described by none: "near"
# a town 40 km off says less than nothing.
_TOWN_KM = 20.0
# Within this of the town's own point, the result is the town.
_SAME_KM = 0.5


def _km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    k = math.cos(math.radians((lat1 + lat2) / 2))
    return math.hypot(lat1 - lat2, (lng1 - lng2) * k) * 111.32


def add_context(db, features: list[dict]) -> list[dict]:
    """Name each feature's town in `properties.context` and its place_name.

    place_name stays "<name>, <the rest>", because the web's geocoder shows
    what follows the first comma as the line under the name.
    """
    points = [f for f in features if f["properties"].get("kind") != "coordinate"]
    if not points:
        return features
    rows = db.execute(text("""
        SELECT p.k, t.name, t.state, t.lat, t.lng
        FROM unnest(CAST(:lat AS float8[]), CAST(:lng AS float8[])) WITH ORDINALITY AS p(lat, lng, k)
        CROSS JOIN LATERAL (
            SELECT name, state, lat, lng FROM poi_search
            WHERE kind = 'locality'
            ORDER BY point(lng, lat) <-> point(p.lng, p.lat)
            LIMIT 1
        ) t
    """), {"lat": [f["center"][1] for f in points], "lng": [f["center"][0] for f in points]}).fetchall()
    towns = {k: (name, state, lat, lng) for k, name, state, lat, lng in rows}

    for k, f in enumerate(points, start=1):
        town = towns.get(k)
        if town is None:
            continue
        name, state, lat, lng = town
        lng0, lat0 = f["center"]
        km = _km(lat0, lng0, lat, lng)
        if km > _TOWN_KM:
            continue
        is_town = km <= _SAME_KM and name.lower() == (f["properties"].get("name") or "").lower()
        context = state if is_town else (f"{name}, {state}" if state else name)
        if not context:
            continue
        props = f["properties"]
        props["context"] = context
        # The name itself may hold a comma; what follows it is the detail.
        shown = props.get("name") or ""
        old = f["place_name"]
        detail = old[len(shown) + 2:] if old.startswith(shown + ", ") else ""
        place_name = f"{shown}, {detail} · {context}" if detail else f"{shown}, {context}"
        f["place_name"] = props["place_name"] = place_name
    return features
