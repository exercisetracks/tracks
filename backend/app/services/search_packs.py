# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Search packs: what a phone needs to search a map cell with no signal.

## Why the server builds them

Offline search used to arrive on the phone as JSON exports: every place,
street corner and house number in an area's box, plus the Census Bureau's
blocks a page at a time. The phone then did the server's work over again:
it merged each export into the files it already had, worked out every
street's words, and built and pruned a database of its own for the blocks.
That is the server's job. So the server builds each cell's search data
here, as a read-only SQLite file, and the phone downloads it like any other
map pack (map_packs) and only reads it. Nothing is merged, worded or
indexed on the phone.

## What a pack holds

One z8 cell's rows, each row in exactly one cell (the cell its point falls
in, by the same formula the map's tiles use): so the packs of neighbouring
cells never hold the same row twice, and a phone reads any number of them
side by side.

| Table | From | For |
|---|---|---|
| `places` | poi_search | names and categories ("crescent lake", "cafes") |
| `streets`, `street_words` | every street name below, with its words | finding a street by the words typed |
| `corners`, `corner_names`, `corner_words` | street_junctions | "High St and Monroe Ave" |
| `houses` | street_addresses | "123 Maple St" |
| `blocks` | address_ranges | a number nobody mapped, placed along its block |

A street's words are worked out here, as the server's own search reads them
(`streets.street_tokens`, each written out as `_WRITTEN_OUT` writes it), and
stored once per name. The phone works out only the words of what was typed,
with the same tables (spec/street_words.yaml). The category table every
cell shares is a pack of its own (`shared/search`, `build_shared`), so a
phrase added to it costs a phone one small file, not every cell again.

The schema is in SCHEMA below. spec/fixtures/search_pack.sqlite and
search_shared.sqlite are packs built from known rows
(tests/test_services/test_search_packs.py), which the phone's tests search,
so both sides read the same files.

## Versions

A pack's version moves when its rows can have: the areas near the cell (id
and last change), each area's index markers (map_builds.AREA_INDEXES, which
a backfill rewrites without changing the area), the POI build's digest of
the cell, the word tables, FORMAT and REVISION. A cell whose areas are
still being indexed is not offered at all (`pending`), so a phone never
keeps half of one as if it were whole.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from pathlib import Path

from sqlalchemy import bindparam, text

# The layout a phone must read. Bump only when a phone that reads the last
# one could not read the new one (a table or column it reads renamed or
# gone): the phone says which it reads (`search=` on the manifest), and is
# offered packs only of that one, so an older phone goes without offline
# search until it is updated rather than misreading a pack.
FORMAT = 1

# Bump when the rows change but a phone reading FORMAT still reads them (a
# table added, a fix to what is written): every cell's version moves, and
# phones fetch them again.
REVISION = 1

# Each table's rows in bytes on disk, with their share of the streets and
# indexes, and an empty pack's tables: enough to budget a phone's storage
# before a pack is built. Measured on the three largest cells of two US
# areas (2026-12), where house numbers were two thirds of each.
_ROW_BYTES = {"places": 80, "corners": 130, "houses": 57, "blocks": 80}
_EMPTY_BYTES = 48 << 10

SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
-- `search` is the name lower-cased (Unicode, as the phone lower-cases a
-- query), so the phone works nothing out per row and relies on no SQLite
-- lower(), which knows only ASCII unless built with ICU. `detail` only
-- where it says more than `kind`.
CREATE TABLE places (name TEXT NOT NULL, search TEXT NOT NULL, kind TEXT, detail TEXT,
                     lat REAL NOT NULL, lng REAL NOT NULL);
-- `words`: how many words the name has, so "a street of these words and no
-- others" is all of them and that many.
CREATE TABLE streets (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, words INTEGER NOT NULL);
CREATE TABLE street_words (word TEXT NOT NULL, street INTEGER NOT NULL,
                           PRIMARY KEY (word, street)) WITHOUT ROWID;
-- `id` is the OSM node, the order corners are listed in with no position.
CREATE TABLE corners (id INTEGER PRIMARY KEY, lat REAL NOT NULL, lng REAL NOT NULL);
CREATE TABLE corner_names (corner INTEGER NOT NULL, pos INTEGER NOT NULL, street INTEGER NOT NULL,
                           PRIMARY KEY (corner, pos)) WITHOUT ROWID;
