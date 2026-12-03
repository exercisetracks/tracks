# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Every mapped house number in a downloaded area, for "123 Maple Street".

Read from the addresses file kept beside each extract
(osmium_runner.ensure_addresses), as street corners are read from the
named-roads file, and for the same reason: the trail file the maps are built
from never kept a house number, and widening it would rebuild every map to
serve a search. Kept only inside downloaded areas, like places and corners:
search answers where there is a map.

An address is a node (the house) or a way (the building, whose position is
the average of its outline). Relations carrying an address (a campus, a big
building drawn as a multipolygon) are left out: they are a fraction of a
percent of addresses, and placing one needs its members assembled.

Rows go through a CSV and COPY rather than Python lists, because a populous
state holds millions of addresses, and builds share a 4 GB server
(docs/server-memory.md). The node positions an outline needs are held in an
on-disk index for the same reason.
"""

from __future__ import annotations

import csv
import logging
import os
import re
import tempfile

import osmium
from sqlalchemy import text

from app.database import SessionLocal

log = logging.getLogger(__name__)

_LEADING_NUMBER = re.compile(r"\s*(\d{1,9})")


def number_value(number: str) -> int | None:
    """The leading whole number of a house number: "123A" → 123, "12-14" → 12."""
    m = _LEADING_NUMBER.match(number or "")
    return int(m.group(1)) if m else None


class _Addresses(osmium.SimpleHandler):
    """Writes one CSV row per address inside `bbox`."""

    def __init__(self, sink, bbox):
        super().__init__()
        self.sink = sink
        self.bbox = bbox
        self.count = 0

    def _write(self, key, tags, lat, lng):
        w, s, e, n = self.bbox
        if not (w <= lng <= e and s <= lat <= n):
            return
        number = tags.get("addr:housenumber", "").strip()
        street = (tags.get("addr:street") or tags.get("addr:place") or "").strip()
        if not number or not street:
            return
        from app.routes.poi.streets import street_tokens
        tokens = street_tokens(street)
        if not tokens:
            return
        value = number_value(number)
        self.sink.writerow((key, number, "" if value is None else value, street, " ".join(tokens),
                            tags.get("addr:city", "").strip(), tags.get("addr:postcode", "").strip(),
                            round(lat, 6), round(lng, 6)))
        self.count += 1

    def node(self, n):
        if "addr:housenumber" in n.tags and n.location.valid():
            self._write(n.id * 2, n.tags, n.location.lat, n.location.lon)

    def way(self, w):
        if "addr:housenumber" not in w.tags:
            return
        points = [(nd.location.lat, nd.location.lon) for nd in w.nodes if nd.location.valid()]
        if len(points) > 1 and points[0] == points[-1]:
            points.pop()  # a closed outline repeats its first corner
        if not points:
            return
        lat = sum(p[0] for p in points) / len(points)
        lng = sum(p[1] for p in points) / len(points)
        self._write(w.id * 2 + 1, w.tags, lat, lng)


def build_addresses(paths: list[str], bbox) -> int:
    """Store the addresses inside `bbox` from the given files; their count.

    Every address already stored inside the box is replaced, so a rebuild
    also forgets the ones the new data no longer has; rows outside are left
    to the areas they belong to. Several files are read as one (an area
    across a border), and an element in both is stored once.
    """
    paths = [str(p) for p in paths]
    for p in paths:
        if not os.path.exists(p):
            raise FileNotFoundError(p)
    stage = f"_addresses_{os.getpid()}"
    tmpdir = tempfile.mkdtemp(prefix="street-addresses-")
    rows_path = os.path.join(tmpdir, "rows.csv")
    try:
        with open(rows_path, "w", encoding="utf-8", newline="") as fh:
            handler = _Addresses(csv.writer(fh), tuple(bbox))
            for i, p in enumerate(paths):
                index = os.path.join(tmpdir, f"nodes{i}.idx")
                handler.apply_file(p, locations=True, idx=f"sparse_file_array,{index}")
        log.info("street addresses: %d inside the area", handler.count)

        db = SessionLocal()
        try:
            db.execute(text(f"DROP TABLE IF EXISTS {stage}"))
            db.execute(text(
                f"CREATE UNLOGGED TABLE {stage} (id bigint, number text, number_value integer, "
                "street text, tokens text, city text, postcode text, "
                "lat double precision, lng double precision)"))
            with open(rows_path, "r", encoding="utf-8") as fh:
                db.connection().connection.cursor().copy_expert(
                    f"COPY {stage} FROM STDIN WITH (FORMAT csv)", fh)
            w, s, e, n = bbox
            db.execute(text(
                "DELETE FROM street_addresses "
                "WHERE lng BETWEEN :w AND :e AND lat BETWEEN :s AND :n"),
                {"w": w, "s": s, "e": e, "n": n})
            db.execute(text(f"""
                INSERT INTO street_addresses
                    (id, number, number_value, street, tokens, city, postcode, lat, lng)
                SELECT DISTINCT ON (id) id, number, number_value, street,
                       string_to_array(tokens, ' '), NULLIF(city, ''), NULLIF(postcode, ''), lat, lng
                FROM {stage}
                ORDER BY id
                ON CONFLICT (id) DO UPDATE SET
                    number = EXCLUDED.number, number_value = EXCLUDED.number_value,
                    street = EXCLUDED.street, tokens = EXCLUDED.tokens, city = EXCLUDED.city,
                    postcode = EXCLUDED.postcode, lat = EXCLUDED.lat, lng = EXCLUDED.lng
            """))
            stored = db.execute(text(
                "SELECT count(*) FROM street_addresses "
                "WHERE lng BETWEEN :w AND :e AND lat BETWEEN :s AND :n"),
                {"w": w, "s": s, "e": e, "n": n}).scalar()
            db.commit()
            return stored
        finally:
            db.execute(text(f"DROP TABLE IF EXISTS {stage}"))
            db.commit()
            db.close()
    finally:
        for name in os.listdir(tmpdir):
            os.unlink(os.path.join(tmpdir, name))
        os.rmdir(tmpdir)


def build_for_area(bbox, cancel=None) -> int | None:
    """The addresses inside a downloaded area, from its extracts' addresses
    files. None when those could not be had, which leaves the area for a
    later try rather than recording it as having no addresses."""
    from app.services.osm_source.osmium_runner import ensure_addresses
    files = ensure_addresses(tuple(bbox), cancel=cancel)
    if not files:
        log.warning("street addresses: no addresses file for %s yet", bbox)
        return None
    return build_addresses([str(p) for p in files], tuple(bbox))


def drop_addresses(area, remaining) -> int:
    """Remove the addresses inside `area` that no area in `remaining` covers,
    as places and corners are dropped with their area."""
    from shapely.geometry import Point
    from shapely.prepared import prep

    w, s, e, n = area.bounds
    inside = prep(area)
    keep = prep(remaining) if remaining is not None and not remaining.is_empty else None
    db = SessionLocal()
    try:
        rows = db.execute(text(
            "SELECT id, lng, lat FROM street_addresses "
            "WHERE lng BETWEEN :w AND :e AND lat BETWEEN :s AND :n"),
            {"w": w, "s": s, "e": e, "n": n}).fetchall()
        doomed = [r.id for r in rows if inside.covers(Point(r.lng, r.lat))
                  and not (keep and keep.covers(Point(r.lng, r.lat)))]
        for i in range(0, len(doomed), 5000):
            db.execute(text("DELETE FROM street_addresses WHERE id = ANY(:ids)"),
                       {"ids": doomed[i:i + 5000]})
        db.commit()
        return len(doomed)
    finally:
        db.close()
