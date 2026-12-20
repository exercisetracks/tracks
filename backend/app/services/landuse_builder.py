# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Build public-land / ownership polygons from OpenStreetMap (download-time).

The Protomaps basemap carries land *cover* (wood/forest/park) but no ownership or
managing agency, so it can't distinguish National Forest from BLM from a National
Park from private land. OSM does: `boundary=protected_area` / `national_park` /
`aboriginal_lands`, `leisure=nature_reserve`, `landuse=military`, with `name`,
`operator`, `ownership`, `protect_class`. This pulls those polygons (one bulk
Overpass fetch as part of a region download — never at runtime), classifies each
to a land type + ownership category, and writes them to a `landuse` MVT layer
(master_publiclands) that the style renders as a tinted overlay and the click-info
panel queries for the land type at a point.

Mirrors area_builder; reuses its polygon assembly + the shared polygon tile writer.

An area's build no longer draws these itself: it keeps each public-land parcel
that touches its ground, whole, in a parcel file beside its overlay
(`parcel_line`), and the server dissolves the union of every area's parcels
into one archive, master_publiclands (services.publiclands_master,
docs/public-lands-plan.md). `build_landuse_features` is that dissolve.
"""

from __future__ import annotations

import json
import logging
import math
import re
import time

import numpy as np
import shapely
from shapely.geometry import LineString, MultiLineString, MultiPolygon, Point, Polygon, shape
from shapely.geometry.base import BaseGeometry
from shapely.geometry.polygon import orient
from shapely.ops import polylabel, unary_union

from app.services import landuse_labels, osm_source, tippecanoe_writer
from app.services.area_builder import _relation_geometry, _way_polygon
from app.services.trail_builder import (
    POLITE_DELAY_S, _overpass, _split_bbox,
)

logger = logging.getLogger(__name__)

# Overpass tag selectors (top-level key → value regex).
_SELECTORS = [
    ("boundary", "protected_area|national_park|aboriginal_lands"),
    ("leisure", "nature_reserve"),
    ("landuse", "military"),
]


# Area-defining tags that mark an element as an actual public-land AREA (mirrors
# the Overpass `_SELECTORS` query). REQUIRED before classify_landuse runs on the
# local-extract path: that path sees every way/relation in the PBF, including the
# forest/wilderness ROADS & TRAILS that share the extract (a Forest-Service road
# carries operator="…Forest Service", a "Hidden Wilderness Road" has "wilderness"
# in its name). Without this gate those linear features pass classify_landuse and
# pollute the public-land layer with dozens of road-name labels.
_BOUNDARY_RE = re.compile(r"^(protected_area|national_park|aboriginal_lands)$")


def _is_landuse_area(tags: dict) -> bool:
    """True only for elements carrying a public-land AREA tag (not roads/trails)."""
    if _BOUNDARY_RE.match(tags.get("boundary") or ""):
        return True
    if (tags.get("leisure") or "") == "nature_reserve":
        return True
    if (tags.get("landuse") or "") == "military":
        return True
    return False


# A BLM field office (or district office) polygon: OSM has polygons named for
# one — "… Field Office", run or owned by the BLM, protect_class 5. The plan
# took them for the offices' administrative districts, which would take in
# private land too, and dropped them (docs/public-lands-plan.md). The data
# says they are the BLM's land: where this was checked they were many-holed
# multipolygons with hardly a town or any housing inside — the holes are
# where the private land is — a seventh of the BLM land there, and nothing
# else covered their ground. Dropped, all that land left the map.
#
# So they are drawn as BLM land, and only the office's name is set aside
# (area_name): it names who manages the land, not a place, and printed as an
# area's name it would sit over parcels miles apart. Unnamed, they dissolve
# with the unnamed BLM land around them, which is what they are. Matched by
# the name together with a BLM operator or owner, so another agency's office
# is left to the other rules.
_BLM_OFFICE_RE = re.compile(r"\b(field|district) office\b", re.IGNORECASE)


def _names_blm(value: str) -> bool:
    """Does an operator/owner string (lower-cased) name the BLM?"""
    return "bureau of land management" in value or "blm" in value


def _is_blm_office(tags: dict) -> bool:
    """Is this one of the polygons named for a BLM office (_BLM_OFFICE_RE)?"""
    if not _BLM_OFFICE_RE.search(tags.get("name") or ""):
        return False
    return (_names_blm((tags.get("operator") or "").lower())
            or _names_blm((tags.get("owner") or "").lower()))


def area_name(tags: dict) -> str:
    """The name an area is dissolved and labelled by: its own, or "" for a
    BLM office's polygon (see _BLM_OFFICE_RE)."""
    if _is_blm_office(tags):
        return ""
    return tags.get("name") or ""


# The category floors: the earliest zoom a category is drawn from, however
# large an area of it is (the area grade, _area_min_zoom, decides the rest). The
# large federal and state lands may start at z4, with the state labels, so a
# big National Forest or Wilderness reads at overview (docs/public-lands-plan.md);
# the grade keeps their small parcels late. Tribal and military land keep their
# later floor: neither is public land in the sense the overview is about.
_FLOOR_LARGE = 4
# Nature reserves (leisure=nature_reserve) from z7, which the maintainer asked
# for: a large reserve is a place people go, and at z9 it came in long after
# the forests around it. Not lower, because "nature reserve" tags everything
# from a pocket park to a ranch easement; the area grade still holds the small
# ones back (one of 4 km² or more is drawn from z7, under 0.8 km² from z11).
_FLOOR_RESERVE = 7


_STATE_NAME_RE = re.compile(r"\bstate (park|forest|recreation|wildlife|beach|natural area|historic)")
_NPS_TYPES = ("national recreation area", "national preserve", "national seashore",
              "national lakeshore", "national historical park", "national historic site",
              "national historic park", "national memorial", "national river",
              "national scenic riverway", "national battlefield", "national park")


def _names_state(name_lower: str) -> bool:
    """Whether a name says it is a state's land: "Riverside State Park"."""
    return bool(_STATE_NAME_RE.search(name_lower))


def _nps_land_type(name_lower: str, title_lower: str) -> str:
    """What to call a Park Service unit in the click panel: its kind, from
    its protection title or its name ("Lake Chelan National Recreation
    Area"), else the Service's land in general."""
    for kind in _NPS_TYPES:
        if kind in title_lower or kind in name_lower:
            return kind.title()
    return "National Park Service land"


