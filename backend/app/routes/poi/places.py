# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Where the place in "cafes in LA" or "cafes in Los Angeles, CA" is.

The search box splits such a query at "in"/"near" (query_shapes.split_near)
and asks this module where the second half points. That used to be the name
search, top hit: "LA" became a search for names containing the word "la",
and "los angeles ca" for names containing "ca" as well, which no town's name
does. A place said this way is a town or a state, and is answered from the
gazetteer's towns (poi_search rows of kind 'locality'), which come in two
kinds:

- GNIS "Populated Place" rows: every US town and hamlet, each with its state
  code, all equally important (min_zoom 10).
- Natural Earth cities: a few thousand worldwide, without a state, but
  ranked — min_zoom 2 for a capital, 3 for the largest cities, up to 9.

So a typed town is looked up by name among both: a state, when one was
typed, picks among the GNIS namesakes, and a Natural Earth city at the same
spot says how big the town is, which sets how far "in" it reaches. Without a
state the namesake nearest the view wins when there is one within reach (a
town of that name nearby is the one meant), else the biggest city of the
name: "portland" from anywhere else is the one with a million people.

Read in this order, first that answers:

1. A nickname, the whole of what was typed ("la", "nyc"). Before the state
   codes, so "LA" is Los Angeles; Louisiana is "louisiana", or a town
   followed by "LA" ("baton rouge la").
2. A trailing state, as its code or its name ("…, CA", "… california"),
   with an optional "USA". Alone, it is the state: its towns' extent.
3. The town's name exactly, "st" and "saint" (and "mt", "ft") read alike.
4. The town's name misspelt or half typed (the name search, towns only).
5. Any place's name ("near mt hood"), as the search box always did.

Nothing here leaves the server, and nothing is interpolated into SQL: the
typed text reaches a statement only as bound parameters, and the two
fragments built here are module constants.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

from sqlalchemy import bindparam, text

from app.services.search_words import fold

_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia",
    "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois",
    "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana",
    "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan",
    "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana",
    "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey",
    "NM": "New Mexico", "NY": "New York", "NC": "North Carolina", "ND": "North Dakota",
    "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
    "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee",
    "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington",
    "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming", "PR": "Puerto Rico",
    "VI": "US Virgin Islands", "GU": "Guam", "AS": "American Samoa",
    "MP": "Northern Mariana Islands",
}
_STATE_NAMES = sorted(((name.lower(), code) for code, name in _STATES.items()),
                      key=lambda pair: -len(pair[0]))

# What people call the biggest cities instead of their names: the whole of
# what was typed, never a word within it ("la" is also a word of names).
_NICKNAMES = {
    "la": ("los angeles", "CA"),
    "nyc": ("new york", "NY"),
    "sf": ("san francisco", "CA"),
    "dc": ("washington", "DC"),
    "slc": ("salt lake city", "UT"),
    "philly": ("philadelphia", "PA"),
    "vegas": ("las vegas", "NV"),
    "nola": ("new orleans", "LA"),
    "okc": ("oklahoma city", "OK"),
    "kc": ("kansas city", "MO"),
    "atl": ("atlanta", "GA"),
}

_COUNTRY = ("united states of america", "united states", "usa", "us")

# Words a town's name is spelt either way with: "St. Louis" in Natural Earth
# is "Saint Louis" in GNIS.
_SAME_WORD = {"st": "saint", "saint": "st", "mt": "mount", "mount": "mt", "ft": "fort", "fort": "ft"}

# A town's name with everything but letters and digits made one space, as
# key() does in Python: "St.  Paul" and "st paul" meet. Indexed as
# idx_poi_search_town_key (app.main).
KEY_SQL = "btrim(regexp_replace(lower(name), '[^a-z0-9]+', ' ', 'g'))"

# A Natural Earth city and a GNIS town this close are one place.
_SAME_TOWN_KM = 40.0
# A namesake this near the view (or within the view) is the one meant.
_LOCAL_KM = 100.0


