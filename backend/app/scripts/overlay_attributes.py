# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Which overlay attributes are carried in the tiles, and which anything reads.

Every attribute a trail carries is paid for three times — in the download, in
the parse and in the tile cache's memory — and the overlay's trails are most of
a mid-zoom tile (docs/map-performance-audit.md §3.8). An attribute nothing
reads is pure cost. This script finds them, by putting two lists side by side
for each overlay source-layer:

* the attributes the built tiles actually carry, read from an archive;
* the attributes something reads: every style document's expressions (the
  phone's `map_style.json`, the backdrops, and any web style dump given with
  `--style`), and the code that reads feature properties at runtime (taps,
  label ranking) in `frontend/src` and `mobile/app/src/main`.

What it prints is the evidence behind `tippecanoe_writer.OVERLAY_ATTRIBUTES`.
It errs towards "read": a runtime read cannot be tied to a layer statically, so
it counts for every layer, and a file that merely spells an attribute in a
property access counts. A false "read" costs a few bytes; a false "unread"
blanks part of the map.

Standard library only, so it runs on the host, where the frontend and mobile
sources are, as well as in the backend container (which has only `backend/`):

    python3 backend/app/scripts/overlay_attributes.py --archive map-data/master_overlay.pmtiles

The web map's style is built at runtime and is not on disk. To include it
(Node 22 or later, as in the frontend container):

    docker exec frontend node --import ./scripts/extensionless-resolver.mjs \\
        --input-type=module -e 'const m = await import("./src/pages/maps/style/index.js");
        console.log(JSON.stringify(m.buildStyle("", { merged: true })))' > web.json
    python3 backend/app/scripts/overlay_attributes.py --archive … --style web.json

Measured 2026-11-29, the web style read no overlay attribute the phone's
`map_style.json` does not, so the default styles alone give the same answer.
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

OVERLAY_LAYERS = ("trails", "water", "areas", "infra", "landuse")

#: Sources whose layer names are the overlay's own: the overlay archive served
#: alone (the phone's style), and the web map's merged source, where each
#: overlay layer carries the `ov_` prefix (go-pmtiles/merged, server/join.go).
OVERLAY_SOURCES = {"overlay": "", "tiles": "ov_"}

#: GeoJSON sources filled with copies of overlay features at runtime, mapped to
#: the overlay layer they copy. usePublicLandLabelRank writes the landuse
#: label points, every property included, into `publicland_labels`.
DERIVED_SOURCES = {"publicland_labels": "landuse"}

_REPO = Path(__file__).resolve().parents[3]
_STATIC = Path(__file__).resolve().parents[1] / "static"
DEFAULT_STYLES = [_STATIC / "map_style.json", _STATIC / "backdrop_style_light.json",
                  _STATIC / "backdrop_style_dark.json"]
DEFAULT_CODE = [_REPO / "frontend" / "src", _REPO / "mobile" / "app" / "src" / "main"]

# Legacy (pre-expression) filters name the key bare: ["==", "kind", "path"].
_LEGACY_OPS = {"==", "!=", "<", "<=", ">", ">=", "in", "!in", "has", "!has"}
_TOKEN = re.compile(r"\{([^{}]+)\}")


# ── Style documents ──────────────────────────────────────────────────────────

def expression_keys(node) -> set[str]:
    """Every feature-property key an expression, filter or layout value reads.

    `["get", k]`, `["has", k]`, legacy filters (`["==", k, v]`) and `{k}` text
    tokens; `["properties"]` reads everything and comes back as `"*"`. Over-
    collects on purpose — the needle of `["in", "sub", ["get", "name"]]` is
    taken for a key too — because a false read only keeps an attribute.
    """
    keys: set[str] = set()

    def walk(n):
        if isinstance(n, dict):
            for v in n.values():
                walk(v)
        elif isinstance(n, list):
            if n and isinstance(n[0], str):
                op = n[0]
                if op in ("get", "has", "!has") or op in _LEGACY_OPS:
                    if len(n) >= 2 and isinstance(n[1], str) and not n[1].startswith("$"):
                        keys.add(n[1])
                elif op == "properties":
                    keys.add("*")
            for v in n:
                walk(v)
        elif isinstance(n, str):
            keys.update(_TOKEN.findall(n))

    walk(node)
    return keys