def classify_landuse(tags: dict) -> tuple[str, str, str, int] | None:
    """(cat, land_type, ownership, min_zoom_floor) for an area's tags, or None.

    `cat` drives the overlay tint; `land_type` + `ownership` are shown in the
    click panel and labels. `ownership` ∈ public | private | restricted | tribal.
    """
    name = tags.get("name") or ""
    nl = name.lower()
    b = tags.get("boundary") or ""
    lei = tags.get("leisure") or ""
    lu = tags.get("landuse") or ""
    op = (tags.get("operator") or "").lower()
    own = (tags.get("ownership") or "").lower()
    title = (tags.get("protection_title") or "").lower()

    # First, so an office polygon is BLM land whatever else its tags say (some
    # carry an owner only, or leisure=nature_reserve as well).
    if _is_blm_office(tags):
        return ("blm", "BLM public land", "public", _FLOOR_LARGE)
    # Monument name checked BEFORE the generic boundary=national_park match below —
    # OSM tags nearly all NPS units (parks AND monuments alike) with
    # boundary=national_park, so a tag-only check would swallow monuments into
    # "National Park"; the name is the true signal here.
    if "national monument" in nl and "national monument of" not in nl:
        return ("park", "National Monument", "public", _FLOOR_LARGE)
    # boundary=national_park also tags some state parks and beaches in OSM;
    # those were drawn and named as National Parks. Their name settles it:
    # they fall through to the state test below.
    if "national park" in nl or (b == "national_park" and not _names_state(nl)):
        return ("park", "National Park", "public", _FLOOR_LARGE)
    # A Wilderness Study Area is not wilderness: it is land being studied for
    # designation, managed as it was until Congress decides, and drawing it in
    # wilderness green claims a protection it does not have. So it is checked
    # BEFORE the wilderness test below, whose "wilderness" substring it would
    # otherwise match (by name or by protection_title "Wilderness Study Area").
    # Most are the BLM's; the Forest Service's go to their national forest.
    if "wilderness study area" in nl or "wilderness study area" in title:
        if "forest service" in op and not _names_blm(op):
            return ("forest", "National Forest", "public", _FLOOR_LARGE)
        return ("blm", "BLM public land", "public", _FLOOR_LARGE)
    # Name/title checked BEFORE the generic "forest service" operator match below —
    # wildernesses, BLM parcels, etc. are routinely *operated* by the Forest
    # Service too, so an operator-substring check alone would swallow them into
    # "National Forest" (e.g. Glacier Peak Wilderness: operator "United States
    # Forest Service", protection_title "Wilderness Area" — name/title is the
    # true signal here, operator is not).
    if "wilderness" in nl or "wilderness" in title:
        return ("wilderness", "Wilderness Area", "public", _FLOOR_LARGE)
    # The Park Service's other units (national recreation areas, preserves,
    # seashores, historical parks) are parks too, drawn from z4 when large,
    # like the forests beside them. They are tagged leisure=nature_reserve or
    # a bare protected_area, which filed them as nature reserves (from z7) or
    # generic protected areas (from z8), so a recreation area the size of a
    # county came in long after the national forests around it. After the
    # wilderness test: the Park Service runs wildernesses too.
    if "national park service" in op:
        return ("park", _nps_land_type(nl, title), "public", _FLOOR_LARGE)
    if _names_blm(op) or "national conservation area" in nl:
        return ("blm", "BLM public land", "public", _FLOOR_LARGE)
    if "national forest" in nl or "national grassland" in nl or "forest service" in op:
        return ("forest", "National Forest", "public", _FLOOR_LARGE)
    if b == "aboriginal_lands" or "indian reservation" in nl:
        return ("tribal", "Tribal / reservation land", "tribal", 7)
    if lu == "military" or b == "military":
        return ("military", "Military land", "restricted", 7)
    if _names_state(nl) or own == "state":
        return ("state", "State public land", "public", _FLOOR_LARGE)
    if lei == "nature_reserve":
        if own in ("private", "ngo"):
            return ("reserve", "Private nature reserve", "private", _FLOOR_RESERVE)
        return ("reserve", "Nature Reserve", "public", _FLOOR_RESERVE)
    if b == "protected_area":
        if own == "national":
            return ("federal", "Federal public land", "public", _FLOOR_LARGE)
        if own in ("private", "ngo"):
            return ("reserve", "Private protected area", "private", 9)
        return ("federal", "Protected area", "public", 8)
    return None


def fetch_landuse(bbox: tuple[float, float, float, float], timeout: int = 180) -> list[dict]:
    w, s, e, n = bbox
    sel = "".join(
        f'way["{k}"~"^({v})$"]({s},{w},{n},{e});'
        f'relation["{k}"~"^({v})$"]({s},{w},{n},{e});'
        for k, v in _SELECTORS
    )
    q = f"[out:json][timeout:160];({sel});out geom;"
    return _overpass(q, timeout)


def _polygon_parts(geom) -> list[Polygon]:
    """The connected parts of a (Multi)Polygon, or of a collection a cut left."""
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, Polygon):
        return [geom]
    return [p for g in getattr(geom, "geoms", ()) for p in _polygon_parts(g)]


def _oriented(geom):
    """Normalize ring winding (CCW exteriors) so the "left of travel direction"
    convention used by the boundary-label point sampler below consistently
    means "inside the area"."""
    if isinstance(geom, Polygon):
        return orient(geom, sign=1.0)
    if isinstance(geom, MultiPolygon):
        return MultiPolygon([orient(p, sign=1.0) for p in geom.geoms])
    return geom


# Raw OSM boundary vertices are noisy at the scale a rendered line reads at —
# this both looks "jagged" on screen and makes the label-tangent sampling below
# jitter locally. A small topology-preserving simplify smooths both without
# visibly changing the area's shape at normal viewing zooms (~20m tolerance).
_SIMPLIFY_TOLERANCE_DEG = 0.0002

