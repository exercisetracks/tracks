# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Finding a place by its name, the way a map app's search box does.

What people type into that box is rarely the name exactly: it is half a name
("granite pe"), a name with a slip in it ("graniet peak", "starbcks"), a name
without its accents ("pinon"), or a name with a word more or less than the
map has. Each of those has to find the place, and fast enough to answer as
they type.

Three steps:

1. Every typed word is looked up in the words that occur in names
   (search_words, built by app.services.search_words). A word nobody's name
   contains, or only a handful do, is most likely misspelt, and the words one
   letter away (two, for long words) that many names do contain are taken as
   what was meant. The last word may be half typed, so it is looked up as the
   start of a word, and corrected as one.

2. The names' full-text index is searched for names containing every word —
   each as typed, or as one of its corrections, abbreviations or accented
   spellings. This replaced a trigram comparison of the whole query with every
   name: a third of a second a query, tens of thousands of loose matches to
   rank, and still no answer for a typo in any name of two words or more,
   because one wrong letter moved the whole name's similarity less than an
   unrelated name sharing the other word did.

3. The few hundred names found are ranked here, word by word: how well each
   typed word matched (as typed beats corrected, whole beats begun), how much
   of the name the query accounts for, how important the place is, and how
   near the view it is. Postgres orders the candidates only roughly; the
   ranking that decides the list is this one, where it can be read and tested.

When no name has every word, and the query has three or more, it is tried
once more needing all but one: "granite peak trailhead" still finds Granite
Peak when no trailhead of that name is mapped.

SECURITY: the tsquery is built from words that are letters and digits only
(the query's, split on everything else, and the vocabulary's, which holds
nothing else — search_words._is_word), each quoted as a tsquery literal, and
passed as a bound parameter like every other value here.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from sqlalchemy import bindparam, text

from app.services.search_words import fold

from .search_query import _JUNK_KINDS, _POI_ABBREV

# A word this many letters or longer may be corrected; shorter, one letter
# away is a different word more often than a slip ("pak": park, pak, pat…).
_MIN_TYPO = 4
# From this many letters, two slips are allowed.
_TWO_TYPOS = 8
# A word in this many names is a word, however close it is to a commoner one:
# "lane" is not a misspelt "lake".
_KNOWN = 20
# A correction must be this many times commoner than the word as typed.
_COMMONER = 10
# Corrections kept per word: enough for the meant one to be among them,
# few enough that the search stays one index lookup.
_MAX_FIXES = 6
# Names fetched for ranking. The right one is nearly always among the first
# few dozen by Postgres's rough order; the rest is margin.
_CANDIDATES = 200
# How much a better-matching name outweighs a nearer or better-known one: the
# match is raised to this power. At 2, an exact name (1.15) against one
# begun (0.9) is 1.6 times, and nearness (up to 3.3 times) can overturn it: a
# name half typed is more often the place nearby that starts that way than a
# far one called just that. 3 lost a tenth of half-typed names this way.
_SHARPNESS = 2

_ALPHABET = "abcdefghijklmnopqrstuvwxyz"
_WORD = re.compile(r"[^\W_]+")

# Words that say nothing about which place: "the" in a name is not what
# makes it the one meant, and a query missing it is no worse a match.
_STOP = frozenset({"the", "of", "a", "an", "and", "at", "in", "on", "to", "for", "de", "la", "el", "le"})

# Full words → the abbreviation a name may be written with ("mount" also
# finds "Mt Hood"), matched only whole: "st" as a prefix is half the language.
_ABBREV_OF: dict[str, list[str]] = {}
for _short, _longs in _POI_ABBREV.items():
    for _long in _longs:
        if len(_short) > 1:
            _ABBREV_OF.setdefault(_long, []).append(_short)


