# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Resolve OSM route relation hierarchies into one unified trail + its sections.

OSM models a long trail as a parent super-relation whose members are per-section
sub-relations — sometimes nested several levels deep (national → state → segment),
sometimes with NO unifying parent at all (the segments are flat). This module
fetches the whole tree, flattens it to leaf sections, and MERGES everything a
curated regex matched into one trail under a canonical name, so a trail never
renders shattered. It also turns a unified trail into map features: per-section
lines, section-start markers, and emblem badges anchored along the trail and
spaced on screen (so badges don't drift as you zoom).
"""

from __future__ import annotations

import math
import re

import numpy as np
from shapely.geometry import LineString, Point

from app.services.overpass_client import _overpass
from app.services.route_geometry import (
    _assemble_coords, _coords_length_m, _section_distance_m, _ways_to_lines,
)
from app.services.route_registry import ROUTE_MIN_ZOOM, route_identity


def fetch_route_hierarchy(name_regex: str, bbox, timeout: int = 220, run=None) -> list[dict]:
    """Fetch matched route relations + their full descendant tree + all ways.

    Returns one dict per top-level (root) relation::
        {"id", "name", "network", "sections": [{"id","name","ways":[…]}, …]}
    Descends ~4 nesting levels (enough for national → state → segment → ways).
    `run(query, timeout)` asks one mirror (overpass_client.spread); by
    default every mirror is raced.
    """
    w, s, e, n = bbox
    q = (
        '[out:json][timeout:220];'
        f'rel["route"~"^(hiking|foot)$"]["name"~"{name_regex}",i]({s},{w},{n},{e})->.p0;'
        '.p0 out body;'
        'rel(r.p0)->.p1; .p1 out body;'
        'rel(r.p1)->.p2; .p2 out body;'
        'rel(r.p2)->.p3; .p3 out body;'
        '(way(r.p0); way(r.p1); way(r.p2); way(r.p3);); out geom;'
    )
    els = (run or _overpass)(q, timeout)
    rels = {el["id"]: el for el in els if el.get("type") == "relation"}
    ways = {el["id"]: el for el in els if el.get("type") == "way"}
    child_ids = {m.get("ref") for r in rels.values() for m in (r.get("members") or [])
                 if m.get("type") == "relation"}
    used_ways: set = set()
    trails = []
    for rid, rel in rels.items():
        if rid in child_ids:
            continue   # not a root — it's a member of another matched relation
        secs = _flatten_sections(rid, rels, ways, used_ways, set())
        if not secs:
            continue
        tags = rel.get("tags") or {}
        trails.append({"id": str(rid), "name": tags.get("name", ""),
                       "network": tags.get("network", ""), "sections": secs})
    return trails


def fetch_trails_by_ids(groups: dict[str, list[int]], timeout: int = 220,
                        run=None) -> dict[str, list[dict]]:
    """Several trails in one query, each by its top relations' ids: for each
    trail whose relations all still exist, the same list fetch_route_hierarchy
    gives for it. A trail with one gone (deleted, or replaced by a mapper) is
    left out, for the caller to find again by name.

    By id, the server looks up each relation directly; by name inside a box it
    scans every hiking route there, which made each trail its own slow query.
    """
    ids = sorted({i for v in groups.values() for i in v})
    q = (
        f'[out:json][timeout:{timeout}];'
        f'rel(id:{",".join(map(str, ids))})->.p0;'
        '.p0 out body;'
        'rel(r.p0)->.p1; .p1 out body;'
        'rel(r.p1)->.p2; .p2 out body;'
        'rel(r.p2)->.p3; .p3 out body;'
        '(way(r.p0); way(r.p1); way(r.p2); way(r.p3);); out geom;'
    )
    els = (run or _overpass)(q, timeout)
    rels = {el["id"]: el for el in els if el.get("type") == "relation"}
    ways = {el["id"]: el for el in els if el.get("type") == "way"}
    out: dict[str, list[dict]] = {}
    for key, roots in groups.items():
        if not roots or any(r not in rels for r in roots):
            continue
        used_ways: set = set()
        trails = []
        for rid in roots:
            secs = _flatten_sections(rid, rels, ways, used_ways, set())
            if secs:
                tags = rels[rid].get("tags") or {}
                trails.append({"id": str(rid), "name": tags.get("name", ""),
                               "network": tags.get("network", ""), "sections": secs})
        out[key] = trails
    return out


def _flatten_sections(rid, rels, ways, used_ways, visited) -> list[dict]:
    """DFS a relation tree → leaf sections (each relation that directly holds
    ways is one section, named by that relation). Cycle-guarded; ways deduped."""
    if rid in visited:
        return []
    visited.add(rid)
    rel = rels.get(rid)
    if not rel:
        return []
    out, direct = [], []
    for m in rel.get("members") or []:
        if m.get("type") == "way":
            ref = m.get("ref")
            if ref in ways and ref not in used_ways:
                used_ways.add(ref)
                direct.append(ways[ref])
    if direct:
        out.append({"id": str(rid), "name": (rel.get("tags") or {}).get("name", ""), "ways": direct})
    for m in rel.get("members") or []:
        if m.get("type") == "relation":
            out += _flatten_sections(m.get("ref"), rels, ways, used_ways, visited)
    return out


def merge_trails(trails: list[dict], canonical: str) -> dict:
    """Fold every matched top-level trail into ONE trail under `canonical`.

    Sections deduped by id; a flat "segment-as-parent" (no named section) takes
    its trail's name so the section reads distinctly (e.g. "Senda Pirenaica - E01")."""
    sections, seen, pid, net = [], set(), None, ""
    for t in trails:
        if pid is None:
            pid = t["id"]
        net = net or t.get("network", "")
        for sec in t["sections"]:
            sid = sec["id"] or t["id"]
            if sid in seen:
                continue
            seen.add(sid)
            name = sec["name"] or (t["name"] if t["name"] != canonical else "")
            sections.append({"id": sid, "name": name, "ways": sec["ways"]})
    return {"id": pid or "0", "name": canonical, "network": net, "sections": sections}


def _relation_to_trail(el: dict) -> dict:
    """A single (non-hierarchical) sweep relation → the trail dict shape (one
    "" section = the whole route), so it flows through the same feature path."""
    tags = el.get("tags") or {}
    ways = [m for m in (el.get("members") or [])
            if m.get("type") == "way" and m.get("geometry")]
    return {"id": str(el["id"]), "name": tags.get("name", ""),
            "network": tags.get("network", ""),
            "sections": [{"id": "", "name": "", "ways": ways}]}


def _section_label(parent_name: str, section_name: str) -> str:
    """Short human label for a section, with the redundant trail prefix stripped.

    "PCT - California Section A" → "California Section A". Empty → "" (caller
    falls back to "Section N")."""
    s = (section_name or "").strip()
    if not s:
        return ""
    m = re.match(r"^(\S{1,6})\s*[-:–—]\s+(.+)$", s)
    if m:
        return m.group(2).strip()
    for pre in (f"{parent_name} - ", f"{parent_name}: ", f"{parent_name} "):
        if s.startswith(pre):
            return s[len(pre):].strip() or s
    return s


def osm_sections(trail: dict) -> list[dict]:
    """A trail's OSM relations as its sections, in the order they run.

    For trails with no curated segments. Each section is in the shape
    trail_segments.cut gives, so both kinds are drawn by one path."""
    out = []
    for sec in trail["sections"]:
        runs = [[[round(x, 6), round(y, 6)] for x, y in ls.coords] for ls in _ways_to_lines(sec["ways"])]
        if not runs:
            continue
        out.append({"id": sec["id"], "osm_name": sec["name"], "runs": runs,
                    "coords": _assemble_coords(sec["ways"]),
                    "distance_m": _section_distance_m(sec["ways"])})
    out = _in_trail_order(out)
    pname = trail["name"]
    for i, sec in enumerate(out):
        # Number sections that have no distinct name OR just repeat the
        # parent's (every AT state relation is "Appalachian Trail").
        name = _section_label(pname, sec.pop("osm_name"))
        if not name or name.strip().lower() == pname.strip().lower():
            name = f"Section {i + 1}"
        sec.update(name=name, group=None, mapped=True, official_m=None,
                   alternate=bool(_ALTERNATE.search(name)))
    # Alternates after the trail itself, as a cut trail lists them: the Grand
    # Enchantment Trail has forty, in OSM's order among its sections.
    return [s for s in out if not s["alternate"]] + [s for s in out if s["alternate"]]


# A relation its mappers named as a way round, not the trail.
_ALTERNATE = re.compile(r"(?i)\b(alternat(e|ive)|variant[e]?|bypass|by pass|spur|connector|alt\.?|"
                        r"diversion|(high|low|inland) route)\b")


def _in_trail_order(sections: list[dict]) -> list[dict]:
    """Sections chained end to end from one end of the trail.

    OSM lists a trail's relations in whatever order its mappers added them,
    and a trail's panel listed them so (Section 7 between 2 and 3). Starts
    from the section whose free end is farthest from everything else, then
    repeatedly takes the nearest unvisited one, turning each the way it
    runs."""
    if len(sections) < 3:
        return sections
    ends = [(sec["coords"][0], sec["coords"][-1]) if sec["coords"] else None for sec in sections]
    have = [i for i, e in enumerate(ends) if e]

    def d(a, b):
        return _coords_length_m([a, b])

    def nearest_other(i, p):
        return min((min(d(p, ends[j][0]), d(p, ends[j][1])) for j in have if j != i), default=0.0)

    start, start_end = max(((i, k) for i in have for k in (0, 1)),
                           key=lambda ik: nearest_other(ik[0], ends[ik[0]][ik[1]]))
    order, left = [start], set(have) - {start}
    tail = ends[start][1 - start_end]
    while left:
        j = min(left, key=lambda j: min(d(tail, ends[j][0]), d(tail, ends[j][1])))
        tail = ends[j][1] if d(tail, ends[j][0]) <= d(tail, ends[j][1]) else ends[j][0]
        order.append(j)
        left.discard(j)
    return [sections[i] for i in order] + [s for i, s in enumerate(sections) if not ends[i]]


# A trail's badges stand at least BADGE_SPACING_PX apart on screen, and
# less than twice that, measured straight across the map (in Web Mercator,
# the projection the map draws in), at every zoom from BADGE_MIN_ZOOM to
# BADGE_FULL_ZOOM. Two rules came before this one, and both counted along
# the trail instead:
# - one badge every 12 km, halved every second zoom out, so badges crowded
#   in as the map zoomed out until a trail was a string of shields;
# - halved every zoom, which held only along the trail. A trail's pieces
#   come in the order OSM lists them, not end to end, so badges evenly
#   spaced in that order were scattered and clumped on the map: on every
#   long trail the nearest badge was about half the spacing away, and some
#   trails had two on one spot.
# Measured on the map, the spacing holds whatever order the pieces are in,
# wherever they double back or are mapped twice, and at every latitude.
# Below BADGE_MIN_ZOOM there are none: a continent of trails is in view,
# and their lines say enough.
BADGE_SPACING_PX = 600
BADGE_MIN_ZOOM = 6
BADGE_FULL_ZOOM = 12   # the tiles' deepest zoom: past it, badges only spread
# Where a badge may stand: a spot every 1/20 of the spacing at BADGE_FULL_ZOOM,
# measured on the map, so the spots are as fine at 65° north as at the equator.
_BADGE_STEPS = 20

_TILE_PX = 512         # MapLibre's zoom is in 512 px tiles


def _mercator(lng: float, lat: float) -> tuple[float, float]:
    """A point on the Web Mercator world square, 0–1 on each side."""
    lat = max(-85.0, min(85.0, lat))
    y = math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))
    return (lng + 180.0) / 360.0, 0.5 - y / (2 * math.pi)


