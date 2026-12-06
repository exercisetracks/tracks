# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Small zipped shapefiles for tests, laid out as the Census Bureau's are.

Written from the format's specification rather than with the reader under
test (app.services.shapefile), so reading one back checks the reader against
the format, not against itself. Every field is text, as in TIGER/Line's
address ranges.
"""
from __future__ import annotations

import struct
import zipfile
from pathlib import Path


def shp_bytes(shapes, kind: int = 3) -> bytes:
    """The .shp for `shapes`: each a list of parts, each part [(x, y), …],
    or None for a record with no shape."""
    body = b""
    for number, parts in enumerate(shapes, start=1):
        if parts is None:
            content = struct.pack("<i", 0)
        else:
            points = [p for part in parts for p in part]
            xs, ys = [p[0] for p in points], [p[1] for p in points]
            starts, at = [], 0
            for part in parts:
                starts.append(at)
                at += len(part)
            content = struct.pack("<i4d2i", kind, min(xs), min(ys), max(xs), max(ys),
                                  len(parts), len(points))
            content += struct.pack(f"<{len(parts)}i", *starts)
            content += struct.pack(f"<{2 * len(points)}d", *[c for p in points for c in p])
        body += struct.pack(">2i", number, len(content) // 2) + content
    points = [p for parts in shapes if parts for part in parts for p in part] or [(0.0, 0.0)]
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    header = struct.pack(">7i", 9994, 0, 0, 0, 0, 0, (100 + len(body)) // 2)
    header += struct.pack("<2i8d", 1000, kind, min(xs), min(ys), max(xs), max(ys), 0, 0, 0, 0)
    return header + body


def dbf_bytes(fields, rows, deleted=(), encoding: str = "utf-8") -> bytes:
    """The .dbf for `rows` (dicts), with `fields` as [(name, length)], all
    text; rows whose index is in `deleted` are marked deleted."""
    record_length = 1 + sum(length for _, length in fields)
    head = struct.pack("<4BIHH20x", 3, 126, 12, 6, len(rows), 32 + 32 * len(fields) + 1, record_length)
    for name, length in fields:
        head += struct.pack("<11sc4xBB14x", name.encode("ascii"), b"C", length, 0)
    head += b"\r"
    body = b""
    for i, row in enumerate(rows):
        body += b"*" if i in deleted else b" "
        for name, length in fields:
            body += str(row.get(name, "")).encode(encoding)[:length].ljust(length, b" ")
    return head + body + b"\x1a"


def zip_members(path, members: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return Path(path)


def write_zip(path, fields, records, *, kind: int = 3, deleted=(), encoding: str = "utf-8",
              cpg: str | None = "UTF-8") -> Path:
    """A zipped shapefile of `records`, each (attributes, parts or None)."""
    stem = Path(path).stem
    members = {
        f"{stem}.shp": shp_bytes([parts for _, parts in records], kind),
        f"{stem}.dbf": dbf_bytes(fields, [attrs for attrs, _ in records], deleted, encoding),
    }
    if cpg is not None:
        members[f"{stem}.cpg"] = cpg.encode("ascii")
    return zip_members(path, members)
