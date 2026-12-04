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
so "Maple St", "Maple Street" and "maple" find the same houses. When they
find no street, the words are read the way they are typed into a search box
(_loose_words): the last as a street name still being typed ("123 map" is
123 Maple), and a word no street has as a slip for one a street does
("123 mpale st") — both from the street words in search_words.

A directional matches either spelling ("N" or "North", streets.word_options).
As a last try one the map left off is dropped, but only for a street that has
no directional at all: "N Park Blvd" may be a Park Boulevard mapped without
its "North", never South Park Boulevard.
"""

from __future__ import annotations

import math

from sqlalchemy import text

from app.services.street_addresses import number_value

from .query_shapes import postcode_of
from .streets import is_directional, street_tokens, street_type, word_options, words_where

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
    if not _a_street(tokens):
        return
    yield tokens, locality
    if locality is None:
        words = street.split()
        for cut in range(1, min(3, len(words) - 1) + 1):
            head = street_tokens(" ".join(words[:-cut]))
            if _a_street(head):
                yield head, " ".join(words[-cut:])


def _a_street(tokens: list[str]) -> bool:
    """Whether the words name a street: "N" alone is a direction, and as a
    street it found house 2140 on every North street in the state."""
    return any(not is_directional(t) for t in tokens)


def find_address(db, number: str, street: str, locality: str | None, anchor,
                 limit: int) -> list[dict]:
    """Features for "<number> <street>[, <locality>]": the mapped house(s),
    else an estimate on each street of that name, else nothing."""
    variants = list(_street_variants(street, locality))
    if not variants:
        return []
    kind = street_type(street)
    for words, where, in_town, undirected in _tries(db, variants):
        found = _find(db, number, word_options(words), where, anchor, limit, in_town, undirected, kind)
        if found:
            return found
    return []


def _tries(db, variants):
    """(street words, town, whether the town must match) to try, in order:
    the words as given; trailing words as the town, if they are the town of
    the houses found; the words as typed into a search box (half typed,
    misspelt); trailing words as a town nobody recorded. "123 North Ma" is
    someone typing North Main, and taking "Ma" for a town found 123 on every
    street with North in its name first. Lazy: most addresses are found by
    the first, and the search-box reading costs lookups of its own."""
    (tokens, place), *cuts = variants
    yield [[t] for t in tokens], place, False, False
    for head, town in cuts:
        yield [[t] for t in head], town, True, False
    for words in _loose_words(db, tokens):
        yield words, place, False, False
    for head, town in cuts:
        yield [[t] for t in head], town, False, False
    bare = [t for t in tokens if not is_directional(t)]
    if bare and len(bare) < len(tokens):
        yield [[t] for t in bare], place, False, True


def _find(db, number, words, place, anchor, limit, in_town=False, undirected=False,
          kind=None) -> list[dict]:
    return (_exact(db, number, words, place, anchor, limit, in_town, undirected)
            or _estimated(db, number, words, place, anchor, limit, in_town, undirected, kind))


# Completions read for a street word still being typed, and corrections for
# a misspelt one: enough that the street meant is among them.
_COMPLETIONS = 8
_CORRECTIONS = 4


def _loose_words(db, tokens: list[str]):
    """The street's words as typed into a search box, each a list of words
    any one of which will do; nothing when they are the words as given.

    The last word may be half typed: it stands for the commonest street
    words it begins, or, when no street word begins so, for those one letter
    from it. Any other word no street has is a slip, standing for the street
    words one letter from it. (Half a street type, "123 maple str",
    needs neither: _street_variants already tries "str" as the town, which
    leaves Maple.)
    """
    from .name_search import _edits1, _upper

    known = {w: n for w, n in db.execute(text(
        "SELECT folded, streets FROM search_words WHERE folded = ANY(CAST(:t AS text[])) AND streets > 0"
    ), {"t": tokens})}

    def near(token):
        if len(token) < 4:
            return []
        return [r[0] for r in db.execute(text(
            "SELECT folded FROM search_words WHERE folded = ANY(CAST(:v AS text[])) "
            "AND streets > 0 ORDER BY streets DESC LIMIT :n"
        ), {"v": sorted(_edits1(token)), "n": _CORRECTIONS})]

    words: list[list[str]] = []
    for i, token in enumerate(tokens):
        if is_directional(token):
            # "N" is no street word to complete or correct: word_options
            # gives it both spellings.
            words.append([token])
        elif i == len(tokens) - 1:
            begun = {r[0] for r in db.execute(text(
                "SELECT folded FROM search_words WHERE folded ~>=~ :lo AND folded ~<~ :hi "
                "AND streets > 0 ORDER BY streets DESC LIMIT :n"
            ), {"lo": token, "hi": _upper(token), "n": _COMPLETIONS})}
            # Nothing begins so: typed whole, and misspelt.
            words.append(sorted(begun or near(token)))
        elif token in known:
            words.append([token])
        else:
            words.append(near(token) or [token])
    if all(words) and words != [[t] for t in tokens]:
        yield words


# Two houses of one number, street and town nearer than this are one
# address: a block of flats mapped as a point per entrance, or a building
# both as its outline and as a point. One answer, not five of the same.
_SAME_HOUSE_M = 150


def _exact(db, number, words, place, anchor, limit, in_town=False, undirected=False) -> list[dict]:
    order, params = _order(anchor)
    where, more, binds = words_where(words, undirected)
    rows = db.execute(text(f"""
        SELECT id, number, street, city, postcode, lat, lng
        FROM street_addresses
        WHERE {where} AND lower(number) = lower(:n)
        ORDER BY {order}
        LIMIT 50
    """).bindparams(*binds), {"n": number, **more, **params}).fetchall()
    rows = [r._mapping for r in rows if not in_town or _matches_place(r._mapping, place)]
    # The named town first; the query's order (nearest the map) after that.
    rows.sort(key=lambda r: not _matches_place(r, place))
    kept: list = []
    for r in rows:
        if not any(k["street"] == r["street"] and k["city"] == r["city"]
                   and k["number"].lower() == r["number"].lower()
                   and _metres((k["lat"], k["lng"]), (r["lat"], r["lng"])) < _SAME_HOUSE_M
                   for k in kept):
            kept.append(r)
    return [_feature(f"address.{r['id']}", r["number"], r["street"], r["city"], r["lat"], r["lng"], False)
            for r in kept[:limit]]


def _estimated(db, number, words, place, anchor, limit, in_town=False, undirected=False,
               kind=None) -> list[dict]:
    value = number_value(number)
    if value is None:
        return []
    order, params = _order(anchor)
    where, more, binds = words_where(words, undirected)
    rows = db.execute(text(f"""
        SELECT number_value, street, city, postcode, lat, lng
        FROM street_addresses
        WHERE {where} AND number_value BETWEEN :lo AND :hi
        ORDER BY {order}
        LIMIT 4000
    """).bindparams(*binds),
        {"lo": max(value - 2000, 0), "hi": value + 2000, **more, **params}).fetchall()

    # One street per (name, town): Maple Street in two towns is two streets.
    streets: dict[tuple, list] = {}
    for r in rows:
        m = r._mapping
        streets.setdefault((m["street"], m["city"]), []).append(m)

    found = []
    for (name, city), houses in streets.items():
        if in_town and not any(_matches_place(h, place) for h in houses):
            continue
        # A town was named and this street is recorded in another: an
        # estimate there is a guess about some other street ("2140 N Park
        # Blvd, Fairview" was offered Park Lane in a town far away).
        # A street with no town recorded may still be it. A mapped house is
        # not held to this (_exact): the town in a postal address and the
        # one the map records do not always agree.
        if place and city and not any(_matches_place(h, place) for h in houses):
            continue
        # Asked for a boulevard, an estimate on Park Lane is another street.
        # A mapped house is not held to this either: people misremember the
        # type of a street they know the house on.
        if kind and street_type(name) not in (None, kind):
            continue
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