def style_reads(style: dict) -> dict[str, dict[str, set[str]]]:
    """{overlay layer: {key: {style layer ids that read it}}} for one style."""
    out: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for layer in style.get("layers", []):
        src = layer.get("source")
        target = None
        if src in OVERLAY_SOURCES:
            prefix = OVERLAY_SOURCES[src]
            sl = layer.get("source-layer") or ""
            if sl.startswith(prefix) and sl[len(prefix):] in OVERLAY_LAYERS:
                target = sl[len(prefix):]
        elif src in DERIVED_SOURCES:
            target = DERIVED_SOURCES[src]
        if target is None:
            continue
        for part in ("filter", "layout", "paint"):
            for k in expression_keys(layer.get(part)):
                out[target][k].add(layer.get("id", "?"))
    return out


# ── Runtime property reads ───────────────────────────────────────────────────

_JS_READS = [
    re.compile(r"properties\??\.\s*(\w+)"),
    re.compile(r"properties\??\.?\[\s*[\"'](\w+)[\"']"),
    # `const p = f.properties || {}` and the like, then `p.name`.
    re.compile(r"\b(?:p|props)\??\.(\w+)"),
]
_KT_READS = [
    re.compile(r"get(?:String|Number|Boolean)Property\(\s*\"(\w+)\""),
    re.compile(r"Expression\.(?:get|has)\(\s*\"(\w+)\""),
]
_KT_DYNAMIC = re.compile(r"Property\(\s*it\s*\)")
_STRING = re.compile(r"\"(\w+)\"")


def code_reads(roots) -> dict[str, set[str]]:
    """{key: {"path:line", …}} for property reads in JS/JSX/Kotlin sources.

    Only files that read rendered or source features (or set data built from
    them) can read a tile's properties, so only those are scanned. A Kotlin
    read through a variable — `listOf("kind", …).firstNotNullOfOrNull {
    f.getStringProperty(it) }` — counts every string literal on its line.
    """
    out: dict[str, set[str]] = defaultdict(set)
    for root in roots:
        root = Path(root)
        if not root.exists():
            print(f"note: {root} not found; its runtime reads are not counted", file=sys.stderr)
            continue
        for path in root.rglob("*"):
            if path.suffix not in (".js", ".jsx", ".kt") or "/test" in path.as_posix():
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            if not re.search(r"query(?:Rendered|Source)Features|Property\(", text):
                continue
            pats = _KT_READS if path.suffix == ".kt" else _JS_READS
            for i, line in enumerate(text.splitlines(), 1):
                where = f"{path.relative_to(_REPO) if _REPO in path.parents else path}:{i}"
                for pat in pats:
                    for k in pat.findall(line):
                        out[k].add(where)
                if path.suffix == ".kt" and _KT_DYNAMIC.search(line):
                    for k in _STRING.findall(line):
                        out[k].add(where)
    return out


# ── Tiles: a minimal PMTiles v3 and MVT reader ───────────────────────────────

def _varint(buf: bytes, i: int) -> tuple[int, int]:
    shift = result = 0
    while True:
        b = buf[i]
        i += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, i
        shift += 7


def _fields(buf: bytes):
    """(field number, wire type, value) for each field of a protobuf message."""
    i, n = 0, len(buf)
    while i < n:
        tag, i = _varint(buf, i)
        f, wt = tag >> 3, tag & 7
        if wt == 0:
            v, i = _varint(buf, i)
        elif wt == 2:
            ln, i = _varint(buf, i)
            v, i = buf[i:i + ln], i + ln
        elif wt == 5:
            v, i = buf[i:i + 4], i + 4
        elif wt == 1:
            v, i = buf[i:i + 8], i + 8
        else:
            raise ValueError(f"wire type {wt}")
        yield f, wt, v


def _decompress(data: bytes, compression: int) -> bytes:
    return gzip.decompress(data) if compression == 2 or data[:2] == b"\x1f\x8b" else data


def _directory(buf: bytes):
    n, i = _varint(buf, 0)
    ids, tid = [], 0
    for _ in range(n):
        d, i = _varint(buf, i)
        tid += d
        ids.append(tid)
    cols = []
    for _ in range(3):
        col = []
        for _ in range(n):
            v, i = _varint(buf, i)
            col.append(v)
        cols.append(col)
    runs, lens, offs = cols
    out = []
    for k in range(n):
        off = offs[k] - 1 if offs[k] else out[-1][3] + out[-1][2]
        out.append((ids[k], runs[k], lens[k], off))
    return out


def _tileid_zoom(tid: int) -> int:
    z, acc = 0, 0
    while acc + (1 << (2 * z)) <= tid:
        acc += 1 << (2 * z)
        z += 1
    return z


