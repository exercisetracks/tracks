# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Zipped shapefiles, as the Census Bureau publishes them, read a record at a time.

A shapefile is two files read side by side: the .shp holds each feature's
geometry and the .dbf its attributes, one record of each per feature, in the
same order. Both are read here as streams straight out of the zip, so a file
is never held in memory whole. The largest county's address ranges are
24 MB zipped and several times that unpacked, and builds share a 4 GB server
(docs/server-memory.md).

This is our own reader rather than pyshp. It needs one corner of the format:
lines and polygons, with any Z or M values skipped, and dBase text and number
fields. pyshp put out five releases in November 2026, and a reader for that
one corner is less to trust than a dependency changing that fast.

The files come from census.gov over HTTPS, but are read as untrusted
anyway. Every count and length is checked against the bytes actually there,
so a truncated or corrupt file raises ShapefileError instead of reading
past a record, or allocating whatever a corrupt count asks for.
"""

from __future__ import annotations

import struct
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Iterator


class ShapefileError(ValueError):
    """Not a shapefile this reads, or one cut short or corrupt."""


@dataclass(frozen=True)
class Shape:
    """One record's geometry. `kind` is the shapefile type: 0 for a record
    with none, 3 a line, 5 a polygon (13, 15, 23 and 25 are the same with Z
    or M values, which are skipped). `box` is (west, south, east, north),
    `parts` each part's (x, y) points; both None for an empty record, and
    `parts` also when the points were not asked for."""
    kind: int
    box: tuple[float, float, float, float] | None
    parts: list[list[tuple[float, float]]] | None


_LINES_AND_POLYGONS = {3, 5, 13, 15, 23, 25}

# A record or member past these is a corrupt file, not a big feature: a
# street block averages a dozen points, and the largest county's whole file
# is 24 MB zipped.
_MAX_RECORD = 16 << 20
_MAX_MEMBER = 1 << 30

# Text encodings a .cpg may name, by what this calls them. TIGER/Line's
# says UTF-8. A name not here is read as UTF-8 with anything undecodable
# replaced, rather than handing a name from the file to codecs.lookup.
_ENCODINGS = {
    "utf-8": "utf-8", "utf8": "utf-8", "65001": "utf-8",
    "iso-8859-1": "latin-1", "iso8859-1": "latin-1", "8859-1": "latin-1", "latin1": "latin-1",
    "cp1252": "cp1252", "windows-1252": "cp1252", "1252": "cp1252", "ansi 1252": "cp1252",
}


def _exactly(stream: IO[bytes], n: int) -> bytes:
    data = stream.read(n)
    if len(data) != n:
        raise ShapefileError("the file ends part way through a record")
    return data


def _members(zf: zipfile.ZipFile) -> tuple[zipfile.ZipInfo, zipfile.ZipInfo, zipfile.ZipInfo | None]:
    """The one .shp in the zip, its .dbf, and its .cpg if it has one."""
    by_name = {info.filename.lower(): info for info in zf.infolist()}
    shp = [name for name in by_name if name.endswith(".shp")]
    if len(shp) != 1:
        raise ShapefileError(f"expected one .shp in the zip, found {len(shp)}")
    stem = shp[0][:-4]
    dbf = by_name.get(stem + ".dbf")
    if dbf is None:
        raise ShapefileError("the zip has no attribute table (.dbf) beside its .shp")
    for info in (by_name[shp[0]], dbf):
        if info.file_size > _MAX_MEMBER:
            raise ShapefileError(f"{info.filename} unpacks to {info.file_size} bytes")
    return by_name[shp[0]], dbf, by_name.get(stem + ".cpg")


def _encoding(zf: zipfile.ZipFile, cpg: zipfile.ZipInfo | None) -> str:
    if cpg is None or cpg.file_size > 64:
        return "utf-8"
    name = zf.read(cpg).decode("ascii", "replace").strip().lower()
    return _ENCODINGS.get(name, "utf-8")


def _table(dbf: IO[bytes]) -> tuple[int, int, list[tuple[str, int, int]]]:
    """The attribute table's record count and record length, and each field
    as (name, offset in the record, length)."""
    head = _exactly(dbf, 32)
    count, header_length, record_length = struct.unpack_from("<IHH", head, 4)
    if header_length < 33:
        raise ShapefileError("the attribute table's header is too short")
    rest = _exactly(dbf, header_length - 32)
    fields, offset = [], 1   # each record opens with its deleted flag
    for at in range(0, len(rest), 32):
        if rest[at] == 0x0D:
            break
        if at + 32 > len(rest):
            raise ShapefileError("the attribute table's fields run past its header")
        d = rest[at:at + 32]
        name = d[:11].split(b"\0")[0].decode("ascii", "replace")
        fields.append((name, offset, d[16]))
        offset += d[16]
    if offset != record_length:
        raise ShapefileError("the attribute table's fields do not add up to its records")
    return count, record_length, fields


def _geometry_header(shp: IO[bytes]) -> None:
    head = _exactly(shp, 100)
    if struct.unpack_from(">i", head)[0] != 9994:
        raise ShapefileError("not a shapefile (its file code is wrong)")


def _shape(content: bytes, points: bool) -> Shape:
    if len(content) < 4:
        raise ShapefileError("a record is too short to say its shape")
    kind = struct.unpack_from("<i", content)[0]
    if kind == 0:
        return Shape(0, None, None)
    if kind not in _LINES_AND_POLYGONS:
        raise ShapefileError(f"shape type {kind} is not one this reads")
    if len(content) < 44:
        raise ShapefileError("a record is too short for its box")
    box = struct.unpack_from("<4d", content, 4)
    nparts, npoints = struct.unpack_from("<ii", content, 36)
    if nparts < 0 or npoints < 0 or 44 + 4 * nparts + 16 * npoints > len(content):
        raise ShapefileError("a record's counts run past its end")
    if not points:
        return Shape(kind, box, None)
    starts = struct.unpack_from(f"<{nparts}i", content, 44)
    flat = struct.unpack_from(f"<{2 * npoints}d", content, 44 + 4 * nparts)
    parts = []
    for start, end in zip(starts, (*starts[1:], npoints)):
        if not 0 <= start <= end <= npoints:
            raise ShapefileError("a record's parts are out of order")
        parts.append([(flat[2 * i], flat[2 * i + 1]) for i in range(start, end)])
    return Shape(kind, box, parts)


def read(path: str | Path, *, fields: tuple[str, ...] | None = None,
         points: bool = True) -> Iterator[tuple[dict[str, str], Shape]]:
    """Each record's attributes and its shape, in the file's order.

    Attributes come as text with their padding trimmed, numbers included,
    for the caller to parse: only `fields` when given (a field the file
    lacks reads as ""), else all of them. With `points` False only each
    shape's box is read, which is all a county list needs. A record marked
    deleted in the attribute table is skipped.
    """
    with zipfile.ZipFile(path) as zf:
        shp_info, dbf_info, cpg_info = _members(zf)
        encoding = _encoding(zf, cpg_info)
        # Two members open at once, read in step: zipfile gives each its own
        # position in the one file.
        with zf.open(shp_info) as shp, zf.open(dbf_info) as dbf:
            count, record_length, table = _table(dbf)
            if fields is not None:
                known = {name: (offset, length) for name, offset, length in table}
                table = [(name, *known.get(name, (0, 0))) for name in fields]
            _geometry_header(shp)
            for _ in range(count):
                record = _exactly(dbf, record_length)
                _number, words = struct.unpack(">ii", _exactly(shp, 8))
                if not 0 <= words * 2 <= _MAX_RECORD:
                    raise ShapefileError("a record's length is impossible")
                content = _exactly(shp, words * 2)
                if record[0] == 0x2A:      # "*": deleted, its shape kept in step
                    continue
                attrs = {name: record[offset:offset + length].decode(encoding, "replace").strip(" \0")
                         for name, offset, length in table}
                yield attrs, _shape(content, points)
