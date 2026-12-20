# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Read a GPX file whole, and say what it becomes in Tracks.

Two steps, kept apart so each can be checked on its own:

- `read` turns the file into a `GpxDocument`: every track, route and waypoint
  with the fields GPX gives them (name, comment, description, links, type,
  symbol) and the colour apps write into its extensions (Garmin's
  DisplayColor, OsmAnd's and gpx_style's hex).
- `plan` decides what to make of that document: which lines are tracks, which
  waypoints are places and which are a route's turn cues, what each is called,
  its notes, colour, sport and icon, and whether the lot is filed as a
  collection of its own.

The phone does both offline, in core `gpx/Xml.kt` and `GpxImport.kt`,
and is held to this module by spec/fixtures/gpx_import.json
(spec/make_gpx_import_fixtures.py). The words a file uses — symbols, colour
names, cues — are spec/gpx_import.yaml. What is read and what is left is
docs/gpx-import.md; change that with this.

**Security.** A GPX file is somebody else's XML. A file with a DOCTYPE is
refused before it is parsed — looked for in the decoded text, since in
UTF-16 the bytes of "<!DOCTYPE" are spread across zero bytes: GPX has no DTD
and needs none, and refusing it
outright means no entity of any kind (external, or the nested internal kind
that expands a few kilobytes into gigabytes) is ever declared, whatever the
XML library's own defences. ElementTree fetches nothing from the network in
any case. The phone's reader refuses the same files, so the two agree.
"""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import PurePath

from app.spec.gpx_import import GPX_COLORS, GPX_CUES, GPX_LIMITS, GPX_SYMBOLS
from app.spec.taxonomy import sport_type


class GpxError(ValueError):
    """The file is not a GPX this can read, or holds nothing to import."""


@dataclass
class GpxLine:
    """A `<trk>` (its segments joined in order) or a `<rte>`."""
    kind: str                                   # "trk" | "rte"
    name: str | None = None
    cmt: str | None = None
    desc: str | None = None
    type: str | None = None
    links: list[str] = field(default_factory=list)
    color: str | None = None
    points: list[list] = field(default_factory=list)   # [lng, lat, ele|None]


@dataclass
class GpxWaypoint:
    lat: float
    lng: float
    ele: float | None = None
    name: str | None = None
    cmt: str | None = None
    desc: str | None = None
    sym: str | None = None
    type: str | None = None
    links: list[str] = field(default_factory=list)
    color: str | None = None
    icon: str | None = None                     # OsmAnd's own icon extension


@dataclass
class GpxDocument:
    name: str | None = None
    desc: str | None = None
    lines: list[GpxLine] = field(default_factory=list)
    waypoints: list[GpxWaypoint] = field(default_factory=list)


# ── Reading ──────────────────────────────────────────────────────────────────

_DOCTYPE = re.compile(r"<!doctype", re.IGNORECASE)
_ENCODING = re.compile(r'^<\?xml[^>]*\bencoding\s*=\s*["\']([A-Za-z0-9._-]+)["\']')
# Windows-1252 is Latin-1 but for 0x80–0x9F; the five bytes it leaves
# undefined stay C1 controls, as the phone's table keeps them, where Python's
# codec would refuse the file.
_CP1252 = {b: bytes([b]).decode("cp1252") for b in range(0x80, 0xA0)
           if b not in (0x81, 0x8D, 0x8F, 0x90, 0x9D)}


def _decode(data: bytes) -> str:
    """Text from bytes, exactly as the phone's Xml.decode: a byte order mark
    first, then the declaration's encoding, else UTF-8; only the encodings
    both read (UTF-8, UTF-16 with its mark, Latin-1, Windows-1252), so a file
    one side reads the other does not refuse."""
    try:
        if data[:2] == b"\xff\xfe":
            return data[2:].decode("utf-16-le")
        if data[:2] == b"\xfe\xff":
            return data[2:].decode("utf-16-be")
        if data[:3] == b"\xef\xbb\xbf":
            return data[3:].decode("utf-8")
        m = _ENCODING.match(data[:200].decode("latin-1"))
        enc = m.group(1).lower() if m else None
        if enc in (None, "utf-8", "utf8", "us-ascii", "ascii"):
            return data.decode("utf-8")
        if enc in ("iso-8859-1", "latin1", "latin-1", "iso8859-1", "l1"):
            return data.decode("latin-1")
        if enc in ("windows-1252", "cp1252"):
            return data.decode("latin-1").translate(_CP1252)
    except UnicodeDecodeError:
        raise GpxError("not a readable GPX file: not valid text in its encoding") from None
    raise GpxError("not a readable GPX file: an encoding this does not read")
# One number syntax both readers accept alike: Python's float() would also
# take "1_000", "inf" and "nan", Kotlin's toDouble() "Infinity" and "NaN".
_NUMBER = re.compile(r"[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?")


def _local(tag) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _children(el: ET.Element, name: str) -> list[ET.Element]:
    return [c for c in el if _local(c.tag) == name]


def _text(el: ET.Element, name: str) -> str | None:
    """A direct child's whole text, trimmed; None when absent or empty."""
    for c in el:
        if _local(c.tag) == name:
            return "".join(c.itertext()).strip() or None
    return None


