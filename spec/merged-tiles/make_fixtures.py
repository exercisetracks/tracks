#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Golden tiles for the web map's merged vector tile, from synthetic archives.

The merged tile (`/api/tiles/merged/{z}/{x}/{y}.mvt`) was joined by the
backend's Python (`app.services.merged_tiles`) and is now joined by a Go
server instead (go-pmtiles/merged; docs/map-performance-plan.md, Phase 2). The
Go server has to give the same answer, and the only honest statement of "the
same answer" was what the Python actually returned -- so this file builds a
set of tiny archives, asks the real route for a fixed list of tiles, and
writes down what came back. The rules behind the answers are in
docs/merged-tiles-spec.md.

**The Python join has been removed**, so this no longer runs against the
current tree: it needs `app/services/merged_tiles.py` and the merged route in
`app/routes/tiles.py` from commit 12f5e8d, the last that has them
(spec/merged-tiles/README.md, "Regenerating", has the commands). The goldens
and archives it wrote are frozen; the check now is the Go server's golden
test (go-pmtiles/merged/server, golden_test.go).

The archives are made up here, feature by feature, and sit at Null Island
(z12 tile 2048/2048, in the Gulf of Guinea). They are **never** cut from
/map-data: the areas downloaded there show where the maintainer lives.

Each archive has the name and the zoom band of the real one, plus, where it
matters, a tile outside that band, which the join must ignore. The features
are chosen to exercise what is easy to get wrong: lines and polygons that cross
the tile edges an overzoom cuts along, points that sit in the cut's margin, a
polygon whose cut leaves a stray line (the GeometryCollection case), a layer
whose extent is not 4096, a layer with no features, values stored as
float/sint/uint (which an overzoom re-encodes), an "empty" detail tile, and a
contours archive whose tiles are stored without gzip.

Tiles are recorded decoded -- layers in order, each feature's id, type,
geometry in tile coordinates and properties -- so a test in another language
can compare feature by feature without depending on any encoder's byte order.

Run it inside the backend container (it imports the backend and its libraries),
from /app so `app` is importable, with those two files restored; it writes a
tar to stdout:

    docker exec -i backend python3 - < spec/merged-tiles/make_fixtures.py \\
        | tar -x -C spec/merged-tiles

While the Python existed, a backend test (test_merged_tiles_golden.py)
imported this file to rebuild the archives and re-run the join, so the
goldens could not drift from it. That test went with the Python.
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import shutil
import sys
import tarfile
import tempfile
import time
from pathlib import Path

import mapbox_vector_tile
from mapbox_vector_tile.Mapbox import vector_tile_pb2
from pmtiles.tile import Compression, TileType, zxy_to_tileid
from pmtiles.writer import write

# ── The synthetic archives ───────────────────────────────────────────────────


def _poly(*rings):
    return {"type": "Polygon", "coordinates": [list(r) + [r[0]] for r in rings]}