@dataclass
class _Word:
    text: str                                       # as typed, folded
    partial: bool                                   # may be half typed (the last)
    alts: set[str] = field(default_factory=set)     # abbreviations and accents, as good as typed
    exact_alts: set[str] = field(default_factory=set)   # abbreviations a name may use, whole only
    fixes: dict[str, int] = field(default_factory=dict)  # correction → letters changed
    # A word Postgres leaves out of every name's index ("my", "s" of "Joe's"),
    # so it can be asked for in none: see stop_words.
    unindexed: bool = False

    @property
    def stop(self) -> bool:
        return self.unindexed or self.text in _STOP


def query_words(query: str) -> list[_Word]:
    found = _WORD.findall(fold(query))
    words = [_Word(t, partial=(i == len(found) - 1)) for i, t in enumerate(found)]
    for w in words:
        w.alts.update(_POI_ABBREV.get(w.text, []))
        w.exact_alts.update(_ABBREV_OF.get(w.text, []))
    return words


def _edits1(w: str) -> set[str]:
    """Every string one deletion, swap, change or insertion away."""
    splits = [(w[:i], w[i:]) for i in range(len(w) + 1)]
    out = {a + b[1:] for a, b in splits if b}
    out |= {a + b[1] + b[0] + b[2:] for a, b in splits if len(b) > 1}
    out |= {a + c + b[1:] for a, b in splits if b for c in _ALPHABET if c != b[0]}
    out |= {a + c + b for a, b in splits for c in _ALPHABET}
    out.discard(w)
    return out


def _distance(a: str, b: str) -> int:
    """Letters changed, a swap of two neighbours counting as one."""
    prev2, prev = None, list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cost = a[i - 1] != b[j - 1]
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if prev2 is not None and i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                cur[j] = min(cur[j], prev2[j - 2] + 1)
        prev2, prev = prev, cur
    return prev[len(b)]


def _prefix_distance(typed: str, word: str) -> int:
    """How far `typed` is from being the start of `word`."""
    n = len(typed)
    lengths = range(max(1, n - 2), min(len(word), n + 2) + 1)
    if not lengths:                       # the word is shorter than what was typed
        return _distance(typed, word)
    return min(_distance(typed, word[:k]) for k in lengths)


def _upper(prefix: str) -> str:
    """The first string after every string starting with `prefix`."""
    return prefix[:-1] + chr(ord(prefix[-1]) + 1)


def stop_words(db, words: list[_Word]) -> None:
    """Mark the words the 'english' index leaves out of names.

    Asked of Postgres rather than listed here, so the two cannot disagree. A
    word it drops matches nothing, and left in the query it is worse than
    nothing: with an accented spelling beside it ("my" | "mỹ") the group is
    no longer empty — which to_tsquery would ignore — but requires the
    accented one, and "My Place" is not found.
    """
    gone = {r[0] for r in db.execute(text(
        "SELECT t FROM unnest(CAST(:t AS text[])) t WHERE length(to_tsvector('english', t)) = 0"
    ), {"t": [w.text for w in words]})}
    for w in words:
        w.unindexed = w.text in gone


def _lookup(db, whole: dict[str, list], starts: list[str]) -> tuple[list, list]:
    """Words spelt as any key of `whole`, and the commonest few beginning
    with each of `starts` (as (index from 1, word, folded, places))."""
    exact, begun = [], []
    if whole:
        exact = db.execute(text(
            "SELECT word, folded, places FROM search_words "
            "WHERE folded = ANY(CAST(:k AS text[])) AND places > 0"
        ), {"k": list(whole)}).fetchall()
    if starts:
        # Each start is a range of the sorted words (text_pattern_ops index),
        # read for its commonest few: short index probes, all in one statement.
        begun = db.execute(text(
            "SELECT p.k, w.word, w.folded, w.places "
            "FROM unnest(CAST(:lo AS text[]), CAST(:hi AS text[])) WITH ORDINALITY AS p(lo, hi, k) "
            "CROSS JOIN LATERAL (SELECT word, folded, places FROM search_words "
            "  WHERE folded ~>=~ p.lo AND folded ~<~ p.hi AND places > 0 "
            "  ORDER BY places DESC LIMIT 3) w"
        ), {"lo": starts, "hi": [_upper(s) for s in starts]}).fetchall()
    return exact, begun


