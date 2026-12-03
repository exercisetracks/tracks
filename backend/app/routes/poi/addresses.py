# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Finding a house by its number and street.

The table (street_addresses) holds the houses someone mapped. Many are not:
in much of the world a street carries a handful of numbered houses and the
rest are blank. So a number that is not there is estimated, as every
geocoder does with an interpolation line: between the nearest lower and
higher numbers on the same street, on the same side of the road where the
two sides alternate odd and even. The estimate says so (`approximate`), and
the label carries a "≈" so nobody takes it for a surveyed door.

The street words are matched as street corners are (streets.street_tokens),
so "Maple St", "Maple Street" and "maple" find the same houses.
"""

from __future__ import annotations

import math

from sqlalchemy import String, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY

from app.services.street_addresses import number_value

from .query_shapes import postcode_of
from .streets import street_tokens

_TEXT_ARRAY = ARRAY(String)

# How far apart, in metres, two neighbouring numbers may be for an estimate
# between them. Farther, they are more likely two stretches of a long rural
# road than two houses either side of the one asked for.
_MAX_SPAN_M = 3000
# How many numbers from a known house a lone neighbour still stands in for
# the one asked for, when there is none on the other side to estimate from.
_NEAR_NUMBERS = 10


def _metres(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat = math.radians((a[0] + b[0]) / 2)
    dy = (a[0] - b[0]) * 111_320
    dx = (a[1] - b[1]) * 111_320 * math.cos(lat)
    return math.hypot(dx, dy)


def _order(anchor) -> tuple[str, dict]:
    if anchor is None:
        return "id ASC", {}
    clat, clng, _span = anchor
    return ("((lat - :clat) * (lat - :clat) + (lng - :clng) * (lng - :clng)) ASC",
            {"clat": clat, "clng": clng})


def _matches_place(row, locality: str | None) -> bool:
    """Whether a row's town or postcode is the one the query named."""
    if not locality:
        return False
    postcode = postcode_of(locality)
    if postcode and (row["postcode"] or "").startswith(postcode):
        return True
    town = locality.split(",")[0].strip().lower()
    return bool(town) and (row["city"] or "").lower() == town


def _label(number: str, street: str, city: str | None, approximate: bool) -> str:
    label = f"{number} {street}" + (f", {city}" if city else "")
    return f"≈ {label}" if approximate else label


def _feature(fid: str, number: str, street: str, city, lat: float, lng: float,
             approximate: bool) -> dict:
    label = _label(number, street, city, approximate)
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [lng, lat]},
        "id": fid,
        "place_name": label,
        "place_type": ["address"],
        "text": label,
        "center": [lng, lat],
        "properties": {
            "name": label,
            "place_name": label,
            "place_type": ["address"],
            "category": "Address (estimated)" if approximate else "Address",
            "kind": "address",
            "approximate": approximate,
            "center": [lng, lat],
        },
    }


def _street_variants(street: str, locality: str | None):
    """The street's words, and, with no comma to say where the town starts,
    the same with up to three trailing words taken as the town: "123 Maple
    St Springfield" is Maple Street in Springfield."""
    tokens = street_tokens(street)
    if not tokens:
        return
    yield tokens, locality
    if locality is None:
        words = street.split()
        for cut in range(1, min(3, len(words) - 1) + 1):
            head = street_tokens(" ".join(words[:-cut]))
            if head:
                yield head, " ".join(words[-cut:])


def find_address(db, number: str, street: str, locality: str | None, anchor,
                 limit: int) -> list[dict]:
    """Features for "<number> <street>[, <locality>]": the mapped house(s),
    else an estimate on each street of that name, else nothing."""
    for tokens, place in _street_variants(street, locality):
        found = _exact(db, number, tokens, place, anchor, limit)
        if not found:
            found = _estimated(db, number, tokens, place, anchor, limit)
        if found:
            return found
    return []


def _exact(db, number, tokens, place, anchor, limit) -> list[dict]:
    order, params = _order(anchor)
    rows = db.execute(text(f"""
        SELECT id, number, street, city, postcode, lat, lng
        FROM street_addresses
        WHERE tokens @> :t AND lower(number) = lower(:n)
        ORDER BY {order}
        LIMIT 50
    """).bindparams(bindparam("t", type_=_TEXT_ARRAY)), {"t": tokens, "n": number, **params}).fetchall()
    rows = [r._mapping for r in rows]
    # The named town first; the query's order (nearest the map) after that.
    rows.sort(key=lambda r: not _matches_place(r, place))
    return [_feature(f"address.{r['id']}", r["number"], r["street"], r["city"], r["lat"], r["lng"], False)
            for r in rows[:limit]]


def _estimated(db, number, tokens, place, anchor, limit) -> list[dict]:
    value = number_value(number)
    if value is None:
        return []
    order, params = _order(anchor)
    rows = db.execute(text(f"""
        SELECT number_value, street, city, postcode, lat, lng
        FROM street_addresses
        WHERE tokens @> :t AND number_value BETWEEN :lo AND :hi
        ORDER BY {order}
        LIMIT 4000
    """).bindparams(bindparam("t", type_=_TEXT_ARRAY)),
        {"t": tokens, "lo": max(value - 2000, 0), "hi": value + 2000, **params}).fetchall()

    # One street per (name, town): Maple Street in two towns is two streets.
    streets: dict[tuple, list] = {}
    for r in rows:
        m = r._mapping
        streets.setdefault((m["street"], m["city"]), []).append(m)

    found = []
    for (name, city), houses in streets.items():
        point = _between(value, houses)
        if point is None:
            continue
        rank = (not any(_matches_place(h, place) for h in houses), len(found))
        found.append((rank, _feature(f"address.est.{name}.{city}.{value}", number, name, city,
                                     point[0], point[1], True)))
    found.sort(key=lambda f: f[0])
    return [f for _rank, f in found[:limit]]


def _between(value: int, houses) -> tuple[float, float] | None:
    """Where number `value` falls on one street, from its numbered houses.

    The nearest lower and higher numbers on the same side (odd or even, as
    most streets alternate them), else on either side; the point the same
    fraction of the way between them. A lone neighbour within a few numbers
    stands in when the other side has none.
    """
    for same_side in (True, False):
        pool = [h for h in houses if not same_side or h["number_value"] % 2 == value % 2]
        below = [h for h in pool if h["number_value"] < value]
        above = [h for h in pool if h["number_value"] > value]
        if below and above:
            lo = max(below, key=lambda h: h["number_value"])
            hi = min(above, key=lambda h: h["number_value"])
            a, b = (lo["lat"], lo["lng"]), (hi["lat"], hi["lng"])
            if _metres(a, b) <= _MAX_SPAN_M:
                f = (value - lo["number_value"]) / (hi["number_value"] - lo["number_value"])
                return (round(a[0] + (b[0] - a[0]) * f, 6), round(a[1] + (b[1] - a[1]) * f, 6))
    near = [h for h in houses if abs(h["number_value"] - value) <= _NEAR_NUMBERS]
    if near:
        h = min(near, key=lambda h: abs(h["number_value"] - value))
        return (h["lat"], h["lng"])
    return None