def _number(value: str | None) -> float | None:
    if value is None:
        return None
    v = value.strip()
    if not _NUMBER.fullmatch(v):
        return None
    f = float(v)
    return f if math.isfinite(f) else None


def _hex(value: str | None) -> str | None:
    """#RRGGBB from "#RRGGBB", "RRGGBB" or OsmAnd's "#AARRGGBB"."""
    if not value:
        return None
    v = value.strip().lstrip("#")
    if not re.fullmatch(r"[0-9a-fA-F]{6}|[0-9a-fA-F]{8}", v):
        return None
    return "#" + v[-6:].lower()


def _links(el: ET.Element) -> list[str]:
    """`<link href>` (GPX 1.1) and `<url>` (1.0), as "text: href" or the href."""
    out = []
    for link in _children(el, "link"):
        href = (link.get("href") or "").strip()
        if href:
            text = _text(link, "text")
            out.append(f"{text}: {href}" if text and text != href else href)
    url = _text(el, "url")
    if url:
        text = _text(el, "urlname")
        out.append(f"{text}: {url}" if text and text != url else url)
    return out


def _extensions(el: ET.Element) -> tuple[str | None, str | None]:
    """(colour, icon) from an item's `<extensions>`. The first colour found in
    document order wins, whichever app wrote it."""
    color = icon = None
    for ext in _children(el, "extensions"):
        for d in ext.iter():
            name = _local(d.tag)
            if color is None and name == "DisplayColor":
                color = GPX_COLORS.get(("".join(d.itertext())).strip().lower())
            elif color is None and name == "color":
                color = _hex("".join(d.itertext()))
            elif icon is None and name == "icon":
                icon = "".join(d.itertext()).strip() or None
    return color, icon


def _point(el: ET.Element) -> list | None:
    lat, lng = _number(el.get("lat")), _number(el.get("lon"))
    if lat is None or lng is None or not (-90 <= lat <= 90) or not (-180 <= lng <= 180):
        return None
    return [lng, lat, _number(_text(el, "ele"))]


def _line(el: ET.Element, kind: str) -> GpxLine:
    color, _ = _extensions(el)
    line = GpxLine(kind=kind, name=_text(el, "name"), cmt=_text(el, "cmt"), desc=_text(el, "desc"),
                   type=_text(el, "type"), links=_links(el), color=color)
    pts = ([p for seg in _children(el, "trkseg") for p in _children(seg, "trkpt")]
           if kind == "trk" else _children(el, "rtept"))
    line.points = [p for p in map(_point, pts) if p is not None]
    return line


def read(data: bytes) -> GpxDocument:
    """The whole of a GPX file. Raises GpxError for anything that is not one."""
    text = _decode(data)
    if _DOCTYPE.search(text):
        raise GpxError("not a GPX file (it declares a DOCTYPE)")
    try:
        # Given text, the parser reads it as is, whatever the declaration says.
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise GpxError(f"not a readable GPX file: {exc}") from None
    if _local(root.tag) != "gpx":
        raise GpxError("not a GPX file")

    doc = GpxDocument()
    meta = _children(root, "metadata")
    # GPX 1.1 keeps the file's name in <metadata>; 1.0 put it on the root.
    doc.name = (_text(meta[0], "name") if meta else None) or _text(root, "name")
    doc.desc = (_text(meta[0], "desc") if meta else None) or _text(root, "desc")
    for el in root:
        tag = _local(el.tag)
        if tag in ("trk", "rte"):
            doc.lines.append(_line(el, tag))
        elif tag == "wpt":
            p = _point(el)
            if p is None:
                continue
            color, icon = _extensions(el)
            doc.waypoints.append(GpxWaypoint(
                lat=p[1], lng=p[0], ele=p[2], name=_text(el, "name"), cmt=_text(el, "cmt"),
                desc=_text(el, "desc"), sym=_text(el, "sym"), type=_text(el, "type"),
                links=_links(el), color=color, icon=icon,
            ))
    return doc


# ── Planning ─────────────────────────────────────────────────────────────────

_NAME = int(GPX_LIMITS["name"])
_NOTES = int(GPX_LIMITS["notes"])


def _word(value: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (value or "").lower()).strip()


