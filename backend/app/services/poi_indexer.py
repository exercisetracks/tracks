# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Build and maintain the POI search index.

Sources (in priority order):
  1. GNIS (USGS Geographic Names) — authoritative US natural features; never wiped by reindex
  2. Natural Earth populated places — global cities with accurate centroids
  3. The basemap detail inside each downloaded area — local OSM POIs
     (trailheads, cafes, parks, golf courses…), indexed per area by
     `index_area` when the area is built (map_builds), never on startup

The planet_z7.pmtiles global overview is intentionally NOT indexed because its POI
coordinates are tile-centroid approximations, not authoritative point locations.
"""

from __future__ import annotations

import json
import logging
import math
import gzip
import urllib.request
from pathlib import Path
from typing import Generator

from mapbox_vector_tile.Mapbox import vector_tile_pb2
from pmtiles.reader import Reader, MmapSource
from pmtiles.tile import deserialize_directory, find_tile, zxy_to_tileid
from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.database import SessionLocal
from app.models.poi_search import PoiSearch
from app.services.poi_kinds import spring_detail

logger = logging.getLogger(__name__)

TILE_EXTENT = 4096
LAYERS = frozenset({"pois", "places"})
BATCH_SIZE = 2000

# Kinds from the basemap `places` source-layer that should NOT be extracted from
# vector tiles. Their coordinates are tile-label positions (not geographic centroids),
# so they are systematically inaccurate. Place labels are already rendered by the
# basemap's own label layers; adding them to poi_search would produce duplicates at
# wrong positions. Natural Earth provides accurate city centroids for search.
_SKIP_PLACE_KINDS = frozenset({
    "locality", "neighbourhood", "macrohood", "microhood",
    "administrative", "country", "region", "county", "borough",
    "localadmin", "pseudo",
})


# ── Tile geometry helpers ─────────────────────────────────────────────────────

def _tile_to_lnglat(z: int, x: int, y: int, px: float, py: float) -> tuple[float, float]:
    n = 2.0 ** z
    world_x = (x + px / TILE_EXTENT) / n
    world_y = (y + py / TILE_EXTENT) / n
    lng = world_x * 360.0 - 180.0
    lat = math.degrees(math.atan(math.sinh(math.pi * (1.0 - 2.0 * world_y))))
    return (round(lng, 6), round(lat, 6))


def _value(v):
    """A vector tile value, whichever of its typed fields is set."""
    for _field, value in v.ListFields():
        return value
    return None


def _extract_features(z: int, x: int, y: int, tile_data: bytes) -> Generator[dict, None, None]:
    """The named points in a tile's `pois` and `places` layers.

    Parsed straight from the protobuf, reading only those two layers. The
    general decoder (mapbox_vector_tile.decode) turns every layer's geometry
    into Python objects, roads and buildings included, which made a state's
    worth of z15 tiles take hours; this reads the same points about a
    hundred times faster. A point's first MoveTo is its position, in the
    tile's own y-down pixels, which is what _tile_to_lnglat expects.
    """
    if tile_data[:2] == b"\x1f\x8b":
        try:
            tile_data = gzip.decompress(tile_data)
        except Exception:
            return
    tile = vector_tile_pb2.tile()
    try:
        tile.ParseFromString(tile_data)
    except Exception:
        return

    for layer in tile.layers:
        layer_name = layer.name
        if layer_name not in LAYERS:
            continue
        keys = list(layer.keys)
        values = [_value(v) for v in layer.values]
        for feat in layer.features:
            # POINT, with at least one MoveTo and its x, y.
            if feat.type != 1 or len(feat.geometry) < 3:
                continue
            tags = feat.tags
            props = {keys[tags[i]]: values[tags[i + 1]] for i in range(0, len(tags) - 1, 2)}
            name = props.get("name") or props.get("name:en")
            if not name:
                continue
            kind = props.get("kind")

            # Skip place-label kinds — their tile-pixel coordinates are rendering
            # positions, not geographic centroids, and are badly inaccurate.
            if layer_name == "places" and kind in _SKIP_PLACE_KINDS:
                continue

            gx, gy = feat.geometry[1], feat.geometry[2]
            px = float((gx >> 1) ^ -(gx & 1))
            py = float((gy >> 1) ^ -(gy & 1))
            lng, lat = _tile_to_lnglat(z, x, y, px, py)
            min_zoom = props.get("min_zoom", 15)

            yield {
                "osm_id": feat.id if feat.HasField("id") else None,
                "name": name,
                "kind": kind,
                "kind_detail": spring_detail(kind, name, props.get("kind_detail")),
                "lat": lat,
                "lng": lng,
                "source": layer_name,
                "min_zoom": int(min_zoom) if isinstance(min_zoom, (int, float)) else 15,
            }


# ── One downloaded area ───────────────────────────────────────────────────────

# The basemap's own sources for an area's places: rows from these are replaced
# by `index_area` and removed with the area (map_builds.drop_pois).
AREA_SOURCES = ("pois", "places")


def _tile_xy(z: int, lng: float, lat: float) -> tuple[int, int]:
    n = 2 ** z
    lat = max(min(lat, 85.0511), -85.0511)
    x = int((lng + 180.0) / 360.0 * n)
    y = int((1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * n)
    return min(max(x, 0), n - 1), min(max(y, 0), n - 1)


def _tiles_in_order(get_bytes, header, z: int, xs: range, ys: range):
    """(x, y, bytes) for every tile of zoom `z` in the ranges, in the
    archive's own order.

    pmtiles' `Reader.get` reads and decodes the root and leaf directories
    again on every call — about 5 ms a tile on a state's master, which made
    one area's places a half-hour job. Asked in tile-id order, neighbouring
    tiles share a leaf, so the last few decoded directories are kept and
    each is decoded about once.
    """
    ids = sorted((zxy_to_tileid(z, x, y), x, y) for x in xs for y in ys)
    cache: dict[int, list] = {}

    def directory(offset: int, length: int):
        d = cache.get(offset)
        if d is None:
            if len(cache) >= 8:
                cache.pop(next(iter(cache)))
            d = cache[offset] = deserialize_directory(get_bytes(offset, length))
        return d

    for tile_id, x, y in ids:
        offset, length = header["root_offset"], header["root_length"]
        for _depth in range(4):
            entry = find_tile(directory(offset, length), tile_id)
            if entry is None:
                break
            if entry.run_length == 0:
                offset, length = header["leaf_directory_offset"] + entry.offset, entry.length
                continue
            yield x, y, get_bytes(header["tile_data_offset"] + entry.offset, entry.length)
            break


def index_area(bbox, cancel=None) -> int | None:
    """The basemap's named places inside one area's box, from the master.

    Why the master and not the area's own download: since the server keeps
    each map once (map_store), an area keeps no tiles of its own after its
    build, so the master's detail is the only copy there is. The startup
    reindex used to read per-area source archives that no longer exist,
    after deleting every row they had given — so each restart quietly
    emptied search of cafes, parks and fuel, and "cafe" answered with
    nothing.

    Reads only the archive's deepest zoom inside the box: every place the
    basemap carries is in its deepest tiles, and the shallower ones repeat
    some of them at label positions. Replaces the box's basemap rows in one
    transaction, so a search never sees the area half indexed. Returns the
    count, or None when there is no master to read.
    """
    from app.services import map_store
    path = map_store.master_path(map_store.MASTER_BASEMAP)
    if not path.exists():
        return None
    w, s, e, n = bbox
    rows: list[dict] = []
    seen: set[int] = set()
    with open(path, "rb") as f:
        source = MmapSource(f)
        header = Reader(source).header()
        z = header["max_zoom"]
        x0, y0 = _tile_xy(z, w, n)
        x1, y1 = _tile_xy(z, e, s)
        for k, (x, y, data) in enumerate(_tiles_in_order(source, header, z, range(x0, x1 + 1),
                                                         range(y0, y1 + 1))):
            if cancel is not None and k % 1000 == 0:
                cancel.raise_if_cancelled()
            if not data:
                continue
            for feature in _extract_features(z, x, y, data):
                if not (w <= feature["lng"] <= e and s <= feature["lat"] <= n):
                    continue
                osm_id = feature["osm_id"]
                if osm_id is not None:
                    if osm_id in seen:
                        continue
                    seen.add(osm_id)
                rows.append(feature)

    db = SessionLocal()
    try:
        db.execute(text(
            "DELETE FROM poi_search WHERE source IN :sources "
            "AND point(lng, lat) <@ box(point(:w, :s), point(:e, :n))"
        ).bindparams(bindparam("sources", expanding=True)),
            {"sources": list(AREA_SOURCES), "w": w, "s": s, "e": e, "n": n})
        for start in range(0, len(rows), BATCH_SIZE):
            db.execute(pg_insert(PoiSearch).values(rows[start:start + BATCH_SIZE]))
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
    return len(rows)


# ── Batch insert ──────────────────────────────────────────────────────────────

def _flush_batch(rows: list[dict]) -> int:
    """Upsert a batch of POI rows, skipping osm_id conflicts."""
    db = SessionLocal()
    try:
        stmt = pg_insert(PoiSearch).values(rows).on_conflict_do_nothing()
        db.execute(stmt)
        db.commit()
        return len(rows)
    except Exception as exc:
        db.rollback()
        logger.warning("Batch insert failed (%d rows): %s", len(rows), exc)
        return 0
    finally:
        db.close()


# ── Natural Earth ─────────────────────────────────────────────────────────────

NATURAL_EARTH_URL = (
    "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/"
    "master/geojson/ne_10m_populated_places.geojson"
)
NATURAL_EARTH_FILE = "ne_10m_populated_places.geojson"


def _download_natural_earth(data_dir: Path) -> Path | None:
    dest = data_dir / NATURAL_EARTH_FILE
    if dest.exists():
        try:
            with open(dest) as f:
                json.load(f)
            logger.info("Natural Earth data already present at %s", dest)
            return dest
        except (json.JSONDecodeError, UnicodeDecodeError):
            logger.warning("Natural Earth GeoJSON corrupt — re-downloading")
            dest.unlink(missing_ok=True)

    dest.parent.mkdir(parents=True, exist_ok=True)
    logger.info("Downloading Natural Earth populated places …")
    try:
        urllib.request.urlretrieve(NATURAL_EARTH_URL, str(dest))
        logger.info("Downloaded %s (%.0f KB)", dest, dest.stat().st_size / 1024)
        return dest
    except Exception as e:
        logger.warning("Failed to download Natural Earth data: %s", e)
        dest.unlink(missing_ok=True)
        return None


def _ne_min_zoom(feature_class: str, pop: int) -> int:
    """Map Natural Earth feature class + population to a map min_zoom level.

    Lower min_zoom = more important = appears at lower zoom levels.
    """
    fc_lower = feature_class.lower()
    if "admin-0 capital" in fc_lower:
        return 2
    if "admin-1 capital" in fc_lower or "state capital" in fc_lower:
        return 4
    if pop > 1_000_000:
        return 3
    if pop > 500_000:
        return 4
    if pop > 100_000:
        return 5
    if pop > 50_000:
        return 6
    if pop > 10_000:
        return 7
    return 9


def index_natural_earth(data_dir: Path) -> int:
    path = _download_natural_earth(data_dir)
    if not path:
        return 0

    with open(path) as f:
        fc = json.load(f)

    rows = []
    for feat in fc.get("features", []):
        props = feat.get("properties", {})
        name = props.get("NAME")
        if not name:
            continue
        geom = feat.get("geometry", {})
        if geom.get("type") != "Point":
            continue
        coords = geom.get("coordinates")
        if not coords or len(coords) < 2:
            continue

        lng, lat = float(coords[0]), float(coords[1])
        feature_class = props.get("FEATURECLA", "")
        pop = int(props.get("POP_MAX") or 0)
        min_zoom = _ne_min_zoom(feature_class, pop)

        fc_lower = feature_class.lower()
        if "admin-0 capital" in fc_lower:
            kind_detail = "Capital"
        elif "admin-1 capital" in fc_lower or "state capital" in fc_lower:
            kind_detail = "State Capital"
        elif pop > 100_000:
            kind_detail = "City"
        else:
            kind_detail = "Town"

        rows.append({
            "osm_id": None,
            "name": name,
            "kind": "locality",
            "kind_detail": kind_detail,
            "lat": lat,
            "lng": lng,
            "source": "natural_earth",
            "min_zoom": min_zoom,
        })

    total = 0
    for i in range(0, len(rows), BATCH_SIZE):
        total += _flush_batch(rows[i:i + BATCH_SIZE])

    logger.info("Indexed %d Natural Earth cities into poi_search", total)
    return total


# ── Full reindex ──────────────────────────────────────────────────────────────

def full_reindex() -> None:
    """Refresh the global city index (Natural Earth).

    Only Natural Earth is rebuilt here, on every start. GNIS and the Overpass
    POIs (osm_poi) are slow imports with their own triggers, and the basemap
    places of each downloaded area are indexed with the area
    (map_builds, `index_area`). This used to delete those too and re-read
    them from per-area archives that the masters-only layout no longer
    keeps, which emptied them on every restart.
    """
    from app.config import settings

    db = SessionLocal()
    try:
        db.execute(text("DELETE FROM poi_search WHERE source = 'natural_earth'"))
        db.commit()
    except Exception:
        db.rollback()
    finally:
        db.close()

    index_natural_earth(Path(settings.map_data_dir))
    logger.info("Natural Earth cities reindexed")
