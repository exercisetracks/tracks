# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Looking up a street corner by the names of the two streets.

The normalisation here has to match what the importer stored, so both sides
call `street_tokens` — see app.services.street_junctions for the writing half.
"""

from __future__ import annotations

import re

from sqlalchemy import String, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY

_TEXT_ARRAY = ARRAY(String)

# Street-type words, dropped so "Maple", "Maple St" and "Maple Street" are the
# same query. Directionals are deliberately NOT here: North Broadway and South
# Broadway are different streets, and collapsing them would answer the wrong
# corner with complete confidence.
_STREET_TYPES = {
    "street", "st", "avenue", "ave", "av", "road", "rd", "drive", "dr",
    "lane", "ln", "boulevard", "blvd", "court", "ct", "circle", "cir",
    "place", "pl", "way", "trail", "trl", "parkway", "pkwy", "highway",
    "hwy", "terrace", "ter", "loop", "run", "path", "alley", "aly",
    "plaza", "plz", "square", "sq", "crescent", "cres", "close", "walk",
    "row", "bend", "pass", "point", "pt", "ridge", "rdg", "spur", "route",
    "rte", "expressway", "expy", "freeway", "fwy", "turnpike", "tpke",
}

# A directional as typed and as mapped: "1234 N Juniper St" is North
# Juniper Street, and OpenStreetMap spells the word out ("North") far more
# often than not, while the people searching abbreviate it. The stored words
# keep whichever spelling the map used, so a query's directional stands for
# both (word_options) rather than every area's index being rebuilt to one.
# North and South stay apart: only the two spellings of one direction meet.
_DIRECTIONS = {
    "n": "north", "s": "south", "e": "east", "w": "west",
    "ne": "northeast", "nw": "northwest", "se": "southeast", "sw": "southwest",
}
_SPELLINGS = {}
for _short, _long in _DIRECTIONS.items():
    _SPELLINGS[_short] = _SPELLINGS[_long] = [_long, _short]

def is_directional(token: str) -> bool:
    return token in _SPELLINGS


def word_options(words: list[list[str]]) -> list[list[str]]:
    """Each street word's alternatives, a directional standing for both of
    its spellings: [["n"], ["park"]] → [["north", "n"], ["park"]]. ("E
    Street" then also finds East Street: a far smaller miss than every
    "N Main St" finding nothing.)"""
    out = []
    for options in words:
        merged: list[str] = []
        for word in options:
            for spelling in _SPELLINGS.get(word, [word]):
                if spelling not in merged:
                    merged.append(spelling)
        out.append(merged)
    return out


def words_where(words: list[list[str]], undirected: bool = False) -> tuple[str, dict, list]:
    """The WHERE fragment for a street of these words: each word one of its
    list; with `undirected`, a street of these words and no others, so no
    directional ("N Park Blvd" may be Park Boulevard, not Old Park
    Road). Parameter names are generated here, never taken from the query."""
    sure = [w[0] for w in words if len(w) == 1]
    clauses, params, binds = [], {}, []
    if sure:
        clauses.append("tokens @> :sure")
        params["sure"] = sure
        binds.append(bindparam("sure", type_=_TEXT_ARRAY))
    for i, options in enumerate(w for w in words if len(w) > 1):
        clauses.append(f"tokens && :any{i}")
        params[f"any{i}"] = options
        binds.append(bindparam(f"any{i}", type_=_TEXT_ARRAY))
    if undirected:
        clauses.append("tokens <@ :only")
        params["only"] = sorted({w for options in words for w in options})
        binds.append(bindparam("only", type_=_TEXT_ARRAY))
    return " AND ".join(clauses), params, binds


# The street types written short, and the word each stands for, so a
# street's type can be compared whichever way it was written.
_TYPE_SPELLINGS = {
    "st": "street", "ave": "avenue", "av": "avenue", "rd": "road", "dr": "drive",
    "ln": "lane", "blvd": "boulevard", "ct": "court", "cir": "circle",
    "pl": "place", "trl": "trail", "pkwy": "parkway", "hwy": "highway",
    "ter": "terrace", "aly": "alley", "plz": "plaza", "sq": "square",
    "cres": "crescent", "pt": "point", "rdg": "ridge", "rte": "route",
    "expy": "expressway", "fwy": "freeway", "tpke": "turnpike",
}


def street_type(name: str) -> str | None:
    """The street's type, written out: "N Park Blvd" → "boulevard", "Park
    Avenue North" → "avenue"; None when the name has none. The last type
    word, so "Park Place Drive" is a drive."""
    found = None
    for word in re.split(r"[^a-z0-9]+", name.lower()):
        if word in _STREET_TYPES:
            found = _TYPE_SPELLINGS.get(word, word)
    return found


def street_tokens(name: str) -> list[str]:
    """"North Maple St." → ["north", "maple"].

    Numbered streets keep their number as the word — "5th" stays "5th" — and
    the ordinal suffix is normalised away so "5th", "5" and "fifth" do not
    fragment into three different corners. Everything is lower-cased; anything
    that is only a street type contributes nothing.
    """
    words = [w for w in re.split(r"[^a-z0-9]+", name.lower()) if w]
    tokens = []
    for word in words:
        if word in _STREET_TYPES:
            continue
        # 5th/5TH/05 → 5, so the three spellings of one street agree.
        ordinal = re.fullmatch(r"(\d+)(st|nd|rd|th)", word)
        if ordinal:
            word = ordinal.group(1)
        elif word.isdigit():
            word = str(int(word))
        tokens.append(word)
    return tokens


def find_intersections(db, first: str, second: str, anchor, limit: int):
    """Corners where a street matching `first` meets one matching `second`.

    Both sides must contribute at least one real word; "the and a" is not a
    corner. Returns rows shaped like the POI rows the rest of search returns,
    so the caller can format them the same way.
    """
    a = street_tokens(first)
    b = street_tokens(second)
    if not a or not b or set(a) == set(b):
        return []

    where, params, binds = words_where(word_options([[t] for t in a + b]))
    params["limit"] = limit
    if anchor is not None:
        clat, clng, _span = anchor
        params.update(clat=clat, clng=clng)
        order = ("((lat - :clat) * (lat - :clat) + "
                 "(lng - :clng) * (lng - :clng)) ASC")
    else:
        order = "id ASC"

    sql = f"""
        SELECT id, lat, lng, names
        FROM street_junctions
        WHERE {where}
        ORDER BY {order}
        LIMIT :limit
    """
    statement = text(sql).bindparams(*binds)
    return db.execute(statement, params).fetchall()
