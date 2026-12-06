# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Each block of each street in a downloaded US area, with its house numbers.

Read from the Census Bureau's address ranges (app.services.tiger), one row
per range record: a block's line, its street's name, and the numbers along
either side of it. Search places a number with no mapped house near it along
the block whose range holds it (app.routes.poi.addresses). The phone does the
same offline, from the rows it is sent.

What is kept of a record, and why:
- The street as the Census Bureau writes it ("Co Rd 1 S"), with its words as
  street_tokens makes them. The abbreviations are matched to what people type
  at search time (streets.word_options), so the stored words stay the name's.
- Each side's first and last number, as whole numbers. "First" is the number
  at the line's first point, and may be the larger one: 418 down to 406 is a
  block whose numbers fall as its line runs. A side whose numbers are not
  plain digits ("LO98", "RD100", a few in a thousand) is left out, and the
  other side is kept.
- Each side's parity (odd, even, or both), which says which side a number is
  on, and its ZIP code, which keeps a block to a postcode the query names.
  A result does not show it, and the phone, which reads no postcodes, is
  not sent it.
- The line, as an encoded polyline (Google's format at five decimal places,
  about a metre). That is under a third the size of its points as numbers
  (19 characters a block against 67 bytes, in the largest county's file),
  and it goes to the phone as stored.
- The point halfway along the line. It places the row in an area (kept if
  inside, dropped with the area) and stands for the street when only the
  street can be offered.

A block's alternate names ("Co Rd 30" is also "Cherry Hill Rd") are records
of their own sharing one line. Each is kept, so either name finds the block.
Rows go through a CSV and COPY, as street addresses do: one area can hold
hundreds of thousands of records, and builds share a 4 GB server
(docs/server-memory.md).
"""

from __future__ import annotations

import csv
import logging
import math
import os
import re
import shutil
import tempfile
from array import array

from sqlalchemy import text

from app.database import SessionLocal
from app.services import shapefile, tiger

log = logging.getLogger(__name__)

_FIELDS = ("FULLNAME", "LFROMHN", "LTOHN", "RFROMHN", "RTOHN", "PARITYL", "PARITYR", "ZIPL", "ZIPR")
# At most nine digits, as street addresses read a number: a whole number in
# a 32-bit column.
_NUMBER = re.compile(r"\d{1,9}")
_ZIP = re.compile(r"\d{5}")
_NO_SIDE = ("", "", "", "")


def encode_line(points) -> str:
    """[(lng, lat), …] as an encoded polyline: Google's format, which puts
    each point's latitude first, at five decimal places."""
    out, last_lat, last_lng = [], 0, 0
    for lng, lat in points:
        ilat, ilng = round(lat * 1e5), round(lng * 1e5)
        for delta in (ilat - last_lat, ilng - last_lng):
            value = ~(delta << 1) if delta < 0 else delta << 1
            while value >= 0x20:
                out.append(chr((0x20 | (value & 0x1F)) + 63))
                value >>= 5
            out.append(chr(value + 63))
        last_lat, last_lng = ilat, ilng
    return "".join(out)


def decode_line(line: str) -> list[tuple[float, float]]:
    """An encoded polyline back to [(lng, lat), …]. Raises ValueError on a
    string that is not one."""
    points, i, lat, lng = [], 0, 0, 0
    try:
        while i < len(line):
            for which in (0, 1):
                shift = result = 0
                while True:
                    byte = ord(line[i]) - 63
                    i += 1
                    if not 0 <= byte < 64:
                        raise ValueError("not an encoded polyline")
                    result |= (byte & 0x1F) << shift
                    shift += 5
                    if byte < 0x20:
                        break
                delta = ~(result >> 1) if result & 1 else result >> 1
                if which == 0:
                    lat += delta
                else:
                    lng += delta
            points.append((lng / 1e5, lat / 1e5))
    except IndexError:
        raise ValueError("an encoded polyline cut short") from None
    return points


def _metres(a, b) -> float:
    # Flat-earth distance: a block is a few hundred metres at most, and the
    # point is placed along its own line.
    mid = math.radians((a[1] + b[1]) / 2)
    return math.hypot((b[0] - a[0]) * math.cos(mid) * 111_320, (b[1] - a[1]) * 110_540)


def along(points, fraction: float) -> tuple[float, float]:
    """The point `fraction` (0 to 1) of the way along a line, by length."""
    lengths = [_metres(a, b) for a, b in zip(points, points[1:])]
    goal = sum(lengths) * min(max(fraction, 0.0), 1.0)
    for a, b, length in zip(points, points[1:], lengths):
        if goal <= length and length > 0:
            t = goal / length
            return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
        goal -= length
    return points[-1]


def _side(attrs: dict, side: str) -> tuple:
    first, last = attrs[f"{side}FROMHN"], attrs[f"{side}TOHN"]
    if not (_NUMBER.fullmatch(first) and _NUMBER.fullmatch(last)):
        return _NO_SIDE
    parity = attrs[f"PARITY{side}"]
    zipcode = attrs[f"ZIP{side}"]
    return (int(first), int(last), parity if parity in ("O", "E", "B") else "",
            zipcode if _ZIP.fullmatch(zipcode) else "")


def _write_rows(path, bbox, sink) -> int:
    """One CSV row per range record of a county file whose block is inside
    `bbox`, halfway along; the number written."""
    from app.routes.poi.streets import street_tokens
    w, s, e, n = bbox
    count = 0
    for attrs, shape in shapefile.read(path, fields=_FIELDS):
        left, right = _side(attrs, "L"), _side(attrs, "R")
        if left is _NO_SIDE and right is _NO_SIDE:
            continue
        points = [p for part in shape.parts or () for p in part]
        if len(points) < 2:
            continue
        lng, lat = along(points, 0.5)
        if not (w <= lng <= e and s <= lat <= n):
            continue
        tokens = street_tokens(attrs["FULLNAME"])
        if not tokens:
            continue
        sink.writerow((attrs["FULLNAME"], " ".join(tokens), *left, *right,
                       encode_line(points), round(lat, 6), round(lng, 6)))
        count += 1
    return count


def build_ranges(paths, bbox) -> int:
    """Store the ranges inside `bbox` from the given county files; their count.

    Every range already stored inside the box is replaced, so a rebuild also
    forgets blocks the new files no longer have; rows outside are left to the
    areas they belong to. A block in two counties' files (one on the county
    line) is stored once.
    """
    paths = [str(p) for p in paths]
    for p in paths:
        if not os.path.exists(p):
            raise FileNotFoundError(p)
    bbox = tuple(bbox)
    stage = f"_address_ranges_{os.getpid()}"
    tmpdir = tempfile.mkdtemp(prefix="address-ranges-")
    rows_path = os.path.join(tmpdir, "rows.csv")
    try:
        with open(rows_path, "w", encoding="utf-8", newline="") as fh:
            sink = csv.writer(fh)
            written = sum(_write_rows(p, bbox, sink) for p in paths)
        log.info("address ranges: %d inside the area, from %d county files", written, len(paths))

        db = SessionLocal()
        try:
            db.execute(text(f"DROP TABLE IF EXISTS {stage}"))
            db.execute(text(
                f"CREATE UNLOGGED TABLE {stage} (street text, tokens text, "
                "left_from integer, left_to integer, left_parity text, left_zip text, "
                "right_from integer, right_to integer, right_parity text, right_zip text, "
                "line text, lat double precision, lng double precision)"))
            with open(rows_path, "r", encoding="utf-8") as fh:
                db.connection().connection.cursor().copy_expert(
                    f"COPY {stage} FROM STDIN WITH (FORMAT csv)", fh)
            w, s, e, n = bbox
            box = {"w": w, "s": s, "e": e, "n": n}
            db.execute(text(
                "DELETE FROM address_ranges "
                "WHERE lng BETWEEN :w AND :e AND lat BETWEEN :s AND :n"), box)
            db.execute(text(f"""
                INSERT INTO address_ranges
                    (street, tokens, left_from, left_to, left_parity, left_zip,
                     right_from, right_to, right_parity, right_zip, line, lat, lng)
                SELECT DISTINCT ON (street, line, left_from, left_to, right_from, right_to)
                       street, string_to_array(tokens, ' '), left_from, left_to, left_parity,
                       left_zip, right_from, right_to, right_parity, right_zip, line, lat, lng
                FROM {stage}
                ORDER BY street, line, left_from, left_to, right_from, right_to
            """))
            stored = db.execute(text(
                "SELECT count(*) FROM address_ranges "
                "WHERE lng BETWEEN :w AND :e AND lat BETWEEN :s AND :n"), box).scalar()
            db.commit()
            return stored
        finally:
            db.execute(text(f"DROP TABLE IF EXISTS {stage}"))
            db.commit()
            db.close()
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def build_for_area(bbox, cancel=None) -> int | None:
    """The address ranges inside a downloaded area. 0 for an area outside the
    United States, with nothing fetched. None when a county's file could not
    be had, which leaves the area for a later try rather than recording it
    as having none."""
    if not tiger.touches_the_us(bbox):
        return 0
    files = tiger.county_files(tuple(bbox), cancel)
    if files is None:
        return None
    try:
        count = build_ranges(files, bbox)
    except shapefile.ShapefileError:
        # Fetched again on the next try, in case one arrived damaged.
        tiger.discard(files)
        raise
    tiger.discard(files)
    return count


def drop_ranges(area, remaining) -> int:
    """Remove the ranges inside `area` that no area in `remaining` covers,
    as houses and corners are dropped with their area.

    The rows are streamed, and only the doomed ids kept, eight bytes each:
    a state's million rows read whole would hold a few hundred megabytes.
    """
    from shapely.geometry import Point
    from shapely.prepared import prep

    w, s, e, n = area.bounds
    inside = prep(area)
    keep = prep(remaining) if remaining is not None and not remaining.is_empty else None
    db = SessionLocal()
    try:
        doomed = array("q")
        rows = db.execute(text(
            "SELECT id, lng, lat FROM address_ranges "
            "WHERE lng BETWEEN :w AND :e AND lat BETWEEN :s AND :n"
        ).execution_options(stream_results=True, yield_per=20_000),
            {"w": w, "s": s, "e": e, "n": n})
        for r in rows:
            point = Point(r.lng, r.lat)
            if inside.covers(point) and not (keep and keep.covers(point)):
                doomed.append(r.id)
        for i in range(0, len(doomed), 5000):
            db.execute(text("DELETE FROM address_ranges WHERE id = ANY(:ids)"),
                       {"ids": doomed[i:i + 5000].tolist()})
        db.commit()
        return len(doomed)
    finally:
        db.close()
