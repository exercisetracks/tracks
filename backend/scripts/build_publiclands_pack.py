#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Build one region's public-lands pack from an OSM extract already on disk.

A pack is a PMTiles archive of the `landuse` layer, z4-12 (the map overzooms it
to z15), holding the region's parcels only: the ones whose representative point
the region table (app/services/publiclands_regions.py) puts in that region.
Installs download it from the index rather than build it, so it is built here,
by hand, once per release of the data, and the steps are the overlay's own:
landuse_builder.build_landuse_features gates, classifies, dissolves, grades and
ranks the names, and tippecanoe_writer writes the tiles, as an area's overlay
does. A pack and an overlay built from the same ground therefore agree.

Run in the backend container, which has osmium, tippecanoe and the app. The
planet basemap must be installed (map_data_dir/planet_basemap.pmtiles): the
names are ranked against its towns, and a pack built without them prints a
name beside a town's wherever they meet. --without-towns builds one anyway.

    docker exec backend python scripts/build_publiclands_pack.py \\
        /map-data/osm/<extract>.osm.pbf /tmp/publiclands/us.pmtiles --region us
    docker cp backend:/tmp/publiclands/us.pmtiles .

It prints the pack's entry for the index ({schema: 1, packs: [...]}); --url
fills in where the pack will be published, or the entry's url is left null for
whoever publishes it. The entry and the pack are both put through the
installer's own checks (publiclands_packs.parse_index and check_pack) before
anything is printed, so a pack this writes is one an install accepts.
--stats adds, for each zoom, the tile count and compressed tile bytes and the
features in its tiles, and the label_z of every name.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import os
import resource
import subprocess
import sys
import tempfile
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

MIN_ZOOM = 4
MAX_ZOOM = 12
LAYER = "landuse"
#: A url the installer accepts, standing in for a missing --url while the entry
#: is checked; the entry printed keeps url null.
_CHECK_URL = "https://github.com/example/example/releases/download/v0/pack.pmtiles"


def _log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def _source(extract: Path) -> str:
    """Where the data came from, for the pack's metadata: OpenStreetMap, as of
    the extract's replication timestamp when it carries one. Not the extract's
    file name: that names the ground it covers, which says nothing the region
    does not, and the copy on the build machine may be named for anything."""
    try:
        stamp = subprocess.run(
            ["osmium", "fileinfo", "-g", "header.option.osmosis_replication_timestamp",
             str(extract)], capture_output=True, text=True, timeout=120).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        stamp = ""
    return f"OpenStreetMap contributors (ODbL), data of {stamp}" if stamp else \
        "OpenStreetMap contributors (ODbL)"


def region_bbox(region) -> list[float]:
    """[west, south, east, north] around a region row's polygon, rounded out to
    0.001°. A region across the antimeridian (the US, by the Aleutians) gets
    the box across it, west > east, as the index allows: the plain box would
    span the whole world, and every install at those latitudes, on any
    continent, would be offered the pack."""
    import shapely

    parts = shapely.get_parts(region.polygon)
    b = shapely.bounds(parts)
    spans = sorted((float(w), float(e)) for w, _, e, _ in b)
    merged: list[list[float]] = []
    for w, e in spans:
        if merged and w <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([w, e])
    # The box is the world less its widest gap; the gap past 180° is the plain box.
    gap, west, east = merged[0][0] + 360.0 - merged[-1][1], merged[0][0], merged[-1][1]
    for (_, e0), (w1, _) in zip(merged, merged[1:]):
        if w1 - e0 > gap:
            gap, west, east = w1 - e0, w1, e0
    south, north = float(b[:, 1].min()), float(b[:, 3].max())
    w, s = (math.floor(v * 1000.0) / 1000.0 for v in (west, south))
    e, n = (math.ceil(v * 1000.0) / 1000.0 for v in (east, north))
    return [max(-180.0, w), max(-90.0, s), min(180.0, e), min(90.0, n)]