# ── Boundary-label point sampler ────────────────────────────────────────────
# symbol-placement:"line" looks natural but MapLibre recomputes label spacing
# every frame as you zoom/pan, so the text visibly "swims" along the line.
# Instead we precompute a fixed set of (point, bearing) samples along each
# area's ring HERE, at build time. The frontend places plain point symbols at
# these exact lon/lats — a label that IS drawn always sits at the exact same
# spot on the ground — and relies on MapLibre's collision detection (dense
# candidates + text-padding) to thin them naturally: at low zoom the ring
# covers few screen pixels so most candidates collide and are dropped; at high
# zoom the ring spans more pixels so more of them fit. Sampled dense enough
# that collision, not the sampler, is what decides how many show at a given
# zoom (a sparse sampler would just leave gaps no matter how far you zoom in).
_LABEL_SPACING_M = 3600.0
_LABEL_MAX_PER_RING = 300


def _ring_tangent_samples(ring, spacing_m=_LABEL_SPACING_M, max_labels=_LABEL_MAX_PER_RING):
    """Evenly-spaced samples along `ring`: list of (lon, lat, unit_east, unit_north).
    Distances are converted via a flat equirectangular approximation centered on
    the ring's latitude — plenty accurate for spacing/bearing at label scale."""
    length_deg = ring.length
    if length_deg <= 0:
        return []
    lat0 = ring.centroid.y
    m_per_deg_lat = 111320.0
    m_per_deg_lon = 111320.0 * max(math.cos(math.radians(lat0)), 0.15)
    length_m = length_deg * ((m_per_deg_lat + m_per_deg_lon) / 2.0)
    n = max(1, min(max_labels, round(length_m / spacing_m)))
    eps = length_deg / max(n * 50, 200)
    out = []
    for i in range(n):
        d = (i + 0.5) * length_deg / n
        p0 = ring.interpolate(d % length_deg)
        p1 = ring.interpolate((d + eps) % length_deg)
        dx_m = (p1.x - p0.x) * m_per_deg_lon
        dy_m = (p1.y - p0.y) * m_per_deg_lat
        norm = math.hypot(dx_m, dy_m)
        if norm < 1e-9:
            continue
        out.append((p0.x, p0.y, dx_m / norm, dy_m / norm))
    return out


def _bearing_for_text(ux, uy):
    """Tangent unit vector → (MapLibre `text-rotate` degrees clockwise from
    horizontal, flipped 180° whenever that would render the text upside down;
    `flipped` bool). The point itself is baked exactly ON the boundary line —
    perpendicular "off the line" placement is done at render time via a
    constant `text-offset` (ems, so it stays a fixed screen distance from the
    line at every zoom, unlike a baked ground-meters nudge). That offset is
    applied in the label's own local frame BEFORE `text-rotate` turns it to
    match the line, so local -y always lands on the LEFT of the (unflipped)
    travel direction — except flipping the text 180° for readability also
    flips which side "-y" lands on. Callers must correct for that via
    `flipped` (see `_label_side`) or upside-down segments offset backwards."""
    deg = (math.degrees(math.atan2(ux, uy)) - 90.0) % 360.0
    flipped = 90.0 < deg < 270.0
    if flipped:
        deg = (deg + 180.0) % 360.0
    return deg, flipped


def _label_side(flipped: bool, host: bool) -> int:
    """Which of the frontend's two static-offset label layers (`side == 1`:
    text-offset local -y; `side == -1`: local +y) this point belongs on. A
    self label wants the INWARD side, a mirrored `boundary_host` label wants
    OUTWARD — swapped when `flipped` since that already mirrored which local
    direction is inward (see `_bearing_for_text`)."""
    inward = -1 if flipped else 1
    return -inward if host else inward


# ── Area grades ─────────────────────────────────────────────────────────────
# A connected part's grade is the zoom its polygon is first drawn from: big
# public lands (a National Forest's main block) read at overview, small
# reserves later. Areas are in square degrees, which follow the size on screen
# more closely than ground area does: Web Mercator draws a square degree larger
# by sec(lat) as latitude grows, a square kilometre by sec²(lat).
#
# Grades 4 and 5 are about a 10 px square at their zoom (512 px tiles) at 40° N:
# 37.5 km and 18.8 km across, so ≈ 1,400 km² and 350 km² (docs/public-lands-
# plan.md). Checked on a build of a regional extract of about a fifth of the
# lower 48 (2026-11-30, for a since-dropped US-wide archive) and kept: grade 4 took 155
# parts, all national forests, wildernesses and parks but six large BLM and
# state blocks; grade 5 took 286 more, the smallest a ~19 km square, which is
# still a 10 px mark at z5. Their z4-7 tiles were at most 28 KB compressed, so
# size is no reason to show less; lowering grade 4 to 1,000 km² would add 53
# parts of about 8 px each, marks too small to read as areas at z4.
#
# From 6 on, the same rule of a mark worth reading (2026-12-19): at z7 a 4 km²
# parcel is a 3 px fleck, and a region's state sections, small BLM pieces and
# reserves came in as confetti over the forests, the clutter a reference map
# holds back. So ≥ 100 km² from z6, ≥ 20 km² (about 8 px at z8) from z8, then
# 4 km² from z9 and 0.8 km² from z10.
_KM2_PER_SQ_DEG_AT_40N = 111.32 * 111.32 * math.cos(math.radians(40.0))  # ≈ 9,493
GRADE_Z4_KM2_AT_40N = 1400.0
GRADE_Z5_KM2_AT_40N = 350.0
# (least area in deg², zoom), largest first.
_AREA_GRADES = (
    (GRADE_Z4_KM2_AT_40N / _KM2_PER_SQ_DEG_AT_40N, 4),  # ≈ 0.147 deg²
    (GRADE_Z5_KM2_AT_40N / _KM2_PER_SQ_DEG_AT_40N, 5),  # ≈ 0.037 deg²
    (1e-2, 6),      # ≳ 100 km² at 40° N
    (2e-3, 8),      # ≳ 20 km²
    (4e-4, 9),      # ≳ 4 km²
    (8e-5, 10),     # ≳ 0.8 km²
)
_SMALLEST_GRADE = 11


def _area_min_zoom(area_deg2: float, floor: int) -> int:
    """The grade of one connected part of `area_deg2`, never below its
    category's `floor`."""
    for least, zoom in _AREA_GRADES:
        if area_deg2 >= least:
            return max(zoom, floor)
    return max(_SMALLEST_GRADE, floor)