def _badge_spacing(zoom: int) -> float:
    """BADGE_SPACING_PX at `zoom`, on the world square."""
    return BADGE_SPACING_PX / (_TILE_PX * 2 ** zoom)


def _badge_points(runs: list[list[list[float]]], base: dict) -> list[tuple]:
    """Emblem Point features along the trail's main line (anchored).

    Badges are picked farthest first: the trail's start, then each time the
    spot farthest from every badge picked so far. A badge shows from the
    first zoom where that distance is BADGE_SPACING_PX on screen, so at any
    zoom the badges showing are at least the spacing apart, and the widest
    gap is less than twice it (any wider and a spot in it would have been
    picked). Zooming in only ever adds badges between those already there,
    and none moves. Each carries that zoom and a stable index (`tier`/
    `bidx`). A trail shows its first badge once it spans half the spacing
    on screen: a 30 km trail is a few pixels long at zoom 6, and a badge
    there would hide it.

    A first-come rule (each spot in turn, if far enough from the rest) was
    tried and dropped: it packs badges at exactly the spacing, and the spot
    between two of them is then a few pixels short a zoom later, leaving
    gaps of two spacings."""
    step = _badge_spacing(BADGE_FULL_ZOOM) / _BADGE_STEPS
    spots, acc = [], step
    for run in runs:
        prev = None
        for lng, lat in run:
            x, y = _mercator(lng, lat)
            if prev:
                acc += math.hypot(x - prev[0], y - prev[1])
            prev = (x, y)
            if acc >= step:
                acc = 0.0
                spots.append((lng, lat, x, y))
    if not spots:
        return []
    xy = np.array([(x, y) for _, _, x, y in spots])
    span = float(np.hypot(*(xy.max(axis=0) - xy.min(axis=0))))
    first = BADGE_MIN_ZOOM
    while first <= BADGE_FULL_ZOOM and span < _badge_spacing(first) / 2:
        first += 1
    if first > BADGE_FULL_ZOOM:
        return []

    def tier_for(dist: float) -> int:
        z = first
        while dist < _badge_spacing(z):
            z += 1
        return z

    picked = [(0, first)]
    nearest = np.hypot(*(xy - xy[0]).T)
    least = _badge_spacing(BADGE_FULL_ZOOM)
    while True:
        i = int(nearest.argmax())
        if nearest[i] < least:
            break
        picked.append((i, tier_for(float(nearest[i]))))
        np.minimum(nearest, np.hypot(*(xy - xy[i]).T), out=nearest)

    out = []
    for idx, (i, tier) in enumerate(picked):
        props = {**base, "marker": "badge", "tier": tier, "bidx": idx}
        # In the tiles a zoom before its tier: the style fades a badge in
        # over the zoom before it is due (gateByMinZoom's `early`), as it does
        # every name, and whole at its tier.
        out.append((Point(spots[i][0], spots[i][1]), props, tier - 1))
    return out