def _with_tag(src: Path, out: Path, tag: dict) -> None:
    """Copy `src` to `out` with `tag` under tracks_publiclands in its metadata.

    tippecanoe writes only the metadata it knows, so the tag is added after,
    the way publiclands_packs adds its own to the master: the directories and
    tile data are copied as they are, and only the offsets after the metadata
    move. Written as a JSON string, the form tippecanoe's tools carry through
    (they keep only string-valued keys) and the installer reads either way."""
    from pmtiles.tile import Compression, deserialize_header, serialize_header

    with open(src, "rb") as f:
        h = deserialize_header(f.read(127))
        f.seek(h["metadata_offset"])
        blob = f.read(h["metadata_length"])
        if h["internal_compression"] == Compression.GZIP:
            blob = gzip.decompress(blob)
        meta = json.loads(blob or b"{}")
        meta["tracks_publiclands"] = json.dumps(tag, separators=(",", ":"))
        blob = json.dumps(meta, separators=(",", ":")).encode()
        if h["internal_compression"] == Compression.GZIP:
            blob = gzip.compress(blob, mtime=0)
        new = dict(h)
        new["root_offset"] = 127
        new["metadata_offset"] = 127 + h["root_length"]
        new["metadata_length"] = len(blob)
        new["leaf_directory_offset"] = new["metadata_offset"] + len(blob)
        new["tile_data_offset"] = new["leaf_directory_offset"] + h["leaf_directory_length"]
        with open(out, "wb") as o:
            o.write(serialize_header(new))
            f.seek(h["root_offset"])
            o.write(f.read(h["root_length"]))
            o.write(blob)
            f.seek(h["leaf_directory_offset"])
            o.write(f.read(h["leaf_directory_length"]))
            f.seek(h["tile_data_offset"])
            left = h["tile_data_length"]
            while left:
                chunk = f.read(min(left, 1 << 20))
                if not chunk:
                    raise RuntimeError(f"{src} ended early")
                o.write(chunk)
                left -= len(chunk)
            o.flush()
            os.fsync(o.fileno())


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def tile_stats(path: Path, *, decode: bool) -> dict[int, dict]:
    """Per zoom: tiles, compressed bytes (total, mean, p95, max), and with
    `decode` the features in its tiles by kind. A feature crossing tiles is
    counted once in each, as a client draws it."""
    import mapbox_vector_tile
    from pmtiles.reader import MmapSource, all_tiles

    sizes: dict[int, list[int]] = {}
    kinds: dict[int, Counter] = {}
    # A tile inside a large forest is one run of identical bytes; decode it once.
    seen: dict[bytes, Counter] = {}
    with open(path, "rb") as f:
        for (z, _, _), data in all_tiles(MmapSource(f)):
            sizes.setdefault(z, []).append(len(data))
            if not decode:
                continue
            counts = seen.get(data)
            if counts is None:
                counts = Counter()
                layer = mapbox_vector_tile.decode(gzip.decompress(data)).get(LAYER, {})
                for feat in layer.get("features", ()):
                    p = feat["properties"]
                    counts["labels" if p.get("label") == 1 else
                           "edges" if p.get("edge_label") == 1 else "polygons"] += 1
                if len(data) < 4096 and len(seen) < 65536:  # the repeats are small
                    seen[data] = counts
            kinds.setdefault(z, Counter()).update(counts)
    out = {}
    for z, s in sorted(sizes.items()):
        s.sort()
        out[z] = {"tiles": len(s), "bytes": sum(s), "mean": round(sum(s) / len(s)),
                  "p95": s[min(len(s) - 1, int(0.95 * len(s)))], "max": s[-1],
                  **dict(kinds.get(z, {}))}
    return out