def fetch_landuse_chunked(bbox) -> list[dict]:
    """Public-land ways + relations over a bbox — local extract if available."""
    reg = osm_source.region_elements(bbox)
    if reg is not None:
        # Gate on the area selector FIRST (the Overpass path filters in the query;
        # the local extract does not), so only real public-land polygons reach
        # classify_landuse — not the forest/wilderness roads sharing the extract.
        return [el for el in (reg["ways"] + reg["relations"])
                if _is_landuse_area(el.get("tags") or {})
                and classify_landuse(el.get("tags") or {})]
    cells = _split_bbox(bbox)
    seen: set = set()
    out: list[dict] = []
    for i, cell in enumerate(cells):
        if i:
            time.sleep(POLITE_DELAY_S)
        try:
            els = fetch_landuse(cell)
        except Exception as exc:
            logger.warning("Landuse cell %d/%d failed: %s", i + 1, len(cells), exc)
            continue
        for el in els:
            key = (el.get("type"), el.get("id"))
            if key in seen:
                continue
            seen.add(key)
            out.append(el)
    return out


def is_public_land(tags: dict) -> bool:
    """Is this element a public-land area this layer draws?"""
    return _is_landuse_area(tags) and classify_landuse(tags) is not None


def parcel_id(feature_id) -> str | None:
    """A parcel's stable id, "w<id>" or "r<id>", from an `osmium export -u
    type_id` feature id. osmium numbers an area by its source object, a way's
    as 2 x id and a relation's as 2 x id + 1 ("a20" is way 10, "a41"
    relation 20), so the ids two areas' exports give one parcel agree, and the
    master can draw it once (services.publiclands_master)."""
    if not isinstance(feature_id, str) or len(feature_id) < 2:
        return None
    kind, num = feature_id[0], feature_id[1:]
    if not num.isdigit():
        return None
    if kind == "a":
        n = int(num)
        return f"{'r' if n % 2 else 'w'}{n // 2}"
    if kind in ("w", "r"):
        return feature_id
    return None


def parcel_line(pid: str, geometry: dict, tags: dict) -> str:
    """One line of an area's parcel file: a GeoJSON Feature with the parcel's
    id, its whole geometry and its OSM tags. The tags rather than the
    classification, so the master classifies with the code that builds it."""
    return json.dumps({"type": "Feature", "id": pid, "properties": tags, "geometry": geometry},
                      separators=(",", ":")) + "\n"


def collect_feature(tags: dict, geom, groups: dict) -> None:
    """Gate + classify ONE public-land (Multi)Polygon into ``groups``
    (mutated in place: (cat, land_type, ownership, name) → [floor, [geoms]]).
    Dissolve happens once at the end via dissolve_groups().
    """
    if geom is None or getattr(geom, "is_empty", True):
        return
    if not _is_landuse_area(tags):
        return
    cls = classify_landuse(tags)
    if not cls:
        return
    cat, land_type, ownership, floor = cls
    gkey = (cat, land_type, ownership, area_name(tags))
    groups.setdefault(gkey, [floor, []])[1].append(geom)


#: The range of a centre label's `label_z` (docs/public-lands-plan.md).
LABEL_Z_MIN = 4
LABEL_Z_MAX = 14

# Edge points are drawn from z12.5 only: the boundary-label layers start there
# on the web (style/layers/publiclands.js) and on the phone, whose
# map_style.json is generated from the same layer modules. In any tile below
# z12 they are weight with nothing on screen to show for it, and a lot of it: a
# ring is sampled every 3.6 km, so a big forest's edge points outnumber its
# other features many times over. So every edge point starts at z12, whatever
# its part's grade (`min_zoom` still carries that grade). The master's last
# zoom is z12, so its overzoomed tiles still have them.
_EDGE_MIN_ZOOM = 12


def _edge_zoom(grade: int) -> int:
    """The zoom an edge point is written at. Features are written at their
    grade, and the tiles carry a public-land feature FADE_LEAD zooms before it
    (tippecanoe_writer.overlay_min_zoom); this grade puts edge points in the
    tiles from _EDGE_MIN_ZOOM and no sooner."""
    return max(grade, _EDGE_MIN_ZOOM + tippecanoe_writer.FADE_LEAD.get("landuse", 0))


def _area_m2(poly: Polygon, lat: float) -> float:
    """`poly`'s area on the ground, near enough to rank names by."""
    return poly.area * 111320.0 * 111320.0 * max(math.cos(math.radians(lat)), 0.0)


def label_towns(groups: dict) -> list:
    """The basemap's towns the names in `groups` (collect_feature's) are ranked
    against: the ones around the named areas (landuse_labels.basemap_towns).
    None without a named area, and none without the planet basemap.

    The named areas' bounds are taken on each side of the antimeridian apart:
    one box around a region with parts on both (the Aleutians) would span the
    world, and every tile of the planet would be read for it.
    """
    geoms = [g for (_, _, _, name), (_, gs) in groups.items() if name for g in gs]
    if not geoms:
        return []
    b = shapely.bounds(shapely.get_parts(geoms))
    b = b[~np.isnan(b).any(axis=1)]
    # A part across the antimeridian (broken data: OSM splits there) spans the
    # world in lon/lat; its name goes unblocked rather than read the planet.
    b = b[b[:, 2] - b[:, 0] <= 180.0]
    east = b[:, 0] + b[:, 2] >= 0.0
    boxes = [tuple(float(v) for v in (s[:, 0].min(), s[:, 1].min(), s[:, 2].max(), s[:, 3].max()))
             for s in (b[~east], b[east]) if len(s)]
    return landuse_labels.basemap_towns(boxes, min_zoom=LABEL_Z_MIN)



