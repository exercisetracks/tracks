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

In the United States the Census Bureau's address ranges say which numbers
each block of each street holds (address_ranges, kept with a downloaded
area), so a number can also be placed along its block where nobody mapped a
house near it (_ranged): as far along the block as the number is through the
range on its side of the street, odd or even.

Each reading of the query is answered from all three, and each stretch of a
street gives one answer, the best it has (_best): a mapped house; an
estimate between mapped houses close together, or beside one a few numbers
off; the block's range; an estimate between houses far apart, which is a
guess along a road the ranges know block by block. Answers in the town
named come first, then the nearest: the same number on Main Street is in
every town, and the one meant is rarely the one mapped best.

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

When no house on the street can be placed, the answer is the street itself
(_the_street): where it runs nearest the map, or the town named, from its
houses, its corners and its blocks, labelled as the street with the number
not found on it. A street is better than nothing, which is what such a
search answered before, and the label keeps anyone from taking it for the
house.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from sqlalchemy import text

from app.services.address_ranges import along, decode_line
from app.services.street_addresses import number_value

from .context import add_context
from .query_shapes import postcode_of
from .streets import is_directional, street_key, street_tokens, street_type, word_options, words_where

# How far apart, in metres, two neighbouring numbers may be for an estimate
# between them. Farther, they are more likely two stretches of a long rural
# road than two houses either side of the one asked for.
_MAX_SPAN_M = 3000
# How many numbers from a known house a lone neighbour still stands in for
# the one asked for, when there is none on the other side to estimate from.
_NEAR_NUMBERS = 10
# Mapped houses at most this far apart place a number between them about as
# well as its block's range does: a town block's length. Farther apart, the
# range, which knows each block, is the better guess.
_CLOSE_SPAN_M = 250

# How good an answer is, best first (_best).
_EXACT, _CLOSE, _RANGED, _FAR = range(4)


@dataclass
class _Answer:
    feature: dict
    quality: int
    in_place: bool      # in the town or postcode the query named
    lat: float
    lng: float
    street: str
    city: str | None
    # Worked out once: _best compares every pair, and a common street name
    # brings a block in every town.
    key: tuple = field(init=False)

    def __post_init__(self):
        self.key = street_key(self.street)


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
    feature = {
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
    if not city:
        # No town in the label: the list says where it is instead
        # (context.add_context, in find_address).
        feature["properties"]["needs_context"] = True
    return feature


def _street_feature(name: str, number: str, lat: float, lng: float) -> dict:
    """The street, when the house on it could not be placed: named as the
    street, and saying which number was not found, so nobody takes the
    point for the house."""
    detail = f"Street · {number} not found"
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [lng, lat]},
        "id": f"street.{name}.{lat:.4f},{lng:.4f}",
        "place_name": f"{name}, {detail}",
        "place_type": ["street"],
        "text": name,
        "center": [lng, lat],
        "properties": {
            "name": name,
            "place_name": f"{name}, {detail}",
            "place_type": ["street"],
            "category": "Street",
            "kind": "street",
            "center": [lng, lat],
            "needs_context": True,
        },
    }


def _with_context(db, features: list[dict]) -> list[dict]:
    """The town of each feature whose label names none."""
    bare = [f for f in features if f["properties"].pop("needs_context", False)]
    if bare:
        add_context(db, bare)
    return features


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
                 limit: int, town=None) -> list[dict]:
    """Features for "<number> <street>[, <locality>]": the house on each
    street of that name, mapped or placed (_find), else the street itself,
    else nothing. `town` is the place the locality was resolved to, when it
    was (places.Place): the street is then looked for there."""
    variants = list(_street_variants(street, locality))
    if not variants:
        return []
    kind = street_type(street)
    tried = []
    for words, where, in_town, undirected in _tries(db, variants):
        tried.append((words, where, in_town))
        found = _find(db, number, word_options(words), where, anchor, limit, in_town, undirected, kind, town)
        if found:
            return _with_context(db, found)
    # A town that had to match the houses' says nothing about a street
    # without them, so those readings are not the street's.
    for words, where, in_town in tried:
        if in_town:
            continue
        found = _the_street(db, number, word_options(words), where, anchor, limit, kind, town)
        if found:
            return _with_context(db, found)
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
          kind=None, town=None) -> list[dict]:
    answers = (_exact(db, number, words, place, anchor, limit, in_town, undirected, town)
               + _estimated(db, number, words, place, anchor, limit, in_town, undirected, kind, town)
               + _ranged(db, number, words, place, anchor, in_town, undirected, kind, town))
    return _best(answers, anchor, limit)