def key(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def _km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    k = math.cos(math.radians((lat1 + lat2) / 2))
    return math.hypot(lat1 - lat2, (lng1 - lng2) * k) * 111.32


def _reach_km(min_zoom) -> float:
    """How far "in" a town reaches, from how big it is: a city's cafes are
    across a metro area, a village's are in the village."""
    if min_zoom is None or min_zoom > 7:
        return 10.0
    if min_zoom <= 3:
        return 40.0
    if min_zoom <= 4:
        return 30.0
    if min_zoom <= 5:
        return 20.0
    return 12.0


@dataclass
class Place:
    """A town (a point and how far it reaches) or a state (its towns' box)."""
    name: str
    lat: float
    lng: float
    reach_km: float | None = None
    box: tuple[float, float, float, float] | None = None   # w, s, e, n

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        if self.box is not None:
            return self.box
        dlat = self.reach_km / 111.32
        dlng = dlat / max(0.05, math.cos(math.radians(self.lat)))
        return (self.lng - dlng, self.lat - dlat, self.lng + dlng, self.lat + dlat)

    @property
    def anchor(self) -> tuple[float, float, float]:
        """The search anchor: the place, and its size as the span nearness
        is measured on."""
        w, s, e, n = self.bounds
        return (self.lat, self.lng, max(e - w, n - s, 0.05))

    def holds(self, lat: float, lng: float) -> bool:
        if self.box is not None:
            w, s, e, n = self.box
            return w <= lng <= e and s <= lat <= n
        return _km(self.lat, self.lng, lat, lng) <= self.reach_km


def split_state(k: str) -> tuple[str, str | None]:
    """"los angeles ca" → ("los angeles", "CA"); "california" → ("", "CA")."""
    for country in _COUNTRY:
        if k.endswith(" " + country):
            k = k[: -len(country) - 1].strip()
            break
    for name, code in _STATE_NAMES:
        if k == name:
            return "", code
        if k.endswith(" " + name):
            return k[: -len(name) - 1].strip(), code
    words = k.split()
    if words and words[-1].upper() in _STATES:
        return " ".join(words[:-1]), words[-1].upper()
    return k, None


def _spellings(k: str) -> list[str]:
    words = k.split()
    out = {k}
    for i, w in enumerate(words):
        if w in _SAME_WORD:
            out.add(" ".join(words[:i] + [_SAME_WORD[w]] + words[i + 1:]))
    return sorted(out)


def resolve_place(db, typed: str, anchor, near_search=None, exact: bool = False) -> Place | None:
    """Where `typed` ("LA", "Los Angeles, CA", "california") is, or None.

    `anchor` is the view's (lat, lng, span), for choosing among namesakes.
    `near_search(text, towns)` is the name search (its rows, best first),
    for misspellings and for places that are not towns; `exact` leaves it out, for a query that did
    not say "in" and so has to name a place exactly to be read as one.
    """
    k = key(typed)
    if not k:
        return None
    if k in _NICKNAMES:
        town, code = _NICKNAMES[k]
        return _town(db, town, code, anchor)
    rest, code = split_state(k)
    if code and not rest:
        # "new york" is the city before it is the state, because that is
        # what people mean by it; "california" has no such city.
        return _town(db, k, None, anchor, big_only=True) or _state(db, code, anchor)
    if code:
        nick = _NICKNAMES.get(rest)
        if nick and nick[1] == code:
            return _town(db, nick[0], code, anchor)
        found = _town(db, rest, code, anchor)
        if found:
            return found
    # Without a state, or a word that only looked like one ("grand ma").
    found = _town(db, k, None, anchor)
    if found or exact or near_search is None:
        return found
    if code:
        found = _fuzzy(near_search(rest, True), code)
        if found:
            return found
    return _fuzzy(near_search(k, True), None) or _fuzzy(near_search(typed, False), None, towns=False)


def _town(db, k: str, code: str | None, anchor, big_only: bool = False) -> Place | None:
    sql = text(f"""
        SELECT name, state, lat, lng, min_zoom FROM poi_search
        WHERE kind = 'locality' AND {KEY_SQL} IN :keys
        LIMIT 300
    """).bindparams(bindparam("keys", expanding=True))
    rows = db.execute(sql, {"keys": _spellings(k)}).fetchall()
    gnis = [r for r in rows if r.state and (code is None or r.state == code)]
    cities = [r for r in rows if not r.state and r.min_zoom is not None]

    # One candidate per place: a city takes its GNIS namesake's name and
    # state, and the GNIS town takes the city's size.
    towns = []
    for city in cities:
        twin = min(gnis, key=lambda g: _km(g.lat, g.lng, city.lat, city.lng), default=None)
        if twin is not None and _km(twin.lat, twin.lng, city.lat, city.lng) > _SAME_TOWN_KM:
            twin = None
        if code and twin is None:
            continue   # a city of the name, not in the state asked for
        name = f"{twin.name}, {twin.state}" if twin else city.name
        towns.append((city.min_zoom, name, city.lat, city.lng))
    if big_only:
        towns = [t for t in towns if t[0] <= 4]
    else:
        for g in gnis:
            if not any(_km(g.lat, g.lng, t[2], t[3]) <= _SAME_TOWN_KM for t in towns):
                towns.append((None, f"{g.name}, {g.state}", g.lat, g.lng))
    if not towns:
        return None

    def far(t) -> float:
        return _km(anchor[0], anchor[1], t[2], t[3]) if anchor else 0.0

    if anchor:
        local_km = max(_LOCAL_KM, anchor[2] * 111.32 * 0.75)
        nearby = [t for t in towns if far(t) <= local_km]
        if nearby:
            towns = nearby
    best = min(towns, key=lambda t: (99 if t[0] is None else t[0], far(t)))
    size = best[0] if best[0] is not None else _city_at(db, best[2], best[3])
    return Place(best[1], best[2], best[3], reach_km=_reach_km(size))


# A Natural Earth city this close to a town is the town, whatever either is
# called: GNIS's "Washington" is Natural Earth's "Washington, D.C.".
_SAME_SPOT_KM = 5.0


def _city_at(db, lat: float, lng: float):
    """The min_zoom of a Natural Earth city at this spot, or None."""
    row = db.execute(text("""
        SELECT lat, lng, min_zoom FROM poi_search
        WHERE kind = 'locality' AND state IS NULL AND min_zoom IS NOT NULL
        ORDER BY point(lng, lat) <-> point(:lng, :lat)
        LIMIT 1
    """), {"lat": lat, "lng": lng}).first()
    if row is None or _km(lat, lng, row.lat, row.lng) > _SAME_SPOT_KM:
        return None
    return row.min_zoom


def _state(db, code: str, anchor) -> Place | None:
    """A state is where its towns are. The extreme percent either way is
    left out: Alaska's furthest islands are across the date line."""
    row = db.execute(text("""
        SELECT percentile_cont(0.01) WITHIN GROUP (ORDER BY lng) AS w,
               percentile_cont(0.01) WITHIN GROUP (ORDER BY lat) AS s,
               percentile_cont(0.99) WITHIN GROUP (ORDER BY lng) AS e,
               percentile_cont(0.99) WITHIN GROUP (ORDER BY lat) AS n
        FROM poi_search WHERE kind = 'locality' AND state = :code
    """), {"code": code}).one()
    if row.w is None:
        return None
    pad = 0.1
    box = (row.w - pad, row.s - pad, row.e + pad, row.n + pad)
    lat, lng = (row.s + row.n) / 2, (row.w + row.e) / 2
    if anchor and box[0] <= anchor[1] <= box[2] and box[1] <= anchor[0] <= box[3]:
        # Already looking at the state: its nearest, not its middle's.
        lat, lng = anchor[0], anchor[1]
    return Place(_STATES[code], lat, lng, box=box)


# A place that is not a town ("near mt hood") reaches this far.
_LANDMARK_KM = 30.0


def _fuzzy(rows, code: str | None, towns: bool = True) -> Place | None:
    """The best of the name search's rows, in the state asked for."""
    for r in rows:
        if code and r.state != code:
            continue
        name = f"{r.name}, {r.state}" if r.state else r.name
        reach = _reach_km(r.min_zoom) if towns else _LANDMARK_KM
        return Place(name, r.lat, r.lng, reach_km=reach)
    return None


def says(name: str, typed: str) -> bool:
    """Whether a name holds what was typed, word for word and in order, the
    last word perhaps half typed: "Hole in the Wall" for "hole in the wa"."""
    have, want = fold(name).split(), fold(typed).split()
    have = [key(w) for w in have]
    want = [key(w) for w in want if key(w)]
    if not want:
        return False
    for i in range(len(have) - len(want) + 1):
        window = have[i:i + len(want)]
        if window[:-1] == want[:-1] and window[-1].startswith(want[-1]):
            return True
    return False