# ── Where a name is printed ──────────────────────────────────────────────────
# A name used to sit at the area's representative point: inside it, but often
# by a hair, and on a ring-shaped or forked forest at the edge of a hole or a
# fork. Each name is now at the part's pole of inaccessibility, the point
# farthest from every edge, so the text has as much of the area around it as
# the shape allows: a name moves to where it fits rather than being dropped.
#
# A big forest's one name is off screen once you zoom in on the rest of it, so
# the build adds more, at points baked in like the first (every install that
# builds the same parcels prints them in the same places, and none moves as you
# zoom). Zoom by zoom from the name's own label_z, each new point is the one
# farthest from every name already placed, taken while that distance is at
# least LABEL_SPACING_PX on screen. So the names of one area are always at
# least that far apart, and zooming in only adds names between the ones
# already showing. The distance is measured halfway through the name's fade:
# the style fades a name in over the zoom before its label_z, and measured at
# label_z two names would be half the spacing apart as they appeared. Drawn
# whole, they are then √2 × the spacing apart (about 2260 px), more than the
# diagonal of a 1920 × 1080 map. A point is a candidate only from the zoom at which
# it lies LABEL_CLEAR_PX inside its part, so a name is never printed across an
# edge just because a far corner of the area was empty.
#
# An added name also keeps LABEL_APART_PX from every other area's names
# showing at its zoom: a forest's ground takes in the wilderness inside it,
# and its names were printed against the wilderness's. The smaller areas place
# theirs first (a wilderness before the forest around it), so the forest's
# move aside. The added names are not ranked against towns the way the first
# one is: by their zooms town names are sparse, and ranking would cost more
# build time than the clutter it would save.

#: How far apart one area's names stay on screen, from halfway through their
#: fade-in: about one desktop screen, so a desktop never shows two at once (a
#: phone, being smaller, may show none until it zooms further).
LABEL_SPACING_PX = 1600
#: How far inside its part a name must be, on screen, before it is printed.
#: About half a typical name's width.
LABEL_CLEAR_PX = 60
#: How far an added name keeps from other areas' names on screen: a long name
#: in two lines is about 230 px wide.
LABEL_APART_PX = 300
_TILE_PX = 512
# The candidate lattice: a third of the spacing at the last label zoom, aligned
# to the world (not to the area), so the same area gives the same points
# whichever other parcels an install has. A huge area gets a coarser lattice,
# doubled until it has at most _MAX_CANDIDATES points.
_LATTICE_PER_SPACING = 3
_MAX_CANDIDATES = 20000


def _spacing(z: int) -> float:
    """How far apart names due at `z` stay, on the Web Mercator world square
    (0–1): LABEL_SPACING_PX halfway through their fade, half a zoom before."""
    return LABEL_SPACING_PX / (_TILE_PX * 2.0 ** (z - 0.5))


def _to_world(geom):
    """`geom` on the Web Mercator world square: distances there are screen
    distances at every latitude, which degrees are not."""
    def fn(c):
        lat = np.radians(np.clip(c[:, 1], -85.0, 85.0))
        return np.column_stack(((c[:, 0] + 180.0) / 360.0,
                                0.5 - np.log(np.tan(np.pi / 4 + lat / 2)) / (2 * np.pi)))
    return shapely.transform(geom, fn)


def _from_world(x: float, y: float) -> Point:
    return Point(x * 360.0 - 180.0, math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y)))))


def _label_anchor(part: Polygon) -> Point:
    """Where `part`'s name is printed: its pole of inaccessibility, found on the
    world square so it is the most room on screen rather than in degrees."""
    w = _to_world(part)
    try:
        pt = polylabel(w, tolerance=max(math.sqrt(w.area) / 100.0, 1e-9))
    except Exception:
        pt = w.representative_point()
    if pt.is_empty or not w.contains(pt):
        pt = w.representative_point()
    return _from_world(pt.x, pt.y)


def _clear_zoom(clear: np.ndarray) -> np.ndarray:
    """The first zoom at which `clear` (world units) is LABEL_CLEAR_PX on screen."""
    with np.errstate(divide="ignore"):
        return np.ceil(np.log2(LABEL_CLEAR_PX / (_TILE_PX * np.maximum(clear, 1e-15))))


def _more_label_points(polys: list[Polygon], grades: list[int], first: Point,
                       first_z: int, others=None) -> list[tuple[Point, int, int]]:
    """The area's names after the first (at `first`, shown from `first_z`), as
    (point, part index, zoom) — see "Where a name is printed" above. `others()`
    gives the other areas' names, rows of (world x, world y, label_z); it is
    asked only for an area with room for more names, which few are."""
    least_clear = LABEL_CLEAR_PX / (_TILE_PX * 2.0 ** LABEL_Z_MAX)
    worlds = [_to_world(p) for p in polys]
    usable = [k for k, w in enumerate(worlds)
              if grades[k] <= LABEL_Z_MAX
              and min(w.bounds[2] - w.bounds[0], w.bounds[3] - w.bounds[1]) > 2 * least_clear]
    if not usable:
        return []
    step = _spacing(LABEL_Z_MAX) / _LATTICE_PER_SPACING
    box_area = sum((worlds[k].bounds[2] - worlds[k].bounds[0]) * (worlds[k].bounds[3] - worlds[k].bounds[1])
                   for k in usable)
    while box_area / (step * step) > _MAX_CANDIDATES:
        step *= 2
    xs, ys, zs, owner = [], [], [], []
    for k in usable:
        w = worlds[k]
        x0, y0, x1, y1 = w.bounds
        gx = np.arange(math.ceil(x0 / step), math.floor(x1 / step) + 1) * step
        gy = np.arange(math.ceil(y0 / step), math.floor(y1 / step) + 1) * step
        if not len(gx) or not len(gy):
            continue
        mx, my = (a.ravel() for a in np.meshgrid(gx, gy))
        shapely.prepare(w)
        inside = shapely.contains_xy(w, mx, my)
        if not inside.any():
            continue
        mx, my = mx[inside], my[inside]
        rings = [w.exterior, *w.interiors]
        segs = np.concatenate([np.stack([np.asarray(r.coords)[:-1], np.asarray(r.coords)[1:]], axis=1)
                               for r in rings])
        tree = shapely.STRtree(shapely.linestrings(segs))
        _, clear = tree.query_nearest(shapely.points(mx, my), return_distance=True, all_matches=False)
        xs.append(mx)
        ys.append(my)
        zs.append(np.maximum(_clear_zoom(clear), grades[k]))
        owner.append(np.full(len(mx), k))
    if not xs:
        return []
    x, y, cz, own = (np.concatenate(a) for a in (xs, ys, zs, owner))
    # The zooms each candidate is too close to another area's name at, as bits:
    # a name showing from oz blocks out to LABEL_APART_PX, which on the world
    # square shrinks by half with each zoom, so up to the first zoom it is
    # that far away on screen.
    blocked = np.zeros(len(x), dtype=np.int64)
    others = others() if others is not None else None
    if others is not None and len(others):
        reach = LABEL_APART_PX / (_TILE_PX * 2.0 ** first_z)
        x0, x1, y0, y1 = x.min() - reach, x.max() + reach, y.min() - reach, y.max() + reach
        near = others[(others[:, 0] >= x0) & (others[:, 0] <= x1) & (others[:, 1] >= y0) & (others[:, 1] <= y1)]
        for ox, oy, oz in near:
            d = np.maximum(np.hypot(x - ox, y - oy), 1e-15)
            free = np.clip(np.ceil(np.log2(LABEL_APART_PX / (_TILE_PX * d))), 0, LABEL_Z_MAX + 1).astype(np.int64)
            blocked |= ((np.int64(1) << free) - 1) & ~((np.int64(1) << int(oz)) - 1)
    fw = _to_world(first)
    nearest = np.hypot(x - fw.x, y - fw.y)
    out = []
    for z in range(first_z, LABEL_Z_MAX + 1):
        room = np.where((cz <= z) & ((blocked >> z) & 1 == 0), nearest, -1.0)
        s = _spacing(z)
        while True:
            i = int(room.argmax())
            if room[i] < s:
                break
            out.append((_from_world(float(x[i]), float(y[i])), int(own[i]), z))
            d = np.hypot(x - x[i], y - y[i])
            np.minimum(nearest, d, out=nearest)
            np.minimum(room, d, out=room)
    return out


