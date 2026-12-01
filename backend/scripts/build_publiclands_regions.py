#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Write the public-lands region table, app/data/publiclands_regions.geojson.

The table (app/services/publiclands_regions.py) decides which region's pack a
public-land parcel belongs to. Each row is a country from Natural Earth's
1:10m admin-0 countries (public domain), grown 20 km out to sea so that
coastal and island reserves stay in, less every other country's land, so that
the land border follows the border line. Only Canada and Mexico touch the
grown US; the one other country it reaches is Russia's Big Diomede, 4 km off
Little Diomede across the Bering Strait.

The grown outline is simplified to ~500 m and rounded to 0.001° (≤ 111 m). Both
are inside the source's own accuracy (1:10m places a border to some hundreds
of metres), and they keep the file a few hundred KB: it ships with the code
and is read at every build.

Run by hand, once per change to the table, from a downloaded copy of the data
(pinned to a release, so a rerun reproduces the file):

    mkdir -p /tmp/ne && curl -fsSLo /tmp/ne/countries.geojson \\
        https://raw.githubusercontent.com/nvkelso/natural-earth-vector/v5.1.2/geojson/ne_10m_admin_0_countries.geojson
    python3 -I backend/scripts/build_publiclands_regions.py /tmp/ne/countries.geojson

It needs only shapely, so it runs on the host or in the backend container. A
changed table needs an OVERLAY_VERSION bump: see the region module's docstring.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
import shapely
from shapely.affinity import translate
from shapely.geometry import MultiPolygon, Polygon, box, mapping, shape
from shapely.geometry.polygon import orient

#: (code, name, Natural Earth ADM0_A3), in table order: a parcel belongs to the
#: first row whose polygon holds its representative point. Codes are lowercase
#: ISO 3166-1 alpha-2. ADM0_A3 "USA" is the fifty states and DC; Puerto Rico,
#: Guam and the other territories are countries of their own in both Natural
#: Earth and ISO 3166-1, and would be rows of their own.
REGIONS = (("us", "United States", "USA"),)

SOURCE = "Natural Earth 1:10m admin-0 countries, v5.1.2"
OUT = Path(__file__).resolve().parents[1] / "app" / "data" / "publiclands_regions.geojson"

EARTH_RADIUS_M = 6_371_008.8
BUFFER_M = 20_000.0
SIMPLIFY_M = 500.0
GRID_DEG = 0.001
# A straight edge in degrees is a curve in the projection and the other way
# round; the 49th-parallel border has vertices hundreds of km apart, and its
# chord in a projection centred on the lower 48 sags tens of km. Every edge
# is cut to this length before it changes coordinates, which keeps the sag
# under a metre.
_DENSIFY_DEG = 0.05
_DENSIFY_M = 5_000.0
_M_PER_DEG = math.pi * EARTH_RADIUS_M / 180.0


def _aeqd(lon0: float, lat0: float):
    """(forward, inverse): the azimuthal equidistant projection on a sphere,
    centred on (lon0, lat0), as callables over (N, 2) coordinate arrays.

    Distances from the centre are exact and others are stretched by c/sin(c):
    under 3% across a part the size of the lower 48, which is plenty for a
    20 km margin. One projection per part keeps every part near its centre.
    """
    p0 = math.radians(lat0)
    sp0, cp0 = math.sin(p0), math.cos(p0)

    def forward(xy):
        lam = np.radians((xy[:, 0] - lon0 + 180.0) % 360.0 - 180.0)
        phi = np.radians(xy[:, 1])
        c = np.arccos(np.clip(sp0 * np.sin(phi) + cp0 * np.cos(phi) * np.cos(lam), -1.0, 1.0))
        k = np.where(c < 1e-12, 1.0, c / np.sin(np.where(c < 1e-12, 1.0, c)))
        x = EARTH_RADIUS_M * k * np.cos(phi) * np.sin(lam)
        y = EARTH_RADIUS_M * k * (cp0 * np.sin(phi) - sp0 * np.cos(phi) * np.cos(lam))
        return np.column_stack([x, y])

    def inverse(xy):
        x, y = xy[:, 0], xy[:, 1]
        rho = np.hypot(x, y)
        c = rho / EARTH_RADIUS_M
        sc, cc = np.sin(c), np.cos(c)
        tilt = np.where(rho < 1e-9, 0.0, y * sc * cp0 / np.where(rho < 1e-9, 1.0, rho))
        phi = np.arcsin(np.clip(cc * sp0 + tilt, -1.0, 1.0))
        lam = np.arctan2(x * sc, rho * cp0 * cc - y * sp0 * sc)
        # Not wrapped: a part beside the antimeridian comes back past ±180,
        # and _wrap cuts it there.
        return np.column_stack([lon0 + np.degrees(lam), np.degrees(phi)])

    return forward, inverse