def _trail_to_features(trail: dict, sections: list[dict]):
    """A trail and its sections → (line_feats, point_feats, index_entry).

    `sections` come from trail_segments.cut (a curated trail's official
    segments) or osm_sections: {id, name, group, runs, distance_m, mapped,
    alternate, official_m}, plus `coords` (one ordered path) when known.
    Lines carry the trail's identity + section_id + feat_key; markers break
    the trail into its sections; badges are anchored along the main line
    (not its alternates). Every long-trail line shares ROUTE_MIN_ZOOM so all
    trails fade in together. A section with no mapped line is still listed
    in the index, with no coordinates."""
    pname = trail["name"]
    mz = ROUTE_MIN_ZOOM
    rid = trail["id"]
    first = next((run[0] for sec in sections for run in sec["runs"] if run), None)
    ident = route_identity(pname, at=tuple(first) if first else None, trail_id=rid)
    base = {
        "kind": "route", "use": "foot", "route": 1, "name": pname,
        "network": trail.get("network", ""), "surface": "", "paved": -1,
        "sac_scale": "", "trail_visibility": "", "tracktype": "", "bridge": 0,
        "oneway": 0, "min_zoom": mz, "route_id": rid, **ident,
    }
    line_feats, point_feats, index_sections, badge_runs, total_m = [], [], [], [], 0.0
    for sec in sections:
        sec_id = sec["id"]
        coords = sec.get("coords") or [p for run in sec["runs"] for p in run]
        entry = {"id": sec_id, "name": sec["name"], "distance_m": round(sec["distance_m"]),
                 "mapped": sec["mapped"]}
        for key in ("group", "official_m"):
            if sec.get(key):
                entry[key] = sec[key]
        if sec.get("alternate"):
            entry["alternate"] = True
        if len(coords) > 2:
            coords = [[round(x, 6), round(y, 6)]
                      for x, y in LineString(coords).simplify(0.0002).coords]
        entry["coords"] = coords
        index_sections.append(entry)
        if not sec["runs"]:
            continue
        props = {**base, "section_id": sec_id, "section": sec["name"],
                 "feat_key": f"{rid}:{sec_id}"}
        for run in sec["runs"]:
            if len(run) >= 2:
                line_feats.append((LineString(run), props, mz))
        point_feats.append((Point(coords[0][0], coords[0][1]),
                            {**props, "marker": "section"}, max(mz, 10)))
        if not sec.get("alternate"):
            total_m += sec["distance_m"]
            badge_runs += sec["runs"]
    point_feats += _badge_points(badge_runs, base)
    index_entry = {"id": rid, "name": pname, "abbr": ident["abbr"], "color": ident["color"],
                   "trail_id": ident["trail_id"], "network": base["network"],
                   "distance_m": round(total_m), "sections": index_sections}
    return line_feats, point_feats, index_entry