def dissolve_groups(groups: dict, towns=()) -> list[tuple]:
    """Dissolve grouped public-land geometries → `(geom, props, min_zoom)` features
    (+ one center-label point per named area, + precomputed boundary-label points
    along each ring — see below). `groups` is collect_feature's.

    Same-area parcels are DISSOLVED: OSM splits a managed area (a National
    Forest, a wilderness) into many polygons that would each get their own
    outline + label; grouping by (cat, land_type, ownership, name) and
    unioning yields one area — one outline, one label.

    Grades are given per connected part, after the dissolve: a National Forest's
    main block reads at overview while a scrap of it far off comes in with the
    other small parcels, instead of every scrap taking the whole forest's zoom.
    An area's parts of one grade stay one feature, so the feature count grows by
    the grades an area spans, not by its parts.

    `towns` (landuse_labels.Town; label_towns reads them) are the place names
    the centre labels are ranked against. Call this once per build, with all of
    its groups: the names are ranked against each other here, so a build
    dissolved in batches would rank each batch as if the others were not there.
    """
    entries: list[dict] = []
    for (cat, land_type, ownership, name), (floor, geoms) in groups.items():
        try:
            merged = geoms[0] if len(geoms) == 1 else unary_union(geoms)
        except Exception:
            logger.warning("Landuse union failed for %r (%d parts) — keeping unmerged",
                           name, len(geoms))
            merged = None
        raw_parts = [g for g in ([merged] if merged is not None else geoms)
                     if g is not None and not g.is_empty]
        # Smooth raw OSM vertex noise (both for a cleaner drawn line and for
        # stable label tangents — see _SIMPLIFY_TOLERANCE_DEG above).
        polys: list[Polygon] = []
        for g in raw_parts:
            try:
                sg = g.simplify(_SIMPLIFY_TOLERANCE_DEG, preserve_topology=True)
            except Exception:
                sg = g
            polys.extend(_oriented(p) for p in _polygon_parts(sg))
        if not polys:
            continue
        # What every feature of the area carries. `name` only when there is
        # one: an empty name would stop the labels' fall-back to `land_type`.
        base = {"cat": cat, "land_type": land_type, "ownership": ownership}
        if name:
            base["name"] = name
        entries.append({"base": base, "cat": cat, "name": name, "polys": polys, "floor": floor,
                        "grades": [_area_min_zoom(p.area, floor) for p in polys],
                        "area": sum(p.area for p in polys),
                        # A union's parts are disjoint, so joining them adds no
                        # edge; the parts of a failed one may overlap.
                        "joinable": merged is not None})

    feats: list[tuple] = []
    labels: list[tuple] = []
    for e in entries:
        # Polygon fill/outline: one feature per grade — one clean wash + edge.
        by_grade: dict[int, list[Polygon]] = {}
        for poly, grade in zip(e["polys"], e["grades"]):
            by_grade.setdefault(grade, []).append(poly)
        for grade in sorted(by_grade):
            same = by_grade[grade]
            props = dict(e["base"], min_zoom=grade)
            if len(same) == 1 or not e["joinable"]:
                feats.extend((poly, dict(props), grade) for poly in same)
            else:
                feats.append((MultiPolygon(same), props, grade))
        # ONE ranked label point per NAMED area, anchored in its largest part —
        # so a multi-part area (scattered BLM / national-forest parcels) gets a
        # single label instead of one per part at the zooms it shows from; more
        # are added only further in, a screen apart (_more_label_points). Unnamed areas get the wash but no label
        # (the colour carries the meaning; the click panel still reports the type).
        # The label takes the grade of the part it sits in, which is drawn then.
        # It sits at the part's pole of inaccessibility (_label_anchor).
        if e["name"]:
            i = max(range(len(e["polys"])), key=lambda k: e["polys"][k].area)
            anchor, grade = e["polys"][i], e["grades"][i]
            pt = _label_anchor(anchor)
            if not pt.is_empty:
                labels.append((pt, dict(e["base"], min_zoom=grade, label=1),
                               landuse_labels.LabelCandidate(
                                   pt.x, pt.y, _area_m2(anchor, pt.y), e["cat"], grade), e))
    # Every name of the build ranked at once, against each other and the towns
    # (landuse_labels): one candidate per label, made from the part it sits in
    # (its ground area, and its grade, below which the name never shows). The
    # point is written at its label_z, where the name is drawn whole; the tiles
    # carry it a zoom before, where it fades in (tippecanoe_writer.FADE_LEAD).
    zooms = landuse_labels.rank_label_zooms(
        [c for _, _, c, _ in labels], list(towns), min_zoom=LABEL_Z_MIN, max_zoom=LABEL_Z_MAX)
    for (pt, props, _, e), label_z in zip(labels, zooms):
        props["label_z"] = label_z
        feats.append((pt, props, label_z))
    # The same names again across big areas, for when the first is off screen
    # ("Where a name is printed" above): smaller areas first, each kept apart
    # from every name placed before it.
    firsts = _to_world(shapely.points([(pt.x, pt.y) for pt, _, _, _ in labels])) if labels else []
    placed = [np.array([(w.x, w.y, z, i) for i, (w, z) in enumerate(zip(firsts, zooms))]).reshape(-1, 4)]
    order = sorted(range(len(labels)), key=lambda i: (
        labels[i][3]["area"], labels[i][3]["name"], labels[i][3]["cat"], labels[i][0].x, labels[i][0].y))
    for i in order:
        pt, _, _, e = labels[i]

        def others(i=i):
            every = np.concatenate(placed)
            return every[every[:, 3] != i, :3]
        added = _more_label_points(e["polys"], e["grades"], pt, zooms[i], others)
        for more, k, z in added:
            feats.append((more, dict(e["base"], min_zoom=e["grades"][k], label=1, label_z=z), z))
        if added:
            placed.append(np.array([(w.x, w.y, z, i) for w, (_, _, z) in
                                    zip(_to_world(shapely.points([(m.x, m.y) for m, _, _ in added])), added)]))

    # Boundary-edge labels: precomputed (point, bearing, side) samples along
    # each area's own ring, baked exactly ON the line (see
    # _ring_tangent_samples/_bearing_for_text — perpendicular placement is a
    # constant-ems `text-offset` at render time, not baked into the point).
    # Cache the raw tangent samples per entry so the nested-area pass below
    # can reuse the identical points for the mirrored host label.
    #
    # NOT restricted to named entries: a huge share of borders sit between a
    # named area and an unnamed one of a different category (unnamed BLM/state
    # parcels are common), and only labelling the named side left most shared
    # borders one-sided. Unnamed entries still carry a meaningful `land_type`
    # (e.g. "BLM public land") from classify_landuse, and the frontend's
    # text-field already falls back to it when `name` is absent — so every
    # entry gets edge samples, not just named ones. Each sample takes the grade
    # of the part whose ring it is on.
    tangents: list[list[tuple]] = []
    for e in entries:
        samples = []
        for poly, grade in zip(e["polys"], e["grades"]):
            samples.extend((x, y, ux, uy, grade)
                           for (x, y, ux, uy) in _ring_tangent_samples(poly.exterior))
        tangents.append(samples)
        for (x, y, ux, uy, grade) in samples:
            deg, flipped = _bearing_for_text(ux, uy)
            props = dict(e["base"], min_zoom=grade, edge_label=1, bearing=deg,
                         side=_label_side(flipped, host=False))
            feats.append((Point(x, y), props, _edge_zoom(grade)))

    # Nested areas (a Wilderness fully inside its National Forest) don't share
    # a boundary with any OTHER feature by default — the wilderness's ring
    # sits entirely inside the forest's interior, not on the forest's own
    # outer ring, so only the wilderness's name would ever print there. Fix:
    # reuse the CHILD's own tangent samples verbatim (same points, same side
    # of the line) and tag them with the HOST's identity (`boundary_host`) —
    # the frontend's OUTWARD offset layer mirrors them to the other side.
    #
    # Matching is done PER SAMPLE POINT, not as a single whole-area containment
    # test — a child can straddle two hosts (e.g. Glacier Peak Wilderness is
    # split between two National Forests, so no single host's
    # polygon covers even 90% of it) and an all-or-nothing test would silently
    # drop the host label for the whole area. Each sample's host is the
    # smallest area larger than the child that has a part within reach of it —
    # different stretches of the same child ring can legitimately pick
    # different hosts. The reach is a few simplify-tolerances of slack so
    # boundary-coincident points (the child and host were simplified
    # INDEPENDENTLY, so a shared edge can miss exact containment by a hair)
    # still register as "inside".
    #
    # One indexed query over every sample, each part prepared once: the
    # master holds every area's public lands, and testing each child against every
    # larger area's parts in turn grows with the square of their number.
    _BBOX_SLACK = _SIMPLIFY_TOLERANCE_DEG * 5
    owner: list[tuple[int, int]] = []
    xs: list[float] = []
    ys: list[float] = []
    for ci, samples in enumerate(tangents):
        if entries[ci]["area"] <= 0:
            continue
        for k, s in enumerate(samples):
            owner.append((ci, k))
            xs.append(s[0])
            ys.append(s[1])
    if owner:
        part_entry = [ei for ei, e in enumerate(entries) for _ in e["polys"]]
        tree = shapely.STRtree(shapely.points(xs, ys))
        part_idx, sample_idx = tree.query([p for e in entries for p in e["polys"]],
                                          predicate="dwithin", distance=_BBOX_SLACK)
        best: dict[int, int] = {}
        for pi, si in zip(part_idx.tolist(), sample_idx.tolist()):
            hi, ci = part_entry[pi], owner[si][0]
            if hi == ci or entries[hi]["area"] <= entries[ci]["area"]:
                continue
            b = best.get(si)
            # Ties go to the earlier area, as they always have.
            if b is None or (entries[hi]["area"], hi) < (entries[b]["area"], b):
                best[si] = hi
        # Written child by child, each child's hosts in the order its ring
        # meets them.
        by_child: dict[int, dict[int, list[int]]] = {}
        for si in sorted(best):
            ci, k = owner[si]
            by_child.setdefault(ci, {}).setdefault(best[si], []).append(k)
        for ci, hosts in by_child.items():
            for hi, ks in hosts.items():
                for k in ks:
                    x, y, ux, uy, grade = tangents[ci][k]
                    deg, flipped = _bearing_for_text(ux, uy)
                    hp = dict(entries[hi]["base"], min_zoom=grade, edge_label=1,
                              boundary_host=1, bearing=deg,
                              side=_label_side(flipped, host=True))
                    feats.append((Point(x, y), hp, _edge_zoom(grade)))

    feats.extend(_boundary_lines(entries))
    feats.extend(_seam_lines(entries))
    return feats