def _polygons(geom) -> list[Polygon]:
    return [g for g in shapely.get_parts(geom) if isinstance(g, Polygon) and not g.is_empty]


def _wrap(geom) -> list[Polygon]:
    """`geom`'s pieces with the parts past ±180° moved to the other side."""
    out = []
    for shift, window in ((0.0, box(-180, -90, 180, 90)),
                          (-360.0, box(180, -90, 540, 90)),
                          (360.0, box(-540, -90, -180, 90))):
        piece = geom.intersection(window)
        out += [translate(p, xoff=shift) for p in _polygons(piece)]
    return out


def grow(country, metres: float):
    """`country` grown by `metres` on the ground, each part in its own projection.

    Growing each part and joining the results is the same as growing the whole,
    since a buffer of a union is the union of the buffers.
    """
    pieces = []
    for part in _polygons(country):
        centre = part.centroid
        forward, inverse = _aeqd(centre.x, centre.y)
        flat = shapely.transform(shapely.segmentize(part, _DENSIFY_DEG), forward)
        grown = flat.buffer(metres, quad_segs=16)
        pieces += _wrap(shapely.transform(shapely.segmentize(grown, _DENSIFY_M), inverse))
    return shapely.union_all(pieces)


def region_polygon(countries: dict, a3: str):
    """The region of country `a3`: grown out to sea, less every other country."""
    country = countries[a3]
    grown = grow(country, BUFFER_M)
    neighbours = {code: g for code, g in countries.items() if code != a3 and grown.intersects(g)}
    # Printed for the person running this, so that a surprise (a new
    # neighbour, or a lost one) is seen.
    print(f"{a3}: less {', '.join(sorted(neighbours)) or 'nothing'}", file=sys.stderr)
    region = grown.difference(shapely.union_all(list(neighbours.values()))) if neighbours else grown
    region = region.simplify(SIMPLIFY_M / _M_PER_DEG, preserve_topology=True)
    region = shapely.set_precision(region, GRID_DEG)
    return MultiPolygon([orient(p, sign=1.0) for p in _polygons(region)])


def _rounded(coords):
    if isinstance(coords, (list, tuple)) and coords and isinstance(coords[0], (int, float)):
        return [round(float(v), 3) for v in coords]
    return [_rounded(c) for c in coords]


def build(countries_path: Path, out_path: Path) -> None:
    data = json.loads(countries_path.read_text(encoding="utf-8"))
    countries = {}
    for feat in data["features"]:
        a3 = feat["properties"].get("ADM0_A3")
        geom = shape(feat["geometry"])
        countries[a3] = geom if geom.is_valid else geom.buffer(0)
    features = []
    for code, name, a3 in REGIONS:
        poly = region_polygon(countries, a3)
        # The country itself must survive the simplification whole, give or
        # take the ~500 m it was allowed to move (a sliver along a coast).
        lost = countries[a3].difference(poly).area / countries[a3].area
        if lost > 1e-3:
            raise SystemExit(f"{code}: the simplified region misses {lost:.2%} of {a3}")
        geometry = mapping(poly)
        features.append({
            "type": "Feature",
            "properties": {"code": code, "name": name},
            "geometry": {"type": geometry["type"], "coordinates": _rounded(geometry["coordinates"])},
        })
    doc = {
        "type": "FeatureCollection",
        # Foreign members (RFC 7946 §6.1): what the file was made from and how.
        "source": SOURCE,
        "buffer_m": BUFFER_M,
        "simplify_m": SIMPLIFY_M,
        "features": features,
    }
    out_path.write_text(json.dumps(doc, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"wrote {out_path} ({out_path.stat().st_size / 1024:.0f} KB)", file=sys.stderr)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("countries", type=Path, help="ne_10m_admin_0_countries.geojson")
    ap.add_argument("out", type=Path, nargs="?", default=OUT)
    args = ap.parse_args(argv)
    build(args.countries, args.out)


if __name__ == "__main__":
    main()