def _in_place(place, town, city, postcode, lat, lng) -> bool:
    """Whether an answer is in the town or postcode the query named: by the
    town or postcode recorded with it, or, with none recorded, by lying
    within the town's reach."""
    return (_matches_place({"city": city, "postcode": postcode}, place)
            or (town is not None and not city and _a_town_reaches(town, lat, lng)))


def _same_stretch(a: _Answer, b: _Answer) -> bool:
    """Whether two answers are one house: the same street, however each
    source spells it, not recorded in two towns, and within a stretch of
    each other."""
    return (a.key == b.key
            and (not a.city or not b.city or a.city.lower() == b.city.lower())
            and _metres((a.lat, a.lng), (b.lat, b.lng)) < _STREET_SPACING_M)


def _best(answers: list[_Answer], anchor, limit: int) -> list[dict]:
    """One answer per house: of those on one stretch of a street, the best
    (a mapped house over an estimate beside it, a close estimate over the
    block's range, the range over an estimate between houses far apart).
    Mapped houses are never dropped for each other: _exact has already made
    one of a block of flats, and two kept are two houses. Then the town named
    first, and the nearest."""
    kept: list[_Answer] = []
    for a in sorted(answers, key=lambda a: a.quality):
        if any(_same_stretch(k, a) for k in kept if not (k.quality == a.quality == _EXACT)):
            continue
        kept.append(a)

    def rank(a: _Answer):
        far = _metres((a.lat, a.lng), (anchor[0], anchor[1])) if anchor is not None else 0.0
        return (not a.in_place, far)
    kept.sort(key=rank)
    return [a.feature for a in kept[:limit]]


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


def _exact(db, number, words, place, anchor, limit, in_town=False, undirected=False,
           town=None) -> list[_Answer]:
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
    return [_Answer(_feature(f"address.{r['id']}", r["number"], r["street"], r["city"], r["lat"], r["lng"], False),
                    _EXACT, _in_place(place, town, r["city"], r["postcode"], r["lat"], r["lng"]),
                    r["lat"], r["lng"], r["street"], r["city"])
            for r in kept[:limit]]


def _estimated(db, number, words, place, anchor, limit, in_town=False, undirected=False,
               kind=None, town=None) -> list[_Answer]:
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
        placed = _between(value, houses)
        if placed is None:
            continue
        (lat, lng), span = placed
        in_place = any(_in_place(place, town, city, h["postcode"], lat, lng) for h in houses)
        found.append(_Answer(_feature(f"address.est.{name}.{city}.{value}", number, name, city, lat, lng, True),
                             _CLOSE if span <= _CLOSE_SPAN_M else _FAR, in_place, lat, lng, name, city))
    # The town named first, then the query's order (nearest the map); _best
    # takes them from there.
    found.sort(key=lambda a: not a.in_place)
    return found[:limit]