def correct(db, words: list[_Word]) -> None:
    """Fill each word's accented spellings and corrections from search_words.

    Two lookups at most. The first finds the words as typed; only a word that
    turns out unknown or rare is then looked for one letter away, which is
    hundreds of probes a word — most queries are spelt right, and skip them.
    """
    asked = [w for w in words if not w.stop]
    last = words[-1] if words[-1].partial and not words[-1].stop else None
    whole = {w.text: [(w, 0)] for w in asked if w is not last}
    exact, begun = _lookup(db, whole, [last.text] if last else [])

    seen: dict[int, list[tuple[str, str, int, int]]] = {id(w): [] for w in words}
    for word, folded, places in exact:
        for w, d in whole.get(folded, []):
            seen[id(w)].append((word, folded, places, d))
    for _, word, folded, places in begun:
        seen[id(last)].append((word, folded, places, 0))

    needy = []
    for w in asked:
        typed = seen[id(w)]
        # Spelt the same but for accents: as good as typed.
        w.alts.update(word for word, folded, _, _ in typed if word != folded and
                      (folded == w.text or not w.partial))
        own = max((places for _, _, places, _ in typed), default=0)
        if own < _KNOWN and len(w.text) >= _MIN_TYPO:
            needy.append((w, own))
    if not needy:
        return

    whole = {}
    starts: list[str] = []
    for w, _ in needy:
        if w is last:
            starts = sorted(v for v in _edits1(w.text) if len(v) >= 3)
        else:
            for v in _edits1(w.text):
                whole.setdefault(v, []).append((w, 1))
    exact, begun = _lookup(db, whole, starts)
    for word, folded, places in exact:
        for w, d in whole.get(folded, []):
            seen[id(w)].append((word, folded, places, d))
    for _, word, folded, places in begun:
        seen[id(last)].append((word, folded, places, 1))

    for w, own in needy:
        fixes = [(d, -places, word) for word, folded, places, d in seen[id(w)]
                 if d > 0 and places >= max(1, own * _COMMONER)
                 and not folded.startswith(w.text)]
        if not fixes and len(w.text) >= _TWO_TYPOS:
            fixes = _far_fixes(db, w, own)
        for d, _, word in sorted(fixes)[:_MAX_FIXES]:
            w.fixes[word] = d


def _far_fixes(db, w: _Word, own: int) -> list[tuple[int, int, str]]:
    """Two slips in a long word. Few letters of a long word are touched by
    two slips, so it still shares most of its trigrams with the meant one —
    unlike a short word, which is why one-slip corrections are generated
    instead."""
    db.execute(text("SELECT set_config('pg_trgm.similarity_threshold', '0.3', true)"))
    rows = db.execute(text(
        "SELECT word, folded, places FROM search_words WHERE folded % :t AND places > 0 "
        "ORDER BY similarity(folded, :t) DESC LIMIT 40"
    ), {"t": w.text}).fetchall()
    out = []
    for word, folded, places in rows:
        d = _prefix_distance(w.text, folded) if w.partial else _distance(w.text, folded)
        if 0 < d <= 2 and places >= max(1, own * _COMMONER):
            out.append((d, -places, word))
    return out


def _lit(word: str, prefix: bool = True) -> str:
    # The words are letters and digits only (see SECURITY above); quoting is
    # a second guard, and keeps a word that is a tsquery operator a word.
    return "'" + word.replace("'", "''") + "'" + (":*" if prefix else "")


