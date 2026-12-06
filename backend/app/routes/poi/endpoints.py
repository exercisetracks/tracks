# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""POI HTTP endpoints: text search, map-feature lookup, offline export, reindex.

  GET  /maps/poi/search           a place, a category, a coordinate or a corner
  GET  /maps/poi/features         POIs visible in a bbox/zoom → GeoJSON (icons)
  GET  /maps/poi/offline          every POI in a bbox, compact → the phone
  POST /maps/poi/reindex          kick off a background POI reindex
  POST /maps/poi/streets/reindex  rebuild every area's street corners (or one extract's)

Every path is static (no dynamic ``/{...}`` segments), so registration order is
not load-bearing here.

SECURITY: every SQL value is passed as a *bound* parameter (``:q``, ``:tsq``,
``:eq``, ``:kinds``, bbox floats, …). Search tokens are regex-stripped to
``[a-z0-9]`` in search_query and street_tokens, and the only text built into a
statement by interpolation is a fixed fragment — the distance expression and
the ORDER BY clause, both module constants chosen from a closed set, never user
input. Do not introduce string interpolation of user data into SQL.
"""

from __future__ import annotations

import logging
import math

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import bindparam, text

from app.auth import require_admin
from app.database import SessionLocal

from .categories import match_category, vocabulary
from .context import add_context
from .labels import ICON_ZOOM_LEAD, _SUPPRESS_CATEGORY, _kind_label
from .addresses import find_address
from .query_shapes import (
    parse_coordinates, split_address, split_intersection, split_near, strip_self_reference,
)
from .name_search import name_search_rows
from .places import resolve_place, says
from .search_query import _JUNK_KINDS
from .streets import find_intersections

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/maps/poi", tags=["maps"])


def _parse_bbox(bbox: str | None) -> tuple[float, float, float, float] | None:
    """"w,s,e,n" → floats, or None if it is missing or malformed."""
    if not bbox:
        return None
    try:
        parts = [float(x) for x in bbox.split(",")]
    except (ValueError, TypeError):
        return None
    if len(parts) != 4:
        return None
    return parts[0], parts[1], parts[2], parts[3]


def _anchor_from_bbox(bbox: tuple[float, float, float, float] | None):
    """Where the user is looking: the viewport centre, and how big it is.

    The span matters as much as the centre. It is the scale that tells
    proximity what "near" means here — a continent-wide view should barely
    prefer the middle, a street-level one should prefer it strongly — so the
    same decay works at every zoom without a table of thresholds.
    """
    if bbox is None:
        return None
    w, s, e, n = bbox
    span = max(abs(e - w), abs(n - s), 0.01)
    return ((s + n) / 2.0, (w + e) / 2.0, span)


def _proximity_params(anchor) -> dict:
    """Bound parameters for the distance terms. Neutral when there is no anchor."""
    if anchor is None:
        # A scale of 0 switches the SQL's proximity factor off entirely.
        return {"clat": 0.0, "clng": 0.0, "coslat2": 1.0, "prox_scale": 0.0}
    clat, clng, span = anchor
    return {
        "clat": clat,
        "clng": clng,
        # A degree of longitude shrinks with latitude; without this, "nearest"
        # is wrong by a factor of two at 60°N.
        "coslat2": max(0.05, math.cos(math.radians(clat)) ** 2),
        # Squared, because the distance term is squared degrees — kept that way
        # to avoid a sqrt per row for a number only used for ordering.
        "prox_scale": (span * 0.75) ** 2,
    }


# Squared distance from the anchor, in degrees, longitude-corrected.
_D2 = ("((lat - :clat) * (lat - :clat) + "
       "(lng - :clng) * (lng - :clng) * :coslat2)")

# Continuous distance decay, replacing a three-step in-viewport/near/far
# multiplier. The steps were visible as a cliff: two equally good matches either
# side of the viewport edge ranked 2.0 against 1.2, so panning a few pixels
# reordered the list. This runs from about 2.0 on top of the anchor down to 0.6
# far away, smoothly, and collapses to 1.0 when there is no anchor at all.
_PROXIMITY = (
    f"CASE WHEN :prox_scale = 0 THEN 1.0 "
    f"ELSE 0.6 + 1.4 / (1.0 + {_D2} / :prox_scale) END"
)


@router.get("/search")
def search_poi(
    q: str = Query(..., min_length=1, max_length=200),
    limit: int = Query(10, ge=1, le=50),
    bbox: str | None = Query(None, description="Viewport bounds: w,s,e,n — biases results toward visible area"),
    in_view: bool = Query(False, description="A category query answers with everything of that kind inside bbox"),
):
    """Search for a place, a kind of place, a coordinate or a street corner.

    Five shapes of question reach this one box, and answering all of them as
    "find a place whose name looks like this" is what makes a search feel dumb:

      39.75,-150.22     a position → a pin, no lookup at all
      123 Maple St      an address → the house, an estimate, or the street
      Maple and Cedar   a street corner → where those two actually cross
      coffee            a category → cafes, nearest first
      coffee near Fairview  a category somewhere else → cafes near that place
      cafes in LA       likewise, the place a town or state however written
      Granite Peak      a name → the existing full-text/fuzzy search

    They are tried in that order, cheapest and most specific first, and each
    falls through to the next when it does not apply. Anything unrecognised is
    a name search, which is what this endpoint always did.
    """
    db = SessionLocal()
    try:
        raw = q.strip()
        box = _parse_bbox(bbox)
        anchor = _anchor_from_bbox(box)

        # 1. A pasted coordinate is not a lookup; it is already an answer.
        position = parse_coordinates(raw)
        if position:
            return _collection([_pin_feature(*position)])

        # 2. An address, if that street is in a downloaded area: the house,
        #    an estimate of where it is, or else the street itself.
        address = split_address(raw)
        if address:
            number, street, locality = address
            where, moved = anchor, None
            if locality:
                # The postcode says nothing the town does not.
                town = " ".join(w for w in locality.replace(",", " ").split() if not w.isdigit())
                moved = _resolve_place(db, town, anchor) if town else None
                where = moved.anchor if moved else anchor
            found = find_address(db, number, street, locality, where, limit, town=moved)
            if found:
                return _collection(found)

        # 3. A street corner, if two named streets really do meet there.
        corner = split_intersection(raw)
        if corner:
            found = _intersection_search(db, corner[0], corner[1], anchor, limit)
            if found:
                return _collection(add_context(db, found))

        # 4. "<something> near <somewhere>" — resolve the somewhere, then let
        #    the rest of the query run against that place instead of the map.
        subject = strip_self_reference(raw)
        near = split_near(raw)
        place = None
        if near:
            head, tail = near
            if not match_category(head):
                # A name with "in" or "at" in it — "Hole in the Wall", "Inn
                # at the Lake" — is a name, when one says it word for word.
                whole = [f for f in _name_search(db, raw, anchor, limit) if says(f["text"], raw)]
                if whole:
                    return _collection(add_context(db, whole))
            place = _resolve_place(db, tail, anchor)
            if place is not None:
                anchor = place.anchor
            # The subject narrows either way. If the place could not be
            # resolved — a typo, or somewhere this gazetteer has never heard of
            # — "coffee near Zzyzx" is still a request for coffee, and
            # answering it around the map beats answering it with nothing.
            subject = head

        # 5. A category: what the thing *is*, rather than what it is called.
        kinds = match_category(subject)
        if kinds and in_view and (place is not None or (box is not None and not near)):
            # "campgrounds" with the map open is a request to see them all on
            # it, as a map search would mark them — not the nearest ten; and
            # "campgrounds in Fairview" all of Fairview's, wherever the map is.
            found = _category_in_view(db, kinds, place.bounds if place else box)
            return _answer(found, place, category=subject)
        if kinds:
            found = _category_search(db, kinds, anchor, limit)
            # None of that kind indexed at all (no area downloaded here yet):
            # "cafe" may still be in a name, so the name search gets its turn
            # rather than an empty list.
            if found:
                return _answer(add_context(db, found), place, category=subject)
            if place is not None:
                # Cafes in a town that has none mapped: none, not a list of
                # names with "cafe" in them a state away.
                return _answer([], place, category=subject)

        # 6. A name. An address whose house could not be placed still names
        #    a street, which is a better answer than nothing.
        found = _name_search(db, subject or raw, anchor, limit)
        if not found and address:
            found = _name_search(db, address[1], anchor, limit)
        if not near and not any(says(f["text"], raw) for f in found):
            # "cafes fairview": a category and a town without the "in". Only
            # a town named exactly — "coffee creek" is a name — and only
            # when no name says what was typed: the name search's loosest
            # answer, names with two of the three words, is no reason to
            # read "cafes los angeles" as anything else.
            said = _category_then_place(db, raw, anchor, limit)
            if said is not None:
                return said
        return _answer(add_context(db, found), place)

    except Exception as exc:
        # The cause goes to the log, not the client: it can be a database
        # error carrying the SQL and schema behind this endpoint.
        logger.error("POI search failed: %s", exc, exc_info=True)
        raise HTTPException(500, "Search failed")
    finally:
        db.close()


def _name_search(db, query: str, anchor, limit: int) -> list[dict]:
    """A place by its name, misspelt, half typed or not (name_search)."""
    rows = name_search_rows(db, query, anchor, _proximity_params(anchor), _PROXIMITY)
    return _features_from(rows, limit)


# At most this many results sharing one name. A state can have dozens of Mill
# Creeks and Spring Creeks; a list of ten of them answers nothing, and the one
# the user meant is no likelier to be tenth than third.
_MAX_PER_NAME = 3


def _features_from(rows, limit: int, vary: bool = True) -> list[dict]:
    """Rows → Carmen GeoJSON, deduplicated and kept varied.

    `vary` caps how many share a name, so a list is not ten branches of one
    chain; a map of everything in view wants every branch, and turns it off.
    """
    features: list[dict] = []
    seen: set[tuple] = set()
    per_name: dict[str, int] = {}

    for row in rows:
        m = row._mapping
        name = m["name"] or ""
        kind = m["kind"]
        kind_detail = m["kind_detail"]
        lat, lng = m["lat"], m["lng"]

        dedup_key = (name.lower(), kind or "", round(lat, 3), round(lng, 3))
        if dedup_key in seen:
            continue
        seen.add(dedup_key)

        key = name.lower()
        if key and vary:
            if per_name.get(key, 0) >= _MAX_PER_NAME:
                continue
            per_name[key] = per_name.get(key, 0) + 1

        features.append(_feature(name, kind, kind_detail, lat, lng))
        if len(features) >= limit:
            break
    return features


def _feature(name: str, kind, kind_detail, lat: float, lng: float) -> dict:
    """One Carmen GeoJSON feature, labelled the way the geocoder expects."""
    category = _kind_label(kind, kind_detail)
    if kind_detail and kind_detail != kind:
        display_category = kind_detail.replace("_", " ").title()
    else:
        display_category = category

    # Suppress generic labels that add no information
    if display_category in _SUPPRESS_CATEGORY:
        display_category = ""

    # An unnamed feature is still worth returning when it was asked for by
    # category — "the nearest toilets" is a useful answer even though OSM never
    # gave that one a name. Falling back to the category label keeps it from
    # rendering as an empty row.
    shown = name or display_category or (kind or "").replace("_", " ").title()
    place_name = f"{shown}{f', {display_category}' if display_category and name else ''}"
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [lng, lat]},
        "id": f"poi.{shown}.{round(lat, 4)},{round(lng, 4)}",
        "place_name": place_name,
        "place_type": [kind or "poi"],
        "text": shown,
        "center": [lng, lat],
        "properties": {
            "name": shown,
            "place_name": place_name,
            "place_type": [kind or "poi"],
            "category": category,
            "kind": kind,
            "center": [lng, lat],
        },
    }


def _pin_feature(lat: float, lng: float) -> dict:
    """A pasted coordinate, handed straight back as a place."""
    shown = f"{lat:.5f}, {lng:.5f}"
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [lng, lat]},
        "id": f"coord.{lat:.5f},{lng:.5f}",
        "place_name": shown,
        "place_type": ["coordinate"],
        "text": shown,
        "center": [lng, lat],
        "properties": {
            "name": shown,
            "place_name": shown,
            "place_type": ["coordinate"],
            "category": "Coordinate",
            "kind": "coordinate",
            "center": [lng, lat],
        },
    }


def _collection(features: list[dict]) -> dict:
    return {"type": "FeatureCollection", "features": features}


def _category_search(db, kinds: tuple[str, ...], anchor, limit: int) -> list[dict]:
    """Everything of a given kind, nearest first.

    Ordered by distance alone when there is somewhere to measure from, because
    that is what the question means: "coffee" is a request for the closest one,
    not the most notable one. Without an anchor there is no nearest, so it falls
    back to importance and at least answers with the well-known ones.

    Matching is case-folded against both `kind` and `kind_detail` because the
    two importers disagree on spelling — GNIS "Summit" and OSM "peak" are the
    same question.
    """
    params = {"kinds": tuple(k.lower() for k in kinds), "limit": limit * 4}
    params.update(_proximity_params(anchor))

    order = f"{_D2} ASC" if anchor is not None else "COALESCE(min_zoom, 99) ASC"
    sql = f"""
        SELECT name, kind, kind_detail, lat, lng, source, min_zoom, ele_ft
        FROM poi_search
        WHERE (LOWER(kind) IN :kinds OR LOWER(kind_detail) IN :kinds)
        ORDER BY {order}
        LIMIT :limit
    """
    statement = text(sql).bindparams(bindparam("kinds", expanding=True))
    rows = db.execute(statement, params).fetchall()
    return _features_from(rows, limit)


# The most a category marks on the map at once: past this the markers are a
# carpet, and the client says to zoom in rather than drawing them all.
_IN_VIEW_CAP = 300


def _category_in_view(db, kinds: tuple[str, ...], box) -> list[dict]:
    """Everything of a kind inside the viewport, most notable first, capped.

    Importance (min_zoom) rather than distance: the whole view is the answer,
    and when it has to be cut, the well-known ones are the ones to keep.
    """
    w, s, e, n = box
    params = {"kinds": tuple(k.lower() for k in kinds), "w": w, "s": s, "e": e, "n": n,
              "limit": _IN_VIEW_CAP * 2}
    sql = """
        SELECT name, kind, kind_detail, lat, lng, source, min_zoom, ele_ft
        FROM poi_search
        WHERE (LOWER(kind) IN :kinds OR LOWER(kind_detail) IN :kinds)
          AND lng BETWEEN :w AND :e AND lat BETWEEN :s AND :n
        ORDER BY COALESCE(min_zoom, 99) ASC, name
        LIMIT :limit
    """
    statement = text(sql).bindparams(bindparam("kinds", expanding=True))
    return _features_from(db.execute(statement, params).fetchall(), _IN_VIEW_CAP, vary=False)


def _intersection_search(db, first: str, second: str, anchor, limit: int) -> list[dict]:
    """"Maple and Cedar" → the corners where those two streets actually meet.

    Returns an empty list when they never do, which is the common case for the
    many queries that merely *look* like a corner — "bed and breakfast" reaches
    here and costs one indexed array lookup before falling through to the
    ordinary name search.
    """
    rows = find_intersections(db, first, second, anchor, limit)
    features = []
    for row in rows:
        m = row._mapping
        names = list(m["names"])
        # "Maple Street & North Broadway" — the corner named the way a person
        # would say it, rather than as whichever street happened to be first.
        label = " & ".join(names[:3])
        lat, lng = m["lat"], m["lng"]
        features.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [lng, lat]},
            "id": f"junction.{m['id']}",
            "place_name": label,
            "place_type": ["intersection"],
            "text": label,
            "center": [lng, lat],
            "properties": {
                "name": label,
                "place_name": label,
                "place_type": ["intersection"],
                "category": "Intersection",
                "kind": "intersection",
                "streets": names,
                "center": [lng, lat],
            },
        })
    return features


def _resolve_place(db, typed: str, anchor, exact: bool = False):
    """Where "in <place>" points (places.resolve_place), with the name
    search for what is not a town named exactly: misspelt towns, and
    places that are not towns at all — "near mt hood" resolves the way
    typing "mt hood" would, typos and abbreviations included."""
    def near_search(q: str, towns: bool):
        return name_search_rows(db, q, anchor, _proximity_params(anchor), _PROXIMITY, towns=towns)[:5]
    return resolve_place(db, typed, anchor, near_search, exact=exact)


def _answer(features: list[dict], place, category: str | None = None) -> dict:
    """The response, kept to the place asked about when there was one.

    Results are ranked near the place, not limited to it, so a town with two
    cafes would otherwise list the next eight from the towns around; "in" a
    place means in it. The place goes back too, so a client can say where it
    looked ("No cafes in Fairview, ZZ").
    """
    if place is not None:
        features = [f for f in features if place.holds(f["center"][1], f["center"][0])]
    out = _collection(features)
    if category is not None:
        out["category"] = category
    if place is not None:
        out["place"] = {"name": place.name, "center": [place.lng, place.lat], "bbox": list(place.bounds)}
    return out


def _category_then_place(db, raw: str, anchor, limit: int):
    """"cafes fairview" read as "cafes in fairview", or None."""
    words = raw.split()
    for cut in range(len(words) - 1, 0, -1):
        kinds = match_category(" ".join(words[:cut]))
        if not kinds:
            continue
        place = _resolve_place(db, " ".join(words[cut:]), anchor, exact=True)
        if place is None:
            continue
        found = _category_search(db, kinds, place.anchor, limit)
        return _answer(add_context(db, found), place, category=" ".join(words[:cut]))
    return None


@router.get("/features")
def poi_features(
    bbox: str = Query(..., description="Viewport bounds: w,s,e,n"),
    zoom: int = Query(12, ge=0, le=20),
):
    """GeoJSON FeatureCollection of POIs visible at the given zoom and bbox.

    Used by MapLibre to render USGS-style icons on the map canvas. Feature
    count is capped by zoom level to avoid overwhelming the renderer.
    """
    try:
        parts = [float(x) for x in bbox.split(",")]
        if len(parts) != 4:
            raise ValueError
        w, s, e, n = parts
    except (ValueError, TypeError):
        raise HTTPException(400, "bbox must be four comma-separated floats: w,s,e,n")

    # Scale result cap with zoom — fewer at low zoom (overview), more at high zoom (detail)
    if zoom <= 5:
        limit = 80
    elif zoom <= 8:
        limit = 250
    elif zoom <= 11:
        limit = 450
    else:
        limit = 900

    db = SessionLocal()
    try:
        # Exclude place-label / administrative kinds — these are rendered by the
        # basemap's own label layers (or are boundary records), not POI icons.
        # Filtering here frees the result budget for genuine map features.
        zoom_cutoff = zoom + ICON_ZOOM_LEAD
        rows = db.execute(text("""
            SELECT name, kind, kind_detail, lat, lng, ele_ft, source, min_zoom
            FROM poi_search
            -- Containment against the point, not two independent ranges: a
            -- B-tree can only order on one of lat/lng, so `BETWEEN ... AND
            -- BETWEEN ...` scanned an entire latitude band and threw most of
            -- it away. `<@ box` is what idx_poi_search_geo indexes, and it
            -- carries min_zoom in the same tree. Inclusive on every edge, the
            -- same as BETWEEN was.
            WHERE point(lng, lat) <@ box(point(:w, :s), point(:e, :n))
              AND min_zoom <= :zoom_cutoff
              AND (kind IS NULL OR kind NOT IN (
                  'locality', 'neighbourhood', 'macrohood', 'microhood',
                  'administrative', 'country', 'region', 'county', 'borough', 'pseudo'
              ))
            ORDER BY min_zoom ASC
            LIMIT :limit
        """), {"s": s, "n": n, "w": w, "e": e, "zoom_cutoff": zoom_cutoff, "limit": limit}).fetchall()

        # Collapse large groupings of identical POIs (e.g. a line of a dozen
        # drinking_water nodes along an aqueduct, or every site in a campground)
        # into one representative per kind per grid cell. The cell shrinks with
        # zoom, so individual features separate back out as the user zooms in.
        # Named / more-important (lower min_zoom) features win the cell.
        cell = 24.0 / (2 ** max(zoom, 1))
        seen_cells: set = set()
        thinned = []
        for m in sorted((row._mapping for row in rows),
                        key=lambda m: (not (m["name"] or ""), m["min_zoom"] or 99)):
            key = (m["kind"], round(m["lat"] / cell), round(m["lng"] / cell))
            if key in seen_cells:
                continue
            seen_cells.add(key)
            thinned.append(m)

        features = [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [m["lng"], m["lat"]]},
                "properties": {
                    "name": m["name"],
                    "kind": m["kind"],
                    "kind_detail": m["kind_detail"],
                    "ele_ft": m["ele_ft"],
                    "source": m["source"],
                    "min_zoom": m["min_zoom"],
                },
            }
            for m in thinned
        ]

        return {"type": "FeatureCollection", "features": features}

    except Exception as exc:
        # The cause goes to the log, not the client: it can be a database
        # error carrying the SQL and schema behind this endpoint.
        logger.error("POI features failed: %s", exc, exc_info=True)
        raise HTTPException(500, "Features failed")
    finally:
        db.close()


# A phone with no signal cannot ask `/search` a live question, so it carries a
# copy of the answer for whatever ground it downloaded instead. Same 3° cap as
# `/maps/route/offline/manifest`: it bounds what one request holds in memory
# here (a dense 3° box is tens of thousands of rows). A larger area — a state
# — is asked for in pieces by the phone (OfflinePoiData.download), not by
# raising this.
_MAX_OFFLINE_BBOX_DEGREES = 3.0


@router.get("/offline")
def offline_poi(bbox: str = Query(..., description="w,s,e,n")):
    """Every POI in `bbox`, compact, for the phone's own offline search index.

    Unlike `/search` this carries no ranking and no viewport bias — there is no
    live database behind an offline query to widen a search against later, so
    the export has to be everything a phone might plausibly want to find, not
    just what today's map viewport would draw. `id` is `poi_search`'s own
    primary key, carried so the phone can de-duplicate a point that two
    overlapping region downloads both happen to cover.

    `detail` is `kind_detail`, only where it says more than `kind` (GNIS's
    "Summit" under "peak" does not; OSM's "pizza" under "restaurant" does):
    the category table matches either, and most rows would otherwise carry
    their kind twice. `categories` and `filler` are that table, so the phone
    reads "cafes" offline exactly as `/search` does online. `corners` are the
    street corners in the box, so "High St and Monroe Ave" is found offline,
    and `addresses` its house numbers, so "123 Maple Street" is. `pending`
    says an area under the box is still being indexed, so what is here is
    not yet everything.
    """
    try:
        parts = [float(x) for x in bbox.split(",")]
        if len(parts) != 4:
            raise ValueError
        w, s, e, n = parts
    except (ValueError, TypeError):
        raise HTTPException(400, "bbox must be four comma-separated floats: w,s,e,n")
    if (e - w) > _MAX_OFFLINE_BBOX_DEGREES or (n - s) > _MAX_OFFLINE_BBOX_DEGREES:
        raise HTTPException(
            400, f"Area too large for offline POI data (max {_MAX_OFFLINE_BBOX_DEGREES}° per side)"
        )

    db = SessionLocal()
    try:
        # Same exclusions as /features: administrative and place-label rows are
        # basemap furniture, not something a person searches an app for. The
        # blank-name filter has no equivalent there — /search never surfaces
        # one anyway, because an empty string cannot ILIKE-match a query — but
        # here it is exported unless excluded explicitly, and a point nothing
        # can ever type their way to is only ever bandwidth.
        rows = db.execute(
            text("""
                SELECT id, name, kind, kind_detail, lat, lng
                FROM poi_search
                WHERE point(lng, lat) <@ box(point(:w, :s), point(:e, :n))
                  AND name IS NOT NULL AND name != ''
                  AND (kind_detail IS NULL OR kind_detail NOT IN :junk)
                  AND (kind IS NULL OR kind NOT IN (
                      'locality', 'neighbourhood', 'macrohood', 'microhood',
                      'administrative', 'country', 'region', 'county', 'borough', 'pseudo'
                  ))
            """).bindparams(bindparam("junk", expanding=True)),
            {"s": s, "n": n, "w": w, "e": e, "junk": _JUNK_KINDS},
        ).fetchall()

        points = []
        for m in (row._mapping for row in rows):
            point = {"id": m["id"], "name": m["name"], "kind": m["kind"], "lat": m["lat"], "lng": m["lng"]}
            detail = m["kind_detail"]
            if detail and detail.lower() != (m["kind"] or "").lower():
                point["detail"] = detail
            points.append(point)
        # Street corners (street_junctions), for "Maple and Broadway" with no
        # signal. Kept apart from the points: a town holds far more corners
        # than places, and the phone reads them only for a query that names
        # two streets. Names only; the phone tokenises them itself.
        corners = [
            {"id": r.id, "lat": round(r.lat, 6), "lng": round(r.lng, 6), "names": list(r.names)}
            for r in db.execute(text(
                "SELECT id, lat, lng, names FROM street_junctions "
                "WHERE lng BETWEEN :w AND :e AND lat BETWEEN :s AND :n"),
                {"s": s, "n": n, "w": w, "e": e})
        ]
        # House numbers, for "123 Maple Street" with no signal. Short keys:
        # a town has tens of thousands, and the phone keeps them as sent.
        addresses = [
            {"id": r.id, "n": r.number, "s": r.street, "c": r.city,
             "lat": round(r.lat, 6), "lng": round(r.lng, 6)}
            for r in db.execute(text(
                "SELECT id, number, street, city, lat, lng FROM street_addresses "
                "WHERE lng BETWEEN :w AND :e AND lat BETWEEN :s AND :n"),
                {"s": s, "n": n, "w": w, "e": e})
        ]
        return {"points": points, "corners": corners, "addresses": addresses,
                "pending": _indexes_pending((w, s, e, n)), **vocabulary()}
    except Exception as exc:
        # The cause goes to the log, not the client: it can be a database
        # error carrying the SQL and schema behind this endpoint.
        logger.error("offline POI export failed: %s", exc, exc_info=True)
        raise HTTPException(500, "Export failed")
    finally:
        db.close()


# The Census Bureau's blocks go to the phone a page at a time, not with the
# rest of `/offline`: one area can hold hundreds of thousands, which neither
# this server nor the phone should hold at once (the phone keeps them in a
# database of their own, OfflineRanges). A page is the next rows after the
# last id sent, so each request costs the same however far in it is.
_RANGES_PAGE = 20_000


@router.get("/offline/ranges")
def offline_ranges(bbox: str = Query(..., description="w,s,e,n"),
                   after: int = Query(0, ge=0, description="the last id of the page before")):
    """The address ranges in `bbox`, for the phone's offline address search:
    each block's street, the numbers on either side ("lf"/"lt" left, "rf"/"rt"
    right, the first at the line's first point) with their parity ("lp",
    "rp": O, E or B), the block as an encoded polyline ("l") and its middle.
    A side with no numbers is left out. `next` is the id to ask `after` for
    the next page, null on the last; the same 3° cap as `/offline`, whose
    `pending` also says when an area's ranges are still being fetched.
    """
    try:
        parts = [float(x) for x in bbox.split(",")]
        if len(parts) != 4:
            raise ValueError
        w, s, e, n = parts
    except (ValueError, TypeError):
        raise HTTPException(400, "bbox must be four comma-separated floats: w,s,e,n")
    if (e - w) > _MAX_OFFLINE_BBOX_DEGREES or (n - s) > _MAX_OFFLINE_BBOX_DEGREES:
        raise HTTPException(
            400, f"Area too large for offline POI data (max {_MAX_OFFLINE_BBOX_DEGREES}° per side)"
        )

    db = SessionLocal()
    try:
        rows = db.execute(text("""
            SELECT id, street, left_from, left_to, left_parity, right_from, right_to, right_parity,
                   line, lat, lng
            FROM address_ranges
            WHERE id > :after AND lng BETWEEN :w AND :e AND lat BETWEEN :s AND :n
            ORDER BY id
            LIMIT :page
        """), {"after": after, "w": w, "s": s, "e": e, "n": n, "page": _RANGES_PAGE}).fetchall()
        ranges = []
        for r in rows:
            block = {"id": r.id, "s": r.street, "l": r.line, "lat": r.lat, "lng": r.lng}
            for side, first, last, parity in (("l", r.left_from, r.left_to, r.left_parity),
                                              ("r", r.right_from, r.right_to, r.right_parity)):
                if first is not None and last is not None:
                    block[f"{side}f"], block[f"{side}t"] = first, last
                    if parity:
                        block[f"{side}p"] = parity
            ranges.append(block)
        return {"ranges": ranges, "next": rows[-1].id if len(rows) == _RANGES_PAGE else None}
    except Exception as exc:
        # The cause goes to the log, not the client: it can be a database
        # error carrying the SQL and schema behind this endpoint.
        logger.error("offline address ranges export failed: %s", exc, exc_info=True)
        raise HTTPException(500, "Export failed")
    finally:
        db.close()


def _indexes_pending(bbox) -> bool:
    """Whether an area under the box has not finished indexing for search yet.

    A phone that downloaded the export now would keep it as complete; told
    it is pending, the phone keeps what it got and asks again on a later run.
    """
    from shapely.geometry import box

    from app.services import map_builds, region_registry
    ground = box(*bbox)
    for r in region_registry.list_active():
        if r["status"] != "installed":
            continue
        try:
            if not region_registry.region_geom(r).intersects(ground):
                continue
        except Exception:
            continue
        if not all(map_builds._index_current(name, r["id"]) for name in map_builds.AREA_INDEXES):
            return True
    return False


# Admin only (auth.require_admin), as every rebuild of the server's map data
# is: the index is everyone's, and a full reindex is minutes of the server's CPU.
@router.post("/reindex", dependencies=[Depends(require_admin)])
def reindex_poi():
    """Trigger a full POI reindex in the background (preserves GNIS data)."""
    import threading

    from app.services.poi_indexer import full_reindex

    threading.Thread(target=full_reindex, daemon=True).start()
    return {"status": "reindexing"}


@router.post("/streets/reindex", dependencies=[Depends(require_admin)])
def reindex_streets(pbf: str | None = Query(None, description="Path to an OSM .pbf")):
    """Rebuild the street-corner index, in the background.

    With no path, every downloaded area's corners are built again, each from
    its extracts' named roads and only inside its own box (the map queue's
    backfill_area_indexes, one area a pass) — the same index an area gets when it
    is downloaded. A path rebuilds from that one file, whole, for checking an
    extract by hand. See app.services.street_junctions for the reasoning.
    """
    import os
    import threading

    from app.services import map_builds, map_store, region_registry
    from app.services.street_junctions import build_junctions

    # An admin's, like /reindex beside it (auth.require_admin): a rebuild of
    # every area's corners from the roads files on disk, one area a queue pass,
    # and an extract fetched again wherever a roads file is missing.
    if pbf is None:
        areas = [r["id"] for r in region_registry.list_active() if r["status"] == "installed"]
        for rid in areas:
            (map_store.area_dir(rid) / "corners.version").unlink(missing_ok=True)
        # Asked for by hand, so areas that failed before are tried again.
        for rid in areas:
            map_builds._index_failed.pop(("corners", rid), None)
        map_builds.kick()
        return {"status": "indexing", "areas": len(areas)}
    # Confined to the map-data volume: this path is turned into a file read, and
    # an unconstrained one would read anything the backend can reach.
    root = os.path.realpath("/map-data")
    resolved = os.path.realpath(pbf)
    if not resolved.startswith(root + os.sep) or not resolved.endswith(".pbf"):
        raise HTTPException(400, "Extract must be a .pbf under /map-data")
    if not os.path.exists(resolved):
        raise HTTPException(404, f"No such extract: {pbf}")

    threading.Thread(target=build_junctions, args=(resolved,), daemon=True).start()
    return {"status": "indexing", "extract": resolved}
