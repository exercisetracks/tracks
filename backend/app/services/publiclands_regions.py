# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The public-lands regions, and which one a point is in.

Public lands reach the map from two kinds of source: each downloaded area's
overlay, cut to the ground that area owns, and a region's pack, which holds
all of one region's public land, uncut (docs/public-lands-plan.md). Where both
cover a place, each feature must be drawn from exactly one of them, and
neither the browser nor the tiles can sort that out after the fact: MapLibre's
`within` never matches a polygon, so a style cannot hide one source's fills
where another's are, and overlay features carry no OSM id and are dissolved
from many parcels, so they cannot be matched to a pack's one by one.

So the question is settled when the tiles are built. Every public-land feature,
in an overlay and in a pack alike, is tagged with the code of the region it
belongs to: the first row of this table, in order, whose polygon holds the
representative point of the OSM parcel the feature came from. A pack holds
exactly its region's parcels; the style draws an overlay feature only when its
region has no pack installed. A feature outside every region has no tag and is
always drawn from its overlay.

The region is decided from the whole parcel, before an overlay cuts it to an
area's ground (landuse_builder.collect_feature), so that every overlay and the
pack give a parcel the same answer however the areas are drawn.

**Changing the table means bumping map_builds.OVERLAY_VERSION**, so that every
installed area's overlay is rebuilt with the new tags. A row added, removed or
reordered, or a polygon redrawn, moves parcels between regions; an overlay
still tagged from the old table would then draw a parcel that a pack also
draws, or hide one that no pack holds.

The polygons are in app/data/publiclands_regions.geojson, written by
backend/scripts/build_publiclands_regions.py from Natural Earth (public
domain); that script says how each is drawn and how to rebuild the file.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from pathlib import Path

import shapely
from shapely.geometry import shape
from shapely.geometry.base import BaseGeometry

DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "publiclands_regions.geojson"


@dataclass(frozen=True)
class Region:
    """One row of the table. `polygon` is prepared for repeated point tests."""
    code: str
    name: str
    polygon: BaseGeometry
    bounds: tuple[float, float, float, float]


_table: tuple[Region, ...] | None = None
_lock = threading.Lock()


def load(path: Path = DATA_PATH) -> tuple[Region, ...]:
    """The table in `path`, in file order (which is table order)."""
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    rows = []
    for feat in doc["features"]:
        props = feat["properties"]
        geom = shape(feat["geometry"])
        # Prepared once: a pack build asks for every parcel of a region, up to
        # a million times, and an unprepared test walks every edge each time.
        shapely.prepare(geom)
        rows.append(Region(props["code"], props["name"], geom, tuple(geom.bounds)))
    return tuple(rows)


def table() -> tuple[Region, ...]:
    """The shipped table, read on first use."""
    global _table
    if _table is None:
        with _lock:
            if _table is None:
                _table = load()
    return _table


def codes() -> tuple[str, ...]:
    return tuple(r.code for r in table())


def region_for(lon: float, lat: float) -> str | None:
    """The code of the first region that holds (lon, lat), or None.

    A point on a region's edge counts as inside it, so the answer never hangs
    on which side of a shared vertex rounding put a point. Cheap enough for
    every parcel of a continent: a box test, then the prepared polygon's
    indexed one (a few microseconds).
    """
    for r in table():
        minx, miny, maxx, maxy = r.bounds
        if minx <= lon <= maxx and miny <= lat <= maxy and shapely.intersects_xy(r.polygon, lon, lat):
            return r.code
    return None