def _group(w: _Word, fixes: bool) -> str:
    starts = {w.text, *w.alts, *(w.fixes if fixes else ())}
    if w.partial and len(w.text) >= 5:
        # Half a word is stemmed as if it were one, and can come out longer
        # than the stem of the word it begins: "mechani" stays "mechani",
        # while "mechanical" is indexed as "mechan". A letter or two less
        # finds it; the ranking still checks the name against all of it.
        starts |= {w.text[:-1], w.text[:-2]} - {w.text[:3]}
    alts = [_lit(a) for a in sorted(starts)]
    alts += [_lit(a, prefix=False) for a in sorted(w.exact_alts)]
    return "(" + " | ".join(alts) + ")"


def tsquery(words: list[_Word], fixes: bool = True, leave_out: int | None = None) -> str:
    return " & ".join(_group(w, fixes) for i, w in enumerate(words)
                      if i != leave_out and not w.unindexed)


# Importance by the zoom a place first shows at: a city at 4 is known to
# everyone, a bench at 16 to its street.
_IMPORTANCE_SQL = """CASE
    WHEN min_zoom IS NULL THEN 1.0 WHEN min_zoom <= 2 THEN 4.0 WHEN min_zoom <= 4 THEN 3.0
    WHEN min_zoom <= 7 THEN 2.0 WHEN min_zoom <= 10 THEN 1.3 ELSE 0.8 END"""


def importance(min_zoom) -> float:
    if min_zoom is None:
        return 1.0
    for z, v in ((2, 4.0), (4, 3.0), (7, 2.0), (10, 1.3)):
        if min_zoom <= z:
            return v
    return 0.8


def _candidates(db, tsq: str, plain: str, raw: str, anchor_params: dict, proximity_sql: str,
                towns: bool = False):
    # A fixed fragment, never user input: towns only, for "cafes in <town>".
    only = "AND kind = 'locality'" if towns else ""
    sql = f"""
        SELECT name, kind, kind_detail, lat, lng, source, min_zoom, ele_ft, state
        FROM poi_search
        WHERE to_tsvector('english', name) @@ to_tsquery('english', :tsq)
          AND (kind_detail IS NULL OR kind_detail NOT IN :junk)
          {only}
        -- Rough: the name exactly, then names that begin with what was
        -- typed (someone part way through typing it), then as typed before
        -- corrected, scaled by
        -- importance and nearness. rank() below decides; this only has to
        -- keep the meant place inside the first {_CANDIDATES}.
        ORDER BY (CASE WHEN lower(name) = lower(:raw) THEN 3.0
                       WHEN name ILIKE :begins ESCAPE '\\' THEN 2.5
                       WHEN to_tsvector('english', name) @@ to_tsquery('english', :plain) THEN 1.5
                       ELSE 1.0 END)
                 * {_IMPORTANCE_SQL} * ({proximity_sql}) DESC
        LIMIT {_CANDIDATES}
    """
    begins = raw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    params = {"tsq": tsq, "plain": plain, "raw": raw, "begins": begins, "junk": _JUNK_KINDS, **anchor_params}
    return db.execute(text(sql).bindparams(bindparam("junk", expanding=True)), params).fetchall()


def _word_score(w: _Word, nw: str) -> float:
    """How well one typed word matches one word of a name, 0 to 1."""
    t = w.text
    if nw == t or nw in w.alts or nw in w.exact_alts:
        return 1.0
    if nw in (t + "s", t + "es") or t in (nw + "s", nw + "es"):
        return 0.95
    if w.partial and (nw.startswith(t) or any(nw.startswith(a) for a in w.alts)):
        # Half typed and so far right. A longer remainder is a little less
        # likely the word meant, so "pe" prefers "peak" to "peninsula".
        return 0.9 - 0.01 * min(10, len(nw) - len(t))
    for fix, d in w.fixes.items():
        f = fold(fix)
        if nw == f or (w.partial and nw.startswith(f)):
            return 0.8 if d == 1 else 0.7
        if nw in (f + "s", f + "es"):
            return 0.75
    if nw.startswith(t):
        # A whole word that only begins this one: "park" in "Parker".
        return 0.65
    # What the stemmer matched: "running" and "runs".
    common = len(_common_prefix(nw, t))
    if common >= 4 and common >= min(len(nw), len(t)) - 3:
        return 0.75
    return 0.0