def _between(value: int, houses) -> tuple[tuple[float, float], float] | None:
    """Where number `value` falls on one street, from its numbered houses,
    and how far apart the houses it was placed between are.

    The nearest lower and higher numbers on the same side (odd or even, as
    most streets alternate them), else on either side; the point the same
    fraction of the way between them. A lone neighbour within a few numbers
    stands in when the other side has none, as close as an estimate gets.
    """
    for same_side in (True, False):
        pool = [h for h in houses if not same_side or h["number_value"] % 2 == value % 2]
        below = [h for h in pool if h["number_value"] < value]
        above = [h for h in pool if h["number_value"] > value]
        if below and above:
            lo = max(below, key=lambda h: h["number_value"])
            hi = min(above, key=lambda h: h["number_value"])
            a, b = (lo["lat"], lo["lng"]), (hi["lat"], hi["lng"])
            span = _metres(a, b)
            if span <= _MAX_SPAN_M:
                f = (value - lo["number_value"]) / (hi["number_value"] - lo["number_value"])
                return (round(a[0] + (b[0] - a[0]) * f, 6), round(a[1] + (b[1] - a[1]) * f, 6)), span
    near = [h for h in houses if abs(h["number_value"] - value) <= _NEAR_NUMBERS]
    if near:
        h = min(near, key=lambda h: abs(h["number_value"] - value))
        return (h["lat"], h["lng"]), 0.0
    return None


def _on_block(value: int, row) -> tuple[float, str] | None:
    """How far along its block number `value` falls (0 at the line's first
    point, 1 at its last), and that side's ZIP code; None when neither
    side's range holds it.

    The first number is the one at the line's first point, and may be the
    larger: 410 on a block numbered 418 down to 406 is two thirds along. A
    side numbered odd or even holds only numbers of its parity: 150 on a
    block numbered 101–199 odd and 100–198 even is on the even side.
    """
    for side in ("left", "right"):
        first, last = row[f"{side}_from"], row[f"{side}_to"]
        if first is None or last is None or not min(first, last) <= value <= max(first, last):
            continue
        parity = row[f"{side}_parity"]
        if (parity == "O" and value % 2 == 0) or (parity == "E" and value % 2 == 1):
            continue
        return (0.5 if first == last else (value - first) / (last - first)), row[f"{side}_zip"] or ""
    return None


def _ranged(db, number, words, place, anchor, in_town=False, undirected=False, kind=None,
            town=None) -> list[_Answer]:
    """The number placed along the block whose address range holds it.

    Held to the query as estimates are, with what a range records: its
    blocks name no town, only ZIP codes. So a postcode named must be the
    block's; a town named and found in the gazetteer must reach the point;
    a town that had to match the houses' (in_town) can only be matched by
    postcode. A street of another type is another street.
    """
    value = number_value(number)
    if value is None:
        return []
    order, params = _order(anchor)
    where, more, binds = words_where(words, undirected)
    rows = db.execute(text(f"""
        SELECT id, street, left_from, left_to, left_parity, left_zip,
               right_from, right_to, right_parity, right_zip, line
        FROM address_ranges
        WHERE {where} AND (
            :v BETWEEN least(left_from, left_to) AND greatest(left_from, left_to)
            OR :v BETWEEN least(right_from, right_to) AND greatest(right_from, right_to))
        ORDER BY {order}
        LIMIT 200
    """).bindparams(*binds), {"v": value, **more, **params}).fetchall()

    postcode = postcode_of(place)
    found = []
    for m in (r._mapping for r in rows):
        on = _on_block(value, m)
        if on is None:
            continue
        fraction, zipcode = on
        named = bool(postcode and zipcode.startswith(postcode))
        if (postcode and zipcode and not named) or (in_town and not named):
            continue
        if kind and street_type(m["street"]) not in (None, kind):
            continue
        try:
            lng, lat = along(decode_line(m["line"]), fraction)
        except ValueError:
            continue
        lat, lng = round(lat, 6), round(lng, 6)
        if town is not None and not _a_town_reaches(town, lat, lng):
            continue
        found.append(_Answer(_feature(f"address.range.{m['id']}.{value}", number, m["street"], None, lat, lng, True),
                             _RANGED, named or town is not None, lat, lng, m["street"], None))
    return found


