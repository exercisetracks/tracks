# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The words search corrects a query against (the search_words table).

A misspelt word is put right by looking for words one or two letters away
from it among the words that occur in names — 160 thousand of them, against
1.4 million names — and searching the names' word index with what it finds.
See app.routes.poi.name_search for that side.

The list is rebuilt whole, in a few seconds, whenever the places or streets
behind it change: map_builds.drain calls refresh_if_changed every pass, which
compares the tables' write counters (pg_stat_user_tables) with the ones seen at
the last rebuild. Rebuilding whole rather than adding an area's words keeps no
count from going stale when an area is removed, and costs about what working
out which words left would.

Place words are Postgres's own split of a name (ts_stat over the 'simple'
configuration: unstemmed, as typed); street words are streets.street_tokens,
the split address and corner search already use, so a word corrected for an
address is one those searches can find.
"""
from __future__ import annotations

import logging
import unicodedata
from collections import Counter

from sqlalchemy import text

logger = logging.getLogger(__name__)

# The tables the words come from. A write to any of them may add or remove one.
_SOURCES = ("poi_search", "street_addresses", "street_junctions", "address_ranges")

# Write counters at the last rebuild, per process. None means not yet in this
# process, so the first pass rebuilds: the counters say nothing about writes
# made while no process was watching.
_seen: tuple | None = None


def fold(s: str) -> str:
    """Lower case without accents: "Piñon" → "pinon". Nobody types the accent."""
    decomposed = unicodedata.normalize("NFKD", s.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _is_word(w: str) -> bool:
    # Letters and digits only. Postgres's parser also emits hyphenated
    # compounds and URLs as single words; a correction is a word somebody
    # types, and these words are later quoted into a tsquery, where only plain
    # words are known to be safe.
    return bool(w) and all(c.isalnum() for c in w)


def _signature(db) -> tuple:
    rows = db.execute(text(
        "SELECT relname, n_tup_ins + n_tup_upd + n_tup_del FROM pg_stat_user_tables "
        "WHERE relname IN :names ORDER BY relname"
    ).bindparams(names=_SOURCES)).fetchall()
    return tuple(tuple(r) for r in rows)


def refresh_if_changed(db) -> bool:
    """Rebuild the list when its sources have been written since the last time."""
    global _seen
    signature = _signature(db)
    if signature == _seen:
        return False
    count = refresh(db)
    db.commit()
    # The counters from before the rebuild, not after: a write that landed
    # while it ran then differs from them and is caught by the next pass.
    _seen = signature
    logger.info("Search words rebuilt: %d", count)
    return True


def refresh(db) -> int:
    """Replace the whole list from the names now indexed. Returns its size.

    Not committed here: the caller's transaction swaps it in at once, so a
    search never sees the list half rebuilt.
    """
    places: Counter = Counter()
    for word, ndoc in db.execute(text(
        "SELECT word, ndoc FROM ts_stat('SELECT to_tsvector(''simple'', name) FROM poi_search')"
    )):
        if _is_word(word):
            places[word] += ndoc

    from app.routes.poi.streets import street_tokens
    names = {r[0] for r in db.execute(text("SELECT DISTINCT street FROM street_addresses"))}
    names |= {r[0] for r in db.execute(text("SELECT DISTINCT unnest(names) FROM street_junctions"))}
    names |= {r[0] for r in db.execute(text("SELECT DISTINCT street FROM address_ranges"))}
    streets: Counter = Counter()
    for name in names:
        for token in set(street_tokens(name)):
            streets[token] += 1

    words = sorted(set(places) | set(streets))
    db.execute(text("DELETE FROM search_words"))
    for i in range(0, len(words), 50_000):
        chunk = words[i:i + 50_000]
        db.execute(text(
            "INSERT INTO search_words (word, folded, places, streets) "
            "SELECT * FROM unnest(CAST(:w AS text[]), CAST(:f AS text[]), "
            "CAST(:p AS int[]), CAST(:s AS int[]))"
        ), {"w": chunk, "f": [fold(w) for w in chunk],
            "p": [places[w] for w in chunk], "s": [streets[w] for w in chunk]})
    return len(words)