def _common_prefix(a: str, b: str) -> str:
    n = 0
    while n < min(len(a), len(b)) and a[n] == b[n]:
        n += 1
    return a[:n]


def text_score(words: list[_Word], name: str) -> float:
    """How well the query matches a name: 0 to about 1.15."""
    name_words = _WORD.findall(fold(name))
    if not name_words:
        return 0.0
    if [w.text for w in words] == name_words:
        return 1.15
    used: set[int] = set()
    positions: list[int] = []
    total, counted = 0.0, 0
    for w in words:
        best, at = 0.0, -1
        for i, nw in enumerate(name_words):
            if i in used:
                continue
            s = _word_score(w, nw)
            if s > best:
                best, at = s, i
        if at >= 0:
            used.add(at)
            positions.append(at)
        if w.stop and best == 0:
            continue                      # "the" missing from the name costs nothing
        total += best
        counted += 1
    if not counted:
        return 0.0
    covered = total / counted
    meaningful = [i for i, nw in enumerate(name_words) if nw not in _STOP] or list(range(len(name_words)))
    name_cover = sum(1 for i in meaningful if i in used) / len(meaningful)
    in_order = 0.03 if positions == sorted(positions) and len(positions) > 1 else 0.0
    return covered * (0.8 + 0.2 * name_cover) + in_order


def proximity(lat: float, lng: float, anchor) -> float:
    """endpoints._PROXIMITY, for a row already fetched."""
    if anchor is None:
        return 1.0
    clat, clng, span = anchor
    coslat2 = max(0.05, math.cos(math.radians(clat)) ** 2)
    d2 = (lat - clat) ** 2 + (lng - clng) ** 2 * coslat2
    return 0.6 + 1.4 / (1.0 + d2 / (span * 0.75) ** 2)


def rank(words: list[_Word], rows, anchor, floor: float = 0.0) -> list:
    """Rows best first, each scored on its own name (see the module notes)."""
    scored = []
    for row in rows:
        m = row._mapping
        match = text_score(words, m["name"] or "")
        if match <= floor:
            continue
        # Importance tips a strong match and barely a weak one: being famous
        # is a reason to prefer one of the places that might have been meant,
        # not to answer a different question ("crescent lake" is not Salt
        # Lake City).
        weight = 1.0 + (importance(m["min_zoom"]) - 1.0) * min(1.0, max(0.0, (match - 0.6) / 0.4))
        scored.append((match ** _SHARPNESS * weight * proximity(m["lat"], m["lng"], anchor), row))
    scored.sort(key=lambda s: -s[0])
    return [row for _, row in scored]


def name_search_rows(db, query: str, anchor, anchor_params: dict, proximity_sql: str,
                     towns: bool = False) -> list:
    """Places named like `query`, best first; with `towns`, towns only."""
    words = query_words(query)
    if not words:
        return []
    stop_words(db, words)
    if all(w.unindexed for w in words):
        return []
    correct(db, words)
    tsq, plain = tsquery(words), tsquery(words, fixes=False)
    rows = _candidates(db, tsq, plain, query, anchor_params, proximity_sql, towns)
    if rows:
        return rank(words, rows, anchor)

    meaningful = [i for i, w in enumerate(words) if not w.stop]
    if len(meaningful) < 3:
        return []
    found: dict = {}
    for leave in meaningful:
        for row in _candidates(db, tsquery(words, leave_out=leave),
                               tsquery(words, fixes=False, leave_out=leave),
                               query, anchor_params, proximity_sql, towns):
            m = row._mapping
            found.setdefault((m["name"], m["lat"], m["lng"]), row)
    # One word of three unmatched scores at most two thirds; under a half,
    # the name shares too little with the query to be offered.
    return rank(words, list(found.values()), anchor, floor=0.5)