# One street, stretches this far apart are offered as two: Main Street runs
# through every town, and each town's is its own answer.
_STREET_SPACING_M = 2000


def _a_town_reaches(town, lat: float, lng: float) -> bool:
    """Whether a point is in the town the query named. Twice the town's own
    reach (places.Place): a postal town's addresses run on past the place."""
    if town is None:
        return True
    if town.box is not None:
        return town.holds(lat, lng)
    return _metres((town.lat, town.lng), (lat, lng)) <= 2 * town.reach_km * 1000


def _same_street(name: str, words: list[list[str]]) -> bool:
    """Whether a street name is the street of these words, no more and no
    fewer: "12 Maple" is Maple Street, never Maple Grove Road."""
    tokens = set(street_tokens(name))
    return (all(tokens & set(options) for options in words)
            and tokens <= {w for options in words for w in options})


def _the_street(db, number, words, place, anchor, limit, kind=None, town=None) -> list[dict]:
    """The street itself, when no house on it could be placed: the number is
    past every one mapped, or the street has none mapped at all.

    Where it runs nearest the anchor — the map, or the town named — from
    the houses on it, the corners it makes and its blocks' middles. Only a
    street of exactly the words asked for, so an address-shaped name ("5
    Points") does not turn into the street that merely contains them (Five
    Points Road), and not a street of another type, nor one recorded in
    another town than the one named (as _estimated).
    """
    order, params = _order(anchor)
    exactly = words_where(words, undirected=True)
    where, more, binds = exactly
    houses = db.execute(text(f"""
        SELECT street AS name, city, postcode, lat, lng
        FROM street_addresses
        WHERE {where}
        ORDER BY {order}
        LIMIT 200
    """).bindparams(*binds), {**more, **params}).fetchall()
    # A corner holds the words of every street meeting there, so the street
    # of exactly these words is picked out of its names.
    where, more, binds = words_where(words)
    corners = db.execute(text(f"""
        SELECT names, lat, lng
        FROM street_junctions
        WHERE {where}
        ORDER BY {order}
        LIMIT 200
    """).bindparams(*binds), {**more, **params}).fetchall()
    # The middle of each of the Census Bureau's blocks: where a street has
    # few houses or corners mapped, as much of the US does, the ranges still
    # have every block of it.
    where, more, binds = exactly
    blocks = db.execute(text(f"""
        SELECT street AS name, left_zip, right_zip, lat, lng
        FROM address_ranges
        WHERE {where}
        ORDER BY {order}
        LIMIT 200
    """).bindparams(*binds), {**more, **params}).fetchall()

    found: list[tuple[str, float, float]] = []
    for h in (r._mapping for r in houses):
        if place and h["city"] and not _matches_place(h, place):
            continue
        found.append((h["name"], h["lat"], h["lng"]))
    for c in corners:
        found += [(name, c.lat, c.lng) for name in c.names if _same_street(name, words)]
    postcode = postcode_of(place)
    for b in blocks:
        zips = [z for z in (b.left_zip, b.right_zip) if z]
        if postcode and zips and not any(z.startswith(postcode) for z in zips):
            continue
        found.append((b.name, b.lat, b.lng))
    found = [(name, lat, lng) for name, lat, lng in found
             if (not kind or street_type(name) in (None, kind)) and _a_town_reaches(town, lat, lng)]
    if anchor is not None:
        clat, clng, _span = anchor
        found.sort(key=lambda f: _metres((f[1], f[2]), (clat, clng)))

    keys = {name: street_key(name) for name, _lat, _lng in found}
    picked: list[tuple[str, float, float]] = []
    for name, lat, lng in found:
        if any(keys[p[0]] == keys[name] and _metres((p[1], p[2]), (lat, lng)) < _STREET_SPACING_M
               for p in picked):
            continue
        picked.append((name, lat, lng))
        if len(picked) == limit:
            break
    return [_street_feature(name, number, lat, lng) for name, lat, lng in picked]