def _rect(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def _line(*pts):
    return {"type": "LineString", "coordinates": list(pts)}


def _mline(*lines):
    return {"type": "MultiLineString", "coordinates": [list(l) for l in lines]}


def _pt(x, y):
    return {"type": "Point", "coordinates": (x, y)}


def _mpt(*pts):
    return {"type": "MultiPoint", "coordinates": list(pts)}


def _f(geometry, id=None, **props):
    out = {"geometry": geometry, "properties": props}
    if id is not None:
        out["id"] = id
    return out


#: Values to rewrite after encoding, as (layer, feature index, key) -> (field,
#: value). mapbox_vector_tile only writes int/double/bool/string values, but
#: real archives also carry float, sint and uint ones, and an overzoom
#: re-encodes those.
_VALUE_REWRITES = {
    ("routes", 0, "grade"): ("float_value", 1.5),
    ("routes", 0, "rank"): ("sint_value", -3),
    ("routes", 0, "segments"): ("uint_value", 7),
}

# (z, x, y) -> [(layer name, extent, [features])]. Coordinates are tile units,
# y down, and may run past the tile edge as real tiles' buffers do.
ARCHIVES: dict[str, dict] = {
    "planet_basemap": {
        "tile_compression": "gzip",
        "tiles": {
            (0, 0, 0): [
                ("earth", 4096, [_f(_poly(_rect(0, 0, 4096, 4096)), kind="earth")]),
                ("places", 4096, [_f(_pt(2048, 2048), id=1, name="Null", population=0)]),
            ],
            (7, 64, 64): [
                ("water", 4096, [_f(_poly(_rect(100, 100, 2000, 2000), _rect(500, 500, 900, 900)), kind="ocean")]),
                ("roads", 4096, [_f(_line((0, 0), (4096, 4096)), kind="highway", lanes=4)]),
            ],
            (8, 128, 128): [
                ("roads", 4096, [_f(_line((0, 2048), (4096, 2048)), kind="major_road", oneway=True)]),
                ("places", 4096, [_f(_pt(1000, 1000), name="Ilha Nula", population=1200)]),
            ],
            (12, 2048, 2048): [
                ("earth", 4096, [_f(_poly(_rect(-64, -64, 4160, 4160)), kind="earth")]),
                ("water", 4096, [
                    # Straddles the z13 children's x=2048 cut, and has a hole on it.
                    _f(_poly(_rect(1000, 500, 3000, 1500), _rect(1800, 800, 2200, 1200)), id=11, kind="lake",
                       name="Lago"),
                ]),
                ("roads", 4096, [
                    _f(_line((-50, 1024), (4150, 1024)), id=21, kind="major_road", name="Rua Um"),
                    _f(_line((100, 100), (2000, 2100), (3900, 3900)), id=22, kind="minor_road"),
                    _f(_line((3000, 3000), (3500, 3200)), kind="path"),
                    _f(_mline([(200, 200), (600, 300)], [(300, 2500), (900, 3500)]), id=24, kind="track"),
                ]),
                ("places", 4096, [
                    _f(_pt(500, 500), id=31, name="Ponto", population=12, elevation=3.25),
                    # In the top-right child, and in the top-left child's margin.
                    _f(_pt(2100, 1000), id=32, name="Beira", capital=False),
                    _f(_pt(4000, 4000), id=33, name="Canto"),
                    _f(_mpt((100, 100), (3000, 100)), id=34, kind="islets"),
                ]),
            ],
            (12, 2049, 2048): [
                ("earth", 4096, [_f(_poly(_rect(0, 0, 4096, 4096)), kind="earth")]),
                ("landuse", 4096, [
                    # Cut for z13 4098/4096 (its top-left child), its arm runs
                    # along the cut's west edge (x = -128 here, -256 there): the
                    # cut is the area plus a stray line, a GeometryCollection.
                    _f(_poly([(-200, 0), (50, 0), (50, 50), (-128, 50), (-128, 150), (-200, 150)]), id=41,
                       kind="forest"),
                ]),
                ("roads", 4096, [_f(_line((0, 3000), (4096, 3100)), id=42, kind="minor_road")]),
            ],
            # Out of band: the planet is read at z0-12 only, and past that its
            # z12 tile is cut down. This must never appear.
            (13, 4096, 4096): [
                ("roads", 4096, [_f(_line((0, 0), (10, 10)), src="planet z13, out of band")]),
            ],
        },
    },
    "master_basemap_detail": {
        "tile_compression": "gzip",
        "tiles": {
            (13, 4096, 4096): [
                ("roads", 4096, [_f(_line((0, 2048), (4096, 2048)), id=101, kind="major_road", name="Rua Um")]),
                ("buildings", 4096, [_f(_poly(_rect(1000, 1000, 1200, 1300)), id=102, height=6.5)]),
                ("water", 4096, [_f(_poly(_rect(2000, 1000, 4096, 3000)), kind="lake")]),
            ],
            (14, 8192, 8192): [
                ("roads", 4096, [_f(_line((0, 4096), (4096, 4096)), id=111, kind="major_road")]),
            ],
            (15, 16384, 16384): [
                ("buildings", 4096, [_f(_poly(_rect(100, 100, 900, 700)), id=121, height=12)]),
            ],
            # Present but empty: decompresses to nothing, so it counts as no
            # detail, and the planet's z12 is cut down here instead.
            (13, 4097, 4097): b"",
            # Out of band (detail is z13-15): never read.
            (12, 2048, 2048): [
                ("roads", 4096, [_f(_line((0, 0), (10, 10)), src="detail z12, out of band")]),
            ],
        },
    },
    "master_overlay": {
        "tile_compression": "gzip",
        "tiles": {
            # Out of band (overlay is z6-15).
            (5, 16, 16): [("trails", 4096, [_f(_line((0, 0), (10, 10)), src="overlay z5, out of band")])],
            (6, 32, 32): [
                ("trails", 4096, [_f(_line((0, 0), (4096, 100)), id=201, name="Trilha")]),
                ("landuse", 4096, [_f(_poly(_rect(10, 10, 300, 300)), kind="park")]),
            ],
            (8, 128, 128): [
                # The same layer name as the basemap's: must land as ov_water.
                ("water", 4096, [_f(_poly(_rect(0, 0, 500, 500)), kind="river")]),
            ],
            (12, 2048, 2048): [
                ("trails", 4096, [_f(_line((0, 0), (4096, 4096)), id=211, name="Trilha Longa", sac_scale=2)]),
                ("water", 4096, [_f(_line((2000, 0), (2000, 4096)), kind="stream", intermittent=True)]),
            ],
            (13, 4096, 4096): [
                ("trails", 4096, [_f(_line((0, 0), (4096, 4096)), id=221, name="Trilha Longa")]),
                ("landuse", 4096, [_f(_poly(_rect(0, 0, 4096, 1000)), kind="park")]),
            ],
            (15, 16384, 16384): [
                ("trails", 4096, [_f(_line((0, 0), (4096, 4096)), id=231, name="Trilha Longa")]),
            ],
        },
    },
    "master_routes": {
        "tile_compression": "gzip",
        "tiles": {
            (3, 4, 4): [("routes", 4096, [_f(_line((0, 0), (4096, 4096)), id=301, feat_key="ncn:1", network="ncn")])],
            (7, 64, 64): [("routes", 4096, [_f(_line((0, 100), (4096, 100)), id=311, feat_key="ncn:1")])],
            (8, 128, 128): [("routes", 4096, [_f(_line((0, 200), (4096, 200)), id=321, feat_key="ncn:1")])],
            (12, 2048, 2048): [
                ("routes", 4096, [
                    # Through all four z13 children. grade/rank/segments are
                    # rewritten to float/sint/uint values (_VALUE_REWRITES).
                    _f(_line((-200, 2048), (2048, 1900), (4300, 2200)), id=331, feat_key="pct:1",
                       network="nwn", length_km=4265.5, is_loop=False, grade=0.0, rank=0, segments=0),
                    _f(_mline([(1000, 3000), (3000, 3100)], [(100, 3900), (300, 4000)]), id=332,
                       feat_key="ncn:9", network="ncn"),
                    # No id: an overzoom writes id 0 for it (see the spec).
                    _f(_line((2500, 2500), (2600, 3600)), feat_key="lcn:3", ref="3"),
                    # In the top-left corner: reaches the z14 and z15 corner tiles.
                    _f(_line((50, 50), (900, 700)), id=333, feat_key="lcn:4"),
                ]),
                # A layer with no features: kept as it is at z12, dropped by an overzoom.
                ("route_labels", 4096, []),
            ],
            # Out of band (routes stop at z12): z13 is cut from z12, never read here.
            (13, 4096, 4096): [("routes", 4096, [_f(_line((0, 0), (10, 10)), src="routes z13, out of band")])],
        },
    },
    "master_contours": {
        # Stored without gzip: the join sniffs the gzip magic rather than
        # trusting the header, and must take a raw tile as it is.
        "tile_compression": "none",
        "tiles": {
            (9, 256, 256): [("contours", 4096, [_f(_line((0, 1000), (4096, 1200)), ele=100, idx=True)])],
            (12, 2048, 2048): [
                # Extent 1024, not 4096: an overzoom scales by 4096 / extent too.
                ("contours", 1024, [
                    _f(_line((-10, 300), (500, 260), (1040, 320)), ele=120, idx=False),
                    _f(_line((100, 900), (900, 100)), ele=140, idx=True),
                    # A closed contour around a hill in the bottom-right child.
                    _f(_line((800, 800), (900, 800), (900, 900), (800, 900), (800, 800)), ele=160, idx=False),
                    # In the top-left corner: reaches the z14 and z15 corner tiles.
                    _f(_line((10, 10), (200, 150)), ele=180, idx=False),
                ]),
            ],
        },
    },
    "master_pois": {
        "tile_compression": "gzip",
        "tiles": {
            (4, 8, 8): [("pois", 4096, [_f(_pt(2048, 2048), id=501, kind="peak", name="Pico")])],
            (12, 2048, 2048): [
                ("pois", 4096, [
                    _f(_pt(1500, 1500), id=511, kind="spring", name="Fonte"),
                    _f(_pt(3800, 600), id=512, kind="campsite", name="Campo", icon_zoom=12),
                ]),
            ],
            (13, 4096, 4096): [
                ("pois", 4096, [
                    _f(_pt(10, 10), id=521, kind="peak", name="Pico Norte", label_zoom=13),
                    _f(_pt(4090, 2000), id=522, kind="spring"),
                    _f(_pt(2000, 4095), id=523, kind="trailhead"),
                    _f(_pt(2100, 50), id=524, kind="viewpoint"),
                    # Past the tile's edge, in its buffer.
                    _f(_pt(4200, 100), id=525, kind="shelter"),
                    _f(_mpt((300, 300), (3000, 300), (300, 3000)), id=526, kind="cairns"),
                ]),
            ],
        },
    },
}


def _encode(layers) -> bytes:
    """A tile of [layers], each encoded on its own so each keeps its extent."""
    body = b""
    for name, extent, features in layers:
        raw = mapbox_vector_tile.encode(
            [{"name": name, "features": features}],
            default_options={"y_coord_down": True, "extents": extent},
        )
        body += _rewrite_values(raw, name, features)
    return body


def _rewrite_values(raw: bytes, name: str, features) -> bytes:
    wanted = {(i, k): v for (layer, i, k), v in _VALUE_REWRITES.items() if layer == name}
    if not wanted:
        return raw
    tile = vector_tile_pb2.tile()
    tile.ParseFromString(raw)
    layer = tile.layers[0]
    for (i, key), (field, value) in wanted.items():
        tags = layer.features[i].tags
        for t in range(0, len(tags), 2):
            if layer.keys[tags[t]] == key:
                new = layer.values.add()
                setattr(new, field, value)
                tags[t + 1] = len(layer.values) - 1
    return tile.SerializeToString()


def build_archives(out_dir: Path) -> None:
    """Write every synthetic archive into [out_dir], byte-for-byte reproducibly."""
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, spec in ARCHIVES.items():
        gz = spec["tile_compression"] == "gzip"
        tiles = {}
        for zxy, layers in spec["tiles"].items():
            data = layers if isinstance(layers, bytes) else _encode(layers)
            tiles[zxy] = gzip.compress(data, compresslevel=9, mtime=0) if gz else data
        zooms = [z for z, _, _ in tiles]
        with write(str(out_dir / f"{name}.pmtiles")) as w:
            for zxy in sorted(tiles, key=lambda t: zxy_to_tileid(*t)):
                w.write_tile(zxy_to_tileid(*zxy), tiles[zxy])
            w.finalize({
                "tile_type": TileType.MVT,
                "tile_compression": Compression.GZIP if gz else Compression.NONE,
                "min_zoom": min(zooms), "max_zoom": max(zooms),
                "min_lon_e7": 0, "min_lat_e7": -10_000_000, "max_lon_e7": 10_000_000, "max_lat_e7": 0,
                "center_lon_e7": 0, "center_lat_e7": 0, "center_zoom": 12,
            }, {"name": name, "description": "Synthetic fixture for spec/merged-tiles; not map data."})


# ── The requests ─────────────────────────────────────────────────────────────

# (name, z, x, y, v). v=None sends no `v` at all.
CASES: list[tuple[str, int, int, int, str | None]] = [
    ("z0 planet only", 0, 0, 0, None),
    ("z3 routes only (their first zoom)", 3, 4, 4, None),
    ("z4 pois only (their first zoom)", 4, 8, 8, "1"),
    ("z5 overlay tile out of band, nothing else: 204", 5, 16, 16, None),
    ("z6 overlay only (its first zoom)", 6, 32, 32, None),
    ("z7 planet and routes", 7, 64, 64, None),
    ("z8 planet, overlay and routes, both with water", 8, 128, 128, "1"),
    ("z9 contours only (their first zoom)", 9, 256, 256, None),
    ("z12 every archive, detail z12 ignored", 12, 2048, 2048, None),
    ("z12 every archive, versioned", 12, 2048, 2048, "1700000000-0-1700000001-0-0-0"),
    ("z12 every archive, stale version still served and cached for good", 12, 2048, 2048, "0-0-0-0-0-0"),
    ("z12 every archive, empty v is unversioned", 12, 2048, 2048, ""),
    ("z12 planet only", 12, 2049, 2048, None),
    ("z12 nothing anywhere: 204", 12, 100, 100, None),
    ("z12 nothing anywhere, versioned: 204 cached for good", 12, 100, 100, "1"),
    ("z13 detail, overlay, pois native; routes and contours cut from z12", 13, 4096, 4096, None),
    ("z13 no detail: planet cut from z12 (top-right child)", 13, 4097, 4096, None),
    ("z13 no detail: planet cut from z12 (bottom-left child)", 13, 4096, 4097, None),
    ("z13 empty detail tile counts as none: planet cut from z12", 13, 4097, 4097, None),
    ("z13 planet cut leaves a polygon and a stray line: only the area kept", 13, 4098, 4096, None),
    ("z13 nothing anywhere: 204", 13, 0, 0, None),
    ("z14 detail native; routes, contours from z12, pois from z13", 14, 8192, 8192, None),
    ("z14 no detail: planet from z12; pois from z13 (right child)", 14, 8193, 8192, None),
    ("z14 no detail: planet from z12, bottom-right corner", 14, 8195, 8195, None),
    ("z15 detail and overlay native; the rest cut, pois from z13", 15, 16384, 16384, None),
    ("z15 no detail: planet cut three zooms down", 15, 16391, 16388, None),
    ("z16 past MAX_ZOOM: 204", 16, 32768, 32768, None),
    ("negative zoom: 204", -1, 0, 0, None),
]


# ── Decoding what came back ─────────────────────────────────────────────────

_TYPES = {0: "Unknown", 1: "Point", 2: "LineString", 3: "Polygon"}


def _varint(buf: bytes, i: int) -> tuple[int, int]:
    shift = result = 0
    while True:
        b = buf[i]
        i += 1
        result |= (b & 0x7F) << shift
        if b < 0x80:
            return result, i
        shift += 7


def _top_level_layers(body: bytes) -> list[bytes]:
    """Each Tile.layers (field 3) payload, as the bytes on the wire."""
    out, i = [], 0
    while i < len(body):
        key, i = _varint(body, i)
        length, i = _varint(body, i)
        if key >> 3 == 3:
            out.append(body[i:i + length])
        i += length
    return out


def _geometry(cmds) -> list:
    """The command stream as parts of [x, y] in tile units (a ring's closing
    point is not repeated: MVT does not store it)."""
    parts, cur, x, y, i = [], None, 0, 0, 0
    while i < len(cmds):
        cmd, count = cmds[i] & 7, cmds[i] >> 3
        i += 1
        if cmd == 7:
            continue
        for _ in range(count):
            dx, dy = cmds[i], cmds[i + 1]
            i += 2
            x += (dx >> 1) ^ -(dx & 1)
            y += (dy >> 1) ^ -(dy & 1)
            if cmd == 1:
                cur = []
                parts.append(cur)
            cur.append([x, y])
    return parts


def _value(v) -> tuple[str, object]:
    (field, value), = v.ListFields()
    return field.name, value


def decode_body(body: bytes) -> list[dict]:
    """A tile as JSON-ready layers, in wire order."""
    layers = []
    for raw in _top_level_layers(body):
        layer = vector_tile_pb2.tile.layer()
        layer.ParseFromString(raw)
        features = []
        for f in layer.features:
            props, types = {}, {}
            for k, vi in zip(f.tags[::2], f.tags[1::2]):
                field, value = _value(layer.values[vi])
                props[layer.keys[k]] = value
                types[layer.keys[k]] = field
            geometry = _geometry(list(f.geometry))
            if f.type == 1:
                geometry = [p for part in geometry for p in part]
            features.append({
                "id": f.id if f.HasField("id") else None,
                "type": _TYPES[f.type],
                "geometry": geometry,
                "properties": props,
                "property_types": types,
            })
        layers.append({
            "name": layer.name,
            "version": layer.version,
            "extent": layer.extent,
            "layer_sha256": hashlib.sha256(raw).hexdigest(),
            "features": features,
        })
    return layers


def _provenance(layers: list[dict], body: bytes, archive_dir: Path, z, x, y) -> None:
    """Mark each layer `passthrough` (its bytes are a source layer's, renamed)
    or `overzoom` (decoded, cut and re-encoded), by looking for the bytes in the
    archives' own z/x/y tile. Found empirically, not from merged_tiles' rules,
    so it cannot repeat a mistake in them."""
    from pmtiles.reader import MmapSource, Reader

    from app.services import merged_tiles

    candidates = []
    for name, prefix, _, _ in merged_tiles.SOURCES:
        p = archive_dir / f"{name}.pmtiles"
        if not p.is_file() or z < 0 or z > 31:
            continue
        with open(p, "rb") as fh:
            data = Reader(MmapSource(fh)).get(z, x, y)
        if not data:
            continue
        if data[:2] == b"\x1f\x8b":
            data = gzip.decompress(data)
        for raw in _top_level_layers(merged_tiles.rename_layers(data, prefix)):
            candidates.append((hashlib.sha256(raw).hexdigest(), name))
    for layer in layers:
        found = [name for sha, name in candidates if sha == layer["layer_sha256"]]
        layer["how"] = "passthrough" if found else "overzoom"
        layer["archive"] = found[0] if found else None


def run_cases(archive_dir: Path) -> dict:
    """Every case in CASES, asked of the real route over [archive_dir]."""
    from fastapi.testclient import TestClient

    from app.config import settings
    from app.main import app
    from app.services import merged_tiles

    def reset():
        for _, f, _ in merged_tiles._readers.values():
            f.close()
        merged_tiles._readers.clear()
        merged_tiles._cache.clear()

    saved = settings.map_data_dir
    settings.map_data_dir = str(archive_dir)
    reset()
    try:
        client = TestClient(app)  # no `with`: no lifespan, no startup jobs
        out = []
        for name, z, x, y, v in CASES:
            url = f"/tiles/merged/{z}/{x}/{y}.mvt" + ("" if v is None else f"?v={v}")
            r = client.get(url, headers={"Accept-Encoding": "identity"})
            raw = r.content
            # httpx undoes Content-Encoding: gzip itself; r.content is the MVT.
            case = {
                "name": name,
                "request": {"z": z, "x": x, "y": y, "v": v, "path": url},
                "status": r.status_code,
                "headers": {k: val for k, val in sorted(r.headers.items())
                            if k != "content-length" or r.status_code != 200},
            }
            if r.status_code == 200:
                layers = decode_body(raw)
                _provenance(layers, raw, archive_dir, z, x, y)
                case["body_sha256"] = hashlib.sha256(raw).hexdigest()
                case["layers"] = layers
            out.append(case)
        return {
            "about": "Golden merged tiles: see spec/merged-tiles/README.md and docs/merged-tiles-spec.md.",
            "cases": out,
        }
    finally:
        reset()
        settings.map_data_dir = saved


def golden_json(goldens: dict) -> str:
    """Pretty, but one feature per line: a diff then reads feature by feature."""
    def fmt(obj, depth):
        pad, inner = " " * depth, " " * (depth + 1)
        if isinstance(obj, dict) and "geometry" not in obj and obj:
            items = [f"{inner}{json.dumps(k)}: {fmt(v, depth + 1)}" for k, v in obj.items()]
            return "{\n" + ",\n".join(items) + "\n" + pad + "}"
        if isinstance(obj, list) and obj and isinstance(obj[0], dict):
            return "[\n" + ",\n".join(inner + fmt(v, depth + 1) for v in obj) + "\n" + pad + "]"
        return json.dumps(obj, ensure_ascii=False)
    return fmt(goldens, 0) + "\n"


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="merged-tiles-"))
    try:
        archives = tmp / "archives"
        build_archives(archives)
        goldens = golden_json(run_cases(archives)).encode()
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tar:
            def add(arcname, data):
                info = tarfile.TarInfo(arcname)
                info.size, info.mode, info.mtime = len(data), 0o644, int(time.time())
                tar.addfile(info, io.BytesIO(data))
            for p in sorted(archives.iterdir()):
                add(f"archives/{p.name}", p.read_bytes())
            add("goldens.json", goldens)
        sys.stdout.buffer.write(buf.getvalue())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