def icon_for(symbol: str | None) -> str | None:
    """A file's symbol as a place icon: the whole word, else without its first
    word (OsmAnd's amenity_, tourism_…). None when neither is known."""
    key = _word(symbol)
    if not key:
        return None
    if key in GPX_SYMBOLS:
        return GPX_SYMBOLS[key]
    rest = key.split(" ", 1)
    return GPX_SYMBOLS.get(rest[1]) if len(rest) == 2 else None


def _is_cue(w: GpxWaypoint) -> bool:
    return _word(w.sym) in GPX_CUES or _word(w.type) in GPX_CUES


def _clean(text: str | None) -> str | None:
    """Plain text from a description, which apps often write as HTML."""
    if not text:
        return None
    t = re.sub(r"(?i)<br\s*/?>|</p\s*>", "\n", text)
    t = re.sub(r"<[^>]+>", "", t)
    t = "\n".join(line.strip() for line in t.split("\n"))
    t = re.sub(r"\n{3,}", "\n\n", t).strip()
    return t or None


def _notes(name: str, desc: str | None, cmt: str | None, links: list[str]) -> str | None:
    parts: list[str] = []
    for t in (_clean(desc), _clean(cmt)):
        if t and t != name and t not in parts:
            parts.append(t)
    for link in links:
        if link not in parts:
            parts.append(link)
    text = "\n\n".join(parts)[:_NOTES].strip()
    return text or None


def _name(value: str | None) -> str | None:
    v = (value or "").strip()[:_NAME].strip()
    return v or None


def _sport(kind: str | None) -> str:
    # The activity classifier already reads the words apps write here
    # ("Ride", "trail_running", "walking"); a word it does not know leaves
    # the track's usual default.
    s = sport_type(kind) if kind else "other"
    return "hiking" if s == "other" else s


def base_name(filename: str | None) -> str:
    stem = PurePath((filename or "").replace("\\", "/")).name
    stem = stem.rsplit(".", 1)[0] if "." in stem else stem
    return _name(stem) or "Imported"


def plan(doc: GpxDocument, filename: str | None = None) -> dict:
    """What the document becomes: `{collection, tracks, places, dropped}`.

    Tracks are the file's `<trk>` lines with two points or more — its routes
    only when it has no tracks, since a file with both usually holds the same
    way twice (the plan, and the line recorded along it). Waypoints are
    places, except a line's turn cues. A file of one point is a place. When
    more than one thing comes out, they are filed together in a collection
    named for the file, so a trip's worth of tracks and stops arrives as one
    thing to show, hide or delete. Raises GpxError when nothing does.
    """
    # What unnamed things are called after: the file's own name for itself,
    # else its file name.
    label = _name(doc.name) or base_name(filename)
    lines = [ln for ln in doc.lines if ln.kind == "trk" and len(ln.points) >= 2]
    if not lines:
        lines = [ln for ln in doc.lines if ln.kind == "rte" and len(ln.points) >= 2]
    wpts = [w for w in doc.waypoints if not (lines and _is_cue(w))]

    tracks = []
    for i, ln in enumerate(lines):
        only = len(lines) == 1
        name = _name(ln.name) or (label if only else f"{label} {i + 1}")
        notes = _notes(name, ln.desc, ln.cmt, ln.links)
        if notes is None and only:
            notes = _notes(name, doc.desc, None, [])
        tracks.append({"name": name, "notes": notes, "color": ln.color,
                       "sport": _sport(ln.type), "coords": ln.points})

    places = []
    for i, w in enumerate(wpts):
        name = _name(w.name) or (label if len(wpts) == 1 else f"{label} {i + 1}")
        places.append({
            "name": name, "notes": _notes(name, w.desc, w.cmt, w.links), "color": w.color,
            "icon": icon_for(w.sym) or icon_for(w.icon) or "marker",
            "lat": w.lat, "lng": w.lng, "ele": w.ele,
        })

    if not tracks and not places:
        # A file of one point is the usual way a single spot is shared; it
        # takes its track's name, else the file's.
        lone = next(((ln, ln.points[0]) for ln in doc.lines if ln.points), None)
        if lone is None:
            raise GpxError("there are no tracks or places in it")
        ln, p = lone
        name = _name(ln.name) or label
        places.append({"name": name, "notes": _notes(name, ln.desc, ln.cmt, ln.links), "color": ln.color,
                       "icon": "marker", "lat": p[1], "lng": p[0], "ele": p[2]})

    max_tracks, max_places = int(GPX_LIMITS["tracks"]), int(GPX_LIMITS["places"])
    dropped = max(0, len(tracks) - max_tracks) + max(0, len(places) - max_places)
    tracks, places = tracks[:max_tracks], places[:max_places]
    collection = label if len(tracks) + len(places) > 1 else None
    return {"collection": collection, "tracks": tracks, "places": places, "dropped": dropped}