CREATE INDEX corner_names_street ON corner_names (street);
-- Every word of every street meeting there: "Maple and Broadway" is a
-- corner holding both, as the server's street_junctions.tokens.
CREATE TABLE corner_words (word TEXT NOT NULL, corner INTEGER NOT NULL,
                           PRIMARY KEY (word, corner)) WITHOUT ROWID;
-- `value` is the number's leading whole number ("123A" is 123).
CREATE TABLE houses (street INTEGER NOT NULL, number TEXT NOT NULL, value INTEGER, city TEXT,
                     lat REAL NOT NULL, lng REAL NOT NULL);
CREATE INDEX houses_street ON houses (street);
-- One block of one street: the numbers on either side (lf/lt left, rf/rt
-- right, the first at the line's first point, parity O, E or B) and the
-- block as an encoded polyline with its middle. A side with no numbers is
-- null. Ordered as the server orders them.
CREATE TABLE blocks (id INTEGER PRIMARY KEY, street INTEGER NOT NULL, line TEXT NOT NULL,
                     lat REAL NOT NULL, lng REAL NOT NULL,
                     lf INTEGER, lt INTEGER, lp TEXT, rf INTEGER, rt INTEGER, rp TEXT);
CREATE INDEX blocks_street ON blocks (street);
"""

SHARED_SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE categories (phrase TEXT NOT NULL, kind TEXT NOT NULL, PRIMARY KEY (phrase, kind)) WITHOUT ROWID;
CREATE TABLE filler (word TEXT PRIMARY KEY) WITHOUT ROWID;
"""

# The z8 cell a row's point falls in: map_packs._lonlat_to_tile, in SQL, so
# a row is in exactly one cell's pack and counted in that one's estimate.
_CELL_X = "LEAST(GREATEST(floor((lng + 180.0) / 360.0 * 256), 0), 255)::int"
_CELL_Y = ("LEAST(GREATEST(floor((1.0 - asinh(tan(radians(LEAST(GREATEST(lat, -85.0511), 85.0511))))"
           " / pi()) / 2.0 * 256), 0), 255)::int")
# The box is the position index's prefilter (idx_*_geo, app.main); the cell
# formula decides.
_IN_CELL = f"point(lng, lat) <@ box(point(:w, :s), point(:e, :n)) AND {_CELL_X} = :x AND {_CELL_Y} = :y"

# What the offline search leaves out, as the server's: administrative and
# place-label rows are the basemap's furniture, not something a person
# searches for, and a blank name can never be typed.
_OFFERED = """name IS NOT NULL AND name != ''
      AND (kind_detail IS NULL OR kind_detail NOT IN :junk)
      AND (kind IS NULL OR kind NOT IN (
          'locality', 'neighbourhood', 'macrohood', 'microhood',
          'administrative', 'country', 'region', 'county', 'borough', 'pseudo'))"""
_PLACES = f"""
    SELECT name, kind, kind_detail, lat, lng FROM poi_search
    WHERE {_IN_CELL} AND {_OFFERED}
    ORDER BY id
"""

_TABLES = {
    "corners": "street_junctions",
    "houses": "street_addresses",
    "blocks": "address_ranges",
}


def words_fingerprint() -> str:
    """The word tables a pack's street words were worked out with."""
    from app.spec.street_words import STREET_ABBREVIATIONS, STREET_DIRECTIONS, STREET_TYPES
    tables = json.dumps([STREET_TYPES, STREET_DIRECTIONS, STREET_ABBREVIATIONS], sort_keys=True)
    return hashlib.sha256(tables.encode()).hexdigest()[:12]


def street_words(name: str) -> set[str]:
    """A street name's words as search compares them: "N Juniper Holw" →
    {north, juniper, hollow}. The phone's OfflineCorners.words, done here."""
    from app.routes.poi.streets import _WRITTEN_OUT, street_tokens
    return {_WRITTEN_OUT.get(t, t) for t in street_tokens(name)}


def number_value(number: str) -> int | None:
    """The leading whole number: "123A" → 123, "12-14" → 12."""
    import re
    m = re.match(r"\s*(\d{1,9})", number)
    return int(m.group(1)) if m else None


# ── Versions ─────────────────────────────────────────────────────────────────

def _marker_identity(rid: int) -> str:
    from app.services import map_builds
    parts = []
    for name in map_builds.AREA_INDEXES:
        marker = map_builds._index_marker(name, rid)
        try:
            st = marker.stat()
            parts.append(f"{name}={marker.read_text().strip()}@{int(st.st_mtime)}")
        except FileNotFoundError:
            parts.append(f"{name}=none")
    return ",".join(parts)


def version_parts(near: list[dict]) -> list[str]:
    """What a cell's search pack depends on, beyond map_packs' own: each area
    near it with its index markers, the word tables, FORMAT and REVISION."""
    return [f"search-format={FORMAT}.{REVISION}", f"words={words_fingerprint()}"] + \
        [f"{a['id']}:{_marker_identity(a['id'])}" for a in sorted(near, key=lambda a: a["id"])]


def pending(near: list[dict]) -> bool:
    """Whether an area near the cell has an index still to build: its pack
    would hold part of what it will."""
    from app.services import map_builds
    return not all(map_builds._index_current(name, a["id"])
                   for a in near for name in map_builds.AREA_INDEXES)


def shared_version() -> str:
    from app.routes.poi.categories import vocabulary
    doc = json.dumps(vocabulary(), sort_keys=True)
    return hashlib.sha256(f"search|{FORMAT}.{REVISION}|{doc}".encode()).hexdigest()[:16]


# ── Sizes ────────────────────────────────────────────────────────────────────

def estimates(bbox, db=None) -> dict[tuple[int, int], int]:
    """Bytes each cell's pack would take, for the cells under `bbox` that have
    any rows: one pass over each table, not one per cell. Cells with none are
    absent, and are not offered."""
    from app.database import SessionLocal
    from app.routes.poi.search_query import _JUNK_KINDS
    w, s, e, n = bbox
    own = db is None
    db = db or SessionLocal()
    out: dict[tuple[int, int], int] = {}
    try:
        group = f"SELECT {_CELL_X} AS x, {_CELL_Y} AS y, count(*) AS c FROM {{table}} " \
                f"WHERE point(lng, lat) <@ box(point(:w, :s), point(:e, :n)) {{extra}} GROUP BY 1, 2"
        queries = [("places", group.format(table="poi_search", extra="AND " + _OFFERED))]
        queries += [(kind, group.format(table=table, extra="")) for kind, table in _TABLES.items()]
        for kind, sql in queries:
            stmt = text(sql)
            params = {"w": w, "s": s, "e": e, "n": n}
            if ":junk" in sql:
                stmt = stmt.bindparams(bindparam("junk", expanding=True))
                params["junk"] = list(_JUNK_KINDS)
            for r in db.execute(stmt, params):
                out[(r.x, r.y)] = out.get((r.x, r.y), _EMPTY_BYTES) + r.c * _ROW_BYTES[kind]
    finally:
        if own:
            db.close()
    return out


# ── Building ─────────────────────────────────────────────────────────────────

def build(x: int, y: int, bounds, out: Path, db=None) -> int:
    """Write cell (x, y)'s pack to `out`; the number of rows it holds.

    Rows are read in their tables' order and streamed, so a dense cell (a
    city's half a million house numbers) is never held whole in memory, and
    the same rows always make the same file.
    """
    from app.database import SessionLocal
    from app.routes.poi.search_query import _JUNK_KINDS
    w, s, e, n = bounds
    # Padded: the box only narrows, and a row on the edge is the formula's.
    pad = 1e-6
    params = {"x": x, "y": y, "w": w - pad, "s": s - pad, "e": e + pad, "n": n + pad}
    tmp = out.with_name(out.name + ".tmp")
    tmp.unlink(missing_ok=True)
    own = db is None
    db = db or SessionLocal()
    conn = sqlite3.connect(tmp)
    rows = 0
    try:
        conn.executescript(SCHEMA)
        streets: dict[str, int] = {}

        def street(name: str) -> int:
            sid = streets.get(name)
            if sid is None:
                sid = len(streets) + 1
                streets[name] = sid
                words = street_words(name)
                conn.execute("INSERT INTO streets (id, name, words) VALUES (?, ?, ?)", (sid, name, len(words)))
                conn.executemany("INSERT INTO street_words (word, street) VALUES (?, ?)",
                                 [(word, sid) for word in sorted(words)])
            return sid

        def stream(sql: str, stmt=None):
            return db.execute(stmt if stmt is not None else text(sql), params,
                              execution_options={"stream_results": True, "yield_per": 5000})

        places = text(_PLACES).bindparams(bindparam("junk", expanding=True))
        params["junk"] = list(_JUNK_KINDS)
        for r in stream("", places):
            detail = r.kind_detail if r.kind_detail and r.kind_detail.lower() != (r.kind or "").lower() else None
            conn.execute("INSERT INTO places (name, search, kind, detail, lat, lng) VALUES (?, ?, ?, ?, ?, ?)",
                         (r.name, r.name.lower(), r.kind, detail, round(r.lat, 6), round(r.lng, 6)))
            rows += 1
        for r in stream(f"SELECT id, lat, lng, names FROM street_junctions WHERE {_IN_CELL} ORDER BY id"):
            conn.execute("INSERT INTO corners (id, lat, lng) VALUES (?, ?, ?)",
                         (r.id, round(r.lat, 6), round(r.lng, 6)))
            words: set[str] = set()
            for pos, name in enumerate(r.names):
                conn.execute("INSERT INTO corner_names (corner, pos, street) VALUES (?, ?, ?)",
                             (r.id, pos, street(name)))
                words |= street_words(name)
            conn.executemany("INSERT INTO corner_words (word, corner) VALUES (?, ?)",
                             [(word, r.id) for word in sorted(words)])
            rows += 1
        for r in stream(f"SELECT number, number_value, street, city, lat, lng FROM street_addresses "
                        f"WHERE {_IN_CELL} ORDER BY id"):
            value = r.number_value if r.number_value is not None else number_value(r.number)
            conn.execute("INSERT INTO houses (street, number, value, city, lat, lng) VALUES (?, ?, ?, ?, ?, ?)",
                         (street(r.street), r.number, value, r.city or None, round(r.lat, 6), round(r.lng, 6)))
            rows += 1
        for i, r in enumerate(stream(
                f"SELECT street, line, lat, lng, left_from, left_to, left_parity, right_from, right_to, "
                f"right_parity FROM address_ranges WHERE {_IN_CELL} ORDER BY id"), start=1):
            left = r.left_from is not None and r.left_to is not None
            right = r.right_from is not None and r.right_to is not None
            conn.execute(
                "INSERT INTO blocks (id, street, line, lat, lng, lf, lt, lp, rf, rt, rp) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (i, street(r.street), r.line, r.lat, r.lng,
                 r.left_from if left else None, r.left_to if left else None, (r.left_parity or None) if left else None,
                 r.right_from if right else None, r.right_to if right else None,
                 (r.right_parity or None) if right else None))
            rows += 1
        conn.executemany("INSERT INTO meta (key, value) VALUES (?, ?)",
                         [("format", str(FORMAT)), ("cell", f"8/{x}/{y}"), ("words", words_fingerprint())])
        conn.commit()
        conn.execute("VACUUM")
    finally:
        conn.close()
        if own:
            db.close()
    if rows == 0:
        tmp.unlink(missing_ok=True)
        return 0
    os.replace(tmp, out)
    return rows


def build_shared(out: Path) -> None:
    """The category table and its filler words, which every cell shares: the
    server's `match_category` table, so "cafes" reads the same offline."""
    from app.routes.poi.categories import vocabulary
    doc = vocabulary()
    tmp = out.with_name(out.name + ".tmp")
    tmp.unlink(missing_ok=True)
    conn = sqlite3.connect(tmp)
    try:
        conn.executescript(SHARED_SCHEMA)
        conn.executemany("INSERT INTO categories (phrase, kind) VALUES (?, ?)",
                         sorted({(phrase, kind) for phrase, kinds in doc["categories"].items() for kind in kinds}))
        conn.executemany("INSERT INTO filler (word) VALUES (?)", [(w,) for w in sorted(set(doc["filler"]))])
        conn.execute("INSERT INTO meta (key, value) VALUES ('format', ?)", (str(FORMAT),))
        conn.commit()
        conn.execute("VACUUM")
    finally:
        conn.close()
    os.replace(tmp, out)