def _boundary_lines(entries: list[dict]) -> list[tuple]:
    """The lines the map draws as public-land edges: where one kind of land
    ends, and nowhere else.

    The polygons' own outlines were drawn once, and every seam showed: two
    national forests side by side, an area split by its mappers, every
    private inholding cut out of a forest. Zoomed out, those seams were most
    of the ink on the map and none of it said anything. So each category's
    areas are unioned and only the union's rings are drawn: a line means the
    land changes there (forest to private, forest to park), and a wilderness
    inside a forest keeps its own line, being another category. Where two
    differently named areas of one category meet, _seam_lines draws the
    border back, softer.

    An outer ring takes its part's grade; a hole (an inholding) the grade of
    its own area, so a forest's edge stops being lace at the zooms where the
    holes are a few pixels across. Lines of one category and grade are one
    feature. A category whose union fails keeps its areas' own rings."""
    by_cat: dict[str, list[Polygon]] = {}
    floors: dict[str, int] = {}
    for e in entries:
        by_cat.setdefault(e["cat"], []).extend(e["polys"])
        floors[e["cat"]] = min(floors.get(e["cat"], e["floor"]), e["floor"])
    out: list[tuple] = []
    for cat, polys in by_cat.items():
        floor = floors[cat]
        try:
            parts = _polygon_parts(unary_union(polys))
        except Exception:
            logger.warning("Landuse edge union failed for %s (%d parts) — drawing each area's own", cat, len(polys))
            parts = polys
        by_grade: dict[int, list[LineString]] = {}
        for part in parts:
            grade = _area_min_zoom(part.area, floor)
            by_grade.setdefault(grade, []).append(LineString(part.exterior.coords))
            for hole in part.interiors:
                hg = max(grade, _area_min_zoom(Polygon(hole).area, floor))
                by_grade.setdefault(hg, []).append(LineString(hole.coords))
        for grade, lines in sorted(by_grade.items()):
            geom = lines[0] if len(lines) == 1 else MultiLineString(lines)
            out.append((geom, {"cat": cat, "edge": 1, "min_zoom": grade}, grade))
    return out