def build(extract: Path, out: Path, *, region: str = "us", url: str | None = None,
          without_towns: bool = False, stats: bool = False, workdir: Path | None = None) -> dict:
    """Build the pack for `region` from `extract` into `out`; returns the index
    entry, with "stats" added when asked for."""
    from app.config import settings
    from app.services import (
        landuse_builder, landuse_labels, map_builds, osm_source, publiclands_packs,
        publiclands_regions, tippecanoe_writer,
    )
    from app.services.pmtiles_extract import is_complete_archive

    rows = {r.code: r for r in publiclands_regions.table()}
    if region not in rows:
        raise SystemExit(f"no region {region!r} in the table (have: {', '.join(rows)})")
    bbox = region_bbox(rows[region])
    if url is not None and not publiclands_packs.parse_index({
            "schema": publiclands_packs.SCHEMA,
            "packs": [{"region": region, "url": url, "size": 1, "sha256": "0" * 64,
                       "bbox": bbox}]}):
        # Refused before the build rather than after it, or by every install.
        raise SystemExit(f"the installer refuses the url {url!r} (its log says why)")
    planet = Path(settings.map_data_dir) / landuse_labels.PLANET_BASEMAP
    if not without_towns and not is_complete_archive(planet):
        raise SystemExit(f"no planet basemap at {planet}: its towns rank the names. "
                         "Install it, or pass --without-towns.")
    started = time.monotonic()
    out = Path(out)
    with tempfile.TemporaryDirectory(prefix="publiclands-", dir=workdir) as tmp:
        tmp = Path(tmp)
        # Cut first: an extract is mostly roads and buildings, and exporting a
        # country's geometry whole would take most of an hour and the disk.
        cut = tmp / "publiclands.osm.pbf"
        _log("Cutting the extract to public lands…")
        subprocess.run(["osmium", "tags-filter", "--overwrite", "-o", str(cut), str(extract),
                        *landuse_builder.osmium_tag_filters()], check=True)
        _log("Exporting its areas…")
        geojson = osm_source.export_geojson(cut)
        if geojson is None:
            raise SystemExit("osmium export failed")
        _log("Building the features…")
        feats = landuse_builder.build_landuse_features(
            osm_source.iter_geojson_features(geojson), region=region)
        if not feats:
            raise SystemExit(f"no public lands of {region} in the extract")
        label_z = Counter(p["label_z"] for _, p, _ in feats if p.get("label") == 1)
        ndjson = tmp / f"{LAYER}.ndjson"
        tippecanoe_writer.features_to_ndjson(feats, ndjson, max_zoom=MAX_ZOOM, layer=LAYER)
        n_feats = len(feats)
        del feats
        _log("Writing the tiles…")
        tiles = tmp / "tiles.pmtiles"
        tippecanoe_writer.build_overlay(
            {LAYER: ndjson}, tiles, min_zoom=MIN_ZOOM, max_zoom=MAX_ZOOM,
            extra_args=("-n", f"{rows[region].name} public lands",
                        "-A", "© OpenStreetMap contributors"))
        built = datetime.now(timezone.utc).isoformat(timespec="seconds")
        tag = {"schema": publiclands_packs.SCHEMA, "region": region, "name": rows[region].name,
               "built": built, "source": _source(extract),
               # The classification the overlay was built with; an install
               # whose overlay is built with another can tell the two apart.
               "classify_version": map_builds.OVERLAY_VERSION}
        out.parent.mkdir(parents=True, exist_ok=True)
        partial = out.with_name(out.name + ".partial")
        try:
            _with_tag(tiles, partial, tag)
            publiclands_packs.check_pack(partial, region)
            os.replace(partial, out)
        finally:
            partial.unlink(missing_ok=True)

    entry = {"region": region, "name": rows[region].name, "url": url,
             "size": out.stat().st_size, "sha256": _sha256(out), "built": built,
             "bbox": bbox}
    if not publiclands_packs.parse_index(
            {"schema": publiclands_packs.SCHEMA, "packs": [{**entry, "url": url or _CHECK_URL}]}):
        raise SystemExit(f"the installer refuses this entry (its log says why): {entry}")
    if stats:
        me = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        kids = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
        entry["stats"] = {
            "seconds": round(time.monotonic() - started),
            "peak_rss_mb": {"self": me // 1024, "largest_tool": kids // 1024},
            "features": n_feats,
            "label_z": dict(sorted(label_z.items())),
            "zooms": tile_stats(out, decode=True),
        }
    return entry


def main(argv: list[str] | None = None) -> dict:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("extract", type=Path, help="an OSM extract (.osm.pbf) covering the region")
    ap.add_argument("output", type=Path, help="where to write the pack (.pmtiles)")
    ap.add_argument("--region", default="us", help="region code from the table (default: us)")
    ap.add_argument("--url", help="where the pack will be published, for its index entry")
    ap.add_argument("--without-towns", action="store_true",
                    help="build without the planet basemap's towns to rank names against")
    ap.add_argument("--stats", action="store_true",
                    help="measure the tiles of each zoom and the names' label_z")
    ap.add_argument("--workdir", type=Path, help="for the temporary files (default: the system's)")
    a = ap.parse_args(argv)
    entry = build(a.extract, a.output, region=a.region, url=a.url,
                  without_towns=a.without_towns, stats=a.stats, workdir=a.workdir)
    print(json.dumps(entry, indent=2))
    return entry


if __name__ == "__main__":
    main()