def iter_tiles(path):
    """(zoom, decompressed MVT bytes) for every tile of a PMTiles v3 archive."""
    with open(path, "rb") as fh:
        h = fh.read(127)
        if h[:7] != b"PMTiles" or h[7] != 3:
            raise ValueError(f"{path} is not a PMTiles v3 archive")
        u64 = lambda o: int.from_bytes(h[o:o + 8], "little")
        root_off, root_len = u64(8), u64(16)
        leaf_off, data_off = u64(40), u64(56)
        internal, tile_comp = h[97], h[98]

        def read(off, ln):
            fh.seek(off)
            return fh.read(ln)

        def walk(off, ln):
            for tid, run, length, o in _directory(_decompress(read(off, ln), internal)):
                if run == 0:
                    yield from walk(leaf_off + o, length)
                else:
                    yield _tileid_zoom(tid), _decompress(read(data_off + o, length), tile_comp)

        yield from walk(root_off, root_len)


def tile_layer_keys(tile: bytes):
    """(layer name, [keys used by each feature]) for each layer of an MVT tile."""
    for f, _, layer in _fields(tile):
        if f != 3:
            continue
        name, keys, feats = "", [], []
        for lf, _, v in _fields(layer):
            if lf == 1:
                name = v.decode()
            elif lf == 3:
                keys.append(v.decode())
            elif lf == 2:
                feats.append(v)
        used = []
        for feat in feats:
            idx = []
            for ff, wt, v in _fields(feat):
                if ff == 2:
                    j = 0
                    while j < len(v):
                        t, j = _varint(v, j)
                        idx.append(t)
            used.append([keys[t] for t in idx[0::2]])
        yield name, used


def tile_attributes(archive, sample: int = 1):
    """{layer: {key: [features carrying it, min zoom, max zoom]}}."""
    out: dict[str, dict[str, list]] = defaultdict(dict)
    for n, (z, tile) in enumerate(iter_tiles(archive)):
        if n % sample:
            continue
        for name, used in tile_layer_keys(tile):
            name = name[3:] if name.startswith("ov_") else name
            for keys in used:
                for k in keys:
                    s = out[name].setdefault(k, [0, z, z])
                    s[0] += 1
                    s[1], s[2] = min(s[1], z), max(s[2], z)
    return out


# ── Report ───────────────────────────────────────────────────────────────────

def report(archive, styles, code_roots, sample=1) -> dict:
    tiles = tile_attributes(archive, sample)
    reads: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for s in styles:
        doc = json.loads(Path(s).read_text())
        for layer, keys in style_reads(doc).items():
            for k, ids in keys.items():
                reads[layer][k].update(f"{Path(s).name}:{i}" for i in ids)
    runtime = code_reads(code_roots)
    result = {}
    for layer in sorted(tiles):
        rows = {}
        for key, (count, zmin, zmax) in sorted(tiles[layer].items()):
            by_style = sorted(reads[layer].get(key, ())) or (["*"] if "*" in reads[layer] else [])
            by_code = sorted(runtime.get(key, ()))
            rows[key] = {"features": count, "zooms": [zmin, zmax],
                         "style": by_style, "code": by_code,
                         "read": bool(by_style or by_code)}
        result[layer] = rows
    return result


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--archive", required=True, help="an overlay .pmtiles (a part or the master)")
    ap.add_argument("--style", action="append", default=[],
                    help="another style JSON to count (e.g. the web map's); repeatable")
    ap.add_argument("--no-default-styles", action="store_true")
    ap.add_argument("--code", action="append", default=[],
                    help="a source tree to scan for runtime reads (default: frontend/src, mobile/app/src/main)")
    ap.add_argument("--sample", type=int, default=1, help="read every Nth tile (default every tile)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    styles = ([] if args.no_default_styles else [p for p in DEFAULT_STYLES if p.exists()]) + args.style
    rep = report(args.archive, styles, args.code or DEFAULT_CODE, args.sample)
    if args.json:
        print(json.dumps(rep, indent=1))
        return 0
    for layer, rows in rep.items():
        print(f"\n{layer}")
        for key, r in rows.items():
            verdict = "read  " if r["read"] else "UNREAD"
            where = (r["style"][:2] + r["code"][:2])
            more = len(r["style"]) + len(r["code"]) - len(where)
            print(f"  {verdict} {key:18} {r['features']:>8} feats z{r['zooms'][0]}-{r['zooms'][1]}"
                  f"  {', '.join(where)}{f' (+{more})' if more > 0 else ''}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