#: How near two neighbours' edges lie along the border they share. Each area
#: is simplified on its own (_SIMPLIFY_TOLERANCE_DEG), so one border comes out
#: as two lines up to about twice that apart.
_SEAM_NEAR_DEG = 2 * _SIMPLIFY_TOLERANCE_DEG


def _seam_lines(entries: list[dict]) -> list[tuple]:
    """Where two areas of one category meet: the border _boundary_lines
    leaves out, drawn as a soft line of its own (`seam`).

    _boundary_lines draws only where a category ends, so two wildernesses
    side by side read as one, their names printed either side of a border
    that was not there. A seam is drawn between two areas whose names
    differ, at least one of them named; the parts mappers split one area
    into are a single area already (grouped by name in dissolve_groups),
    and two unnamed parcels have no border worth showing.

    One line per pair, along the first area's edge where it lies within
    _SEAM_NEAR_DEG of the second, and along the second's where it does not
    come near the first's: so a shared border is drawn once, and an area
    lying inside another, whose edge the outer one never comes near, is
    still ringed. It shows from the zoom both areas are drawn at."""
    from shapely import STRtree
    from shapely.ops import linemerge

    by_cat: dict[str, list[tuple[dict, Polygon, int]]] = {}
    for e in entries:
        for poly, grade in zip(e["polys"], e["grades"]):
            by_cat.setdefault(e["cat"], []).append((e, poly, grade))
    out: list[tuple] = []
    for cat, items in by_cat.items():
        tree = STRtree([p for _, p, _ in items])
        by_grade: dict[int, list[LineString]] = {}
        for a, (ea, pa, ga) in enumerate(items):
            near_a = None
            for b in tree.query(pa, predicate="dwithin", distance=_SEAM_NEAR_DEG):
                eb, pb, gb = items[int(b)]
                if b <= a or ea is eb or ea["name"] == eb["name"] or not (ea["name"] or eb["name"]):
                    continue
                if near_a is None:
                    near_a = pa.buffer(_SEAM_NEAR_DEG)
                try:
                    along_a = pa.boundary.intersection(pb.buffer(_SEAM_NEAR_DEG))
                    along_b = pb.boundary.intersection(near_a).difference(
                        along_a.buffer(2 * _SEAM_NEAR_DEG))
                except Exception:
                    logger.warning("Seam between %r and %r failed — left undrawn", ea["name"], eb["name"])
                    continue
                for g in (along_a, along_b):
                    by_grade.setdefault(max(ga, gb), []).extend(
                        line for line in getattr(g, "geoms", [g])
                        if isinstance(line, LineString) and line.length > _SEAM_NEAR_DEG)
        for grade, lines in sorted(by_grade.items()):
            if lines:
                out.append((linemerge(lines), {"cat": cat, "edge": 1, "seam": 1, "min_zoom": grade}, grade))
    return out


def build_landuse_features(source) -> list[tuple]:
    """The `landuse` layer's features, `(geom, props, min_zoom)`, from `source`:
    (geometry, tags) pairs, the geometry GeoJSON or shapely. Gate, classify,
    dissolve, grade and label in one call, over whole parcels: the master's
    build (services.publiclands_master) runs it once over the union of every
    area's parcels, so the names are ranked against each other across areas.

    The names are ranked against the basemap's towns around them (label_towns).
    """
    groups: dict = {}
    for geometry, tags in source:
        # The gate first: parsing the geometry is most of the work.
        if not _is_landuse_area(tags):
            continue
        try:
            geom = geometry if isinstance(geometry, BaseGeometry) else shape(geometry)
        except Exception:
            continue
        # A node or a line can carry the same tags; it has no area to draw.
        if not isinstance(geom, (Polygon, MultiPolygon)) or geom.is_empty:
            continue
        collect_feature(tags, geom, groups)
    return dissolve_groups(groups, label_towns(groups))


def region_parcels(bbox: tuple[float, float, float, float]):
    """`(parcel id, geometry, tags)` for each public-land parcel over a bbox —
    the LEGACY Overpass / region_elements path's parcels (the streaming build
    reads them from its osmium export instead). Whole, as fetched: an element
    reaching past the box is returned complete."""
    seen: set = set()
    for el in fetch_landuse_chunked(bbox):
        etype, eid = el.get("type"), el.get("id")
        if etype not in ("way", "relation") or eid is None or (etype, eid) in seen:
            continue
        seen.add((etype, eid))
        tags = el.get("tags") or {}
        if not is_public_land(tags):
            continue
        geom = _way_polygon(el.get("geometry")) if etype == "way" else _relation_geometry(el)
        if geom is not None and not geom.is_empty:
            yield f"{etype[0]}{eid}", geom, tags
