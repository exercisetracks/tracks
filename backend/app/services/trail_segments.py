# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Cut a long trail into its official segments, whatever OSM's relations are.

OSM's relations for a long trail are split however their mappers split them:
the Colorado Trail has relations for segments 9 to 15 and two unsegmented
halves, the CDT one per state, the Arizona Trail one for all 800 miles, the
Great Divide Trail sections under internal codes. Taking those as the trail's
sections gave a list nobody would recognise, in no order, with some sections a
state long. The official segments are what hikers plan by, so each curated
trail names them (its `stops` in long_trails/), as the points where each
begins, and this module cuts the trail's mapped ways at those points:

1. Every way of the trail becomes edges of one graph, vertex by vertex, so a
   side trail joining mid-way is a junction, not a separate line.
2. Small gaps in the mapping (a missing bridge, a way left out of the
   relation) are bridged between the dead ends either side, at a penalty, so
   one missing way does not lose a segment. A bridge is walked, never drawn.
3. Each boundary snaps to the nearest mapped point, and each segment is the
   shortest way along the graph from its start to the next one's. Alternates
   are longer than the line they bypass, so the shortest way is the main
   route; a `via` point settles the few places that is not so.
4. What no segment used, and is long enough to matter, is an alternate
   (Collegiate West, the Gila River route), named by its OSM relation.

A boundary with no mapped point near it, or two with no way between them,
leaves that segment listed but unmapped: the Hayduke's are mostly unmapped,
and the trail's panel still lists all fourteen.
"""

from __future__ import annotations

import heapq
import logging
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

import numpy as np

logger = logging.getLogger(__name__)

# A boundary further than this from every mapped point is not on the mapped
# trail: its segment is listed as unmapped rather than cut somewhere wrong.
SNAP_M = 6000.0
# Dead ends this close are a gap in the mapping, not the trail's end.
BRIDGE_M = 25000.0
# A bridge costs this many times its length, so a path takes mapped trail
# wherever there is any, and a bridge only where there is none.
BRIDGE_COST = 4.0
# Ways no segment used, shorter than this, are spurs and junction slivers,
# not alternates worth listing.
ALTERNATE_MIN_M = 2000.0
# A leftover piece of the official route's own relations is an approach or a
# junction spur unless it is this long (the CT's Seg. 12 relation carries a
# 2 km trailhead spur).
MAIN_SPUR_MAX_M = 10000.0
# Ways outside the trail's official relations (its alternates, fetched with
# it) cost this many times their length: an alternate shorter than the main
# line it bypasses (the CDT's Gila River route) must not become the segment.
OFF_MAIN_COST = 3.0
# A named alternate is the unused piece passing within this of its point.
ALT_NAME_M = 1500.0


@dataclass(frozen=True)
class Stop:
    """Where a segment starts (or, last in a list, where the trail ends).

    `title` is the segment's official name when it has one ("Huachuca
    Mountains"); otherwise it is "<place> to <next place>". A stop without a
    position is a segment known by name but not mapped.
    """
    ref: str | None
    place: str
    lat: float | None = None
    lng: float | None = None
    title: str | None = None
    km: float | None = None        # the official length, to check the cut
    group: str | None = None       # a state or province, for grouped lists
    via: tuple[tuple[float, float], ...] = field(default_factory=tuple)


def _m(lng1, lat1, lng2, lat2) -> float:
    k = math.cos(math.radians((lat1 + lat2) / 2))
    return math.hypot((lng2 - lng1) * k * 111320.0, (lat2 - lat1) * 110540.0)


class TrailGraph:
    """The trail's ways as one graph of vertices and edges."""

    def __init__(self, ways: list[tuple[list[tuple[float, float]], str]], main: str | None = None):
        """`ways`: (coordinates as (lng, lat), the name of the relation it came in).
        `main` matches the relations of the official route, when others came too."""
        self._main = re.compile(main) if main else None
        self.key: dict[tuple[float, float], int] = {}
        self.xy: list[tuple[float, float]] = []
        self.adj: list[list[tuple[int, float, int]]] = []
        self.edges: list[tuple[int, int, float, str, bool]] = []   # u, v, metres, relation, bridge
        for coords, rel in ways:
            prev = None
            for lng, lat in coords:
                v = self._vertex(lng, lat)
                if prev is not None and prev != v:
                    self._edge(prev, v, rel, False)
                prev = v
        self._bridge_gaps()
        self._arr = np.array(self.xy) if self.xy else np.zeros((0, 2))

    def _vertex(self, lng, lat) -> int:
        k = (round(lng, 6), round(lat, 6))
        v = self.key.get(k)
        if v is None:
            v = self.key[k] = len(self.xy)
            self.xy.append(k)
            self.adj.append([])
        return v

    def _edge(self, u, v, rel, bridge) -> None:
        (x1, y1), (x2, y2) = self.xy[u], self.xy[v]
        d = _m(x1, y1, x2, y2)
        e = len(self.edges)
        self.edges.append((u, v, d, rel, bridge))
        cost = d * BRIDGE_COST if bridge else d
        if not bridge and self._main is not None and not self._main.search(rel or ""):
            cost *= OFF_MAIN_COST
        self.adj[u].append((v, cost, e))
        self.adj[v].append((u, cost, e))

    def _components(self) -> list[int]:
        comp = [-1] * len(self.xy)
        c = 0
        for s in range(len(self.xy)):
            if comp[s] != -1:
                continue
            stack = [s]
            comp[s] = c
            while stack:
                u = stack.pop()
                for v, _, _ in self.adj[u]:
                    if comp[v] == -1:
                        comp[v] = c
                        stack.append(v)
            c += 1
        return comp

    def _bridge_gaps(self) -> None:
        """Join each dead end to the nearest dead end of another piece."""
        if not self.xy:
            return
        comp = self._components()
        ends = [v for v in range(len(self.xy)) if len(self.adj[v]) == 1]
        if len(ends) < 2:
            return
        pts = np.array([self.xy[v] for v in ends])
        cs = np.array([comp[v] for v in ends])
        k = np.cos(np.radians(pts[:, 1].mean()))
        done = set()
        for i, v in enumerate(ends):
            dx = (pts[:, 0] - pts[i, 0]) * k * 111320.0
            dy = (pts[:, 1] - pts[i, 1]) * 110540.0
            d = np.hypot(dx, dy)
            d[cs == cs[i]] = np.inf
            j = int(np.argmin(d))
            if d[j] <= BRIDGE_M:
                pair = (min(v, ends[j]), max(v, ends[j]))
                if pair not in done:
                    done.add(pair)
                    self._edge(v, ends[j], "", True)

    def snap(self, lng: float, lat: float) -> int | None:
        if not len(self._arr):
            return None
        k = math.cos(math.radians(lat))
        d = np.hypot((self._arr[:, 0] - lng) * k * 111320.0, (self._arr[:, 1] - lat) * 110540.0)
        i = int(np.argmin(d))
        return i if d[i] <= SNAP_M else None

    def path(self, a: int, b: int) -> list[int] | None:
        """Edge ids of the cheapest way from vertex a to vertex b."""
        if a == b:
            return []
        dist = {a: 0.0}
        back: dict[int, tuple[int, int]] = {}
        heap = [(0.0, a)]
        while heap:
            d, u = heapq.heappop(heap)
            if u == b:
                break
            if d > dist.get(u, math.inf):
                continue
            for v, w, e in self.adj[u]:
                nd = d + w
                if nd < dist.get(v, math.inf):
                    dist[v] = nd
                    back[v] = (u, e)
                    heapq.heappush(heap, (nd, v))
        if b not in back:
            return None
        out, v = [], b
        while v != a:
            u, e = back[v]
            out.append(e)
            v = u
        out.reverse()
        return out

    def runs(self, start: int, edge_ids: list[int]) -> list[list[list[float]]]:
        """The path as drawable runs of [lng, lat], split where it bridges."""
        runs, cur, at = [], [list(self.xy[start])], start
        for e in edge_ids:
            u, v, _, _, bridge = self.edges[e]
            nxt = v if u == at else u
            if bridge:
                if len(cur) > 1:
                    runs.append(cur)
                cur = [list(self.xy[nxt])]
            else:
                cur.append(list(self.xy[nxt]))
            at = nxt
        if len(cur) > 1:
            runs.append(cur)
        return runs


def section_id(trail_id: str, stop: Stop, i: int) -> str:
    """Stable while the registry keeps its refs: "pct-oregon-c", "ct-5"; a
    trail without refs numbers its sections."""
    parts = [trail_id] + ([stop.group] if stop.group and stop.ref else []) + [stop.ref or str(i + 1)]
    return re.sub(r"[^a-z0-9]+", "-", "-".join(parts).lower()).strip("-")


def label(stop: Stop, nxt: Stop | None, unit: str) -> str:
    """"Segment 5 · Kenosha Pass to Gold Hill" — the one style every
    segmented trail's sections are named in."""
    title = stop.title or (f"{stop.place} to {nxt.place}" if nxt else stop.place)
    head = " ".join(p for p in (stop.group, unit, stop.ref) if p)
    return f"{head} · {title}" if head else title


def cut(trail_id: str, ways: list[tuple[list[tuple[float, float]], str]],
        stops: tuple[Stop, ...], unit: str, main: str | None = None,
        alt_strip: str | None = None, alternates: tuple = ()) -> list[dict]:
    """The trail's sections: its official segments in order, then alternates.

    Each section is {id, name, group, runs, distance_m, mapped, alternate,
    official_m}; `runs` are drawable lines, `distance_m` their mapped length.
    `alternates` name unused pieces by a point on them (anything with
    title/lat/lng); `alt_strip` cleans the relation names others are given.
    """
    g = TrailGraph(ways, main)
    main_rx = re.compile(main) if main else None
    snapped = [g.snap(s.lng, s.lat) if s.lat is not None else None for s in stops]
    used: set[int] = set()
    sections = []
    for i, stop in enumerate(stops[:-1]):
        nxt = stops[i + 1]
        a, b = snapped[i], snapped[i + 1]
        edge_ids = None
        if a is not None and b is not None:
            edge_ids, at = [], a
            for lat, lng in stop.via:
                v = g.snap(lng, lat)
                leg = g.path(at, v) if v is not None else None
                if leg is None:
                    edge_ids = None
                    break
                edge_ids += leg
                at = v
            if edge_ids is not None:
                leg = g.path(at, b)
                edge_ids = None if leg is None else edge_ids + leg
        runs = g.runs(a, edge_ids) if edge_ids else []
        dist = sum(g.edges[e][2] for e in (edge_ids or []) if not g.edges[e][4])
        used.update(edge_ids or [])
        sections.append({
            "id": section_id(trail_id, stop, i),
            "name": label(stop, nxt, unit), "group": stop.group,
            "runs": runs, "distance_m": dist, "mapped": bool(runs),
            "alternate": False, "official_m": round(stop.km * 1000) if stop.km else None,
            "_ends": {v for v in (a, b) if v is not None},
        })
    spare = _pieces(g, used)
    # A piece on its own, holding the end of a segment that found no way
    # through (its other end is across a gap in the mapping), is what is
    # mapped of that segment: the Hayduke's last section in Zion.
    on_main = {v for e in used for v in g.edges[e][:2]}
    for sec in sections:
        if sec["mapped"] or not sec["_ends"]:
            continue
        for piece in list(spare):
            verts = {v for e in piece for v in g.edges[e][:2]}
            if verts & sec["_ends"] and not verts & on_main:
                sec["runs"] += _edge_runs(g, piece)
                sec["distance_m"] += sum(g.edges[e][2] for e in piece)
                sec["mapped"] = True
                spare.remove(piece)
    for sec in sections:
        del sec["_ends"]
        km = (sec["official_m"] or 0) / 1000
        if km and sec["mapped"] and not 0.75 <= sec["distance_m"] / (km * 1000) <= 1.33:
            logger.warning("%s: %s mapped %.1f km against an official %.1f km — check its boundaries",
                           trail_id, sec["name"], sec["distance_m"] / 1000, km)
    # The official route's relations: those `main` names, or else those the
    # segments walked (a trail mapped as one relation has nothing else).
    walked = {g.edges[e][3] for e in used}
    is_main = (lambda rel: bool(main_rx.search(rel or ""))) if main_rx else (lambda rel: rel in walked)
    spare = [p for p in spare if sum(g.edges[e][2] for e in p) >= MAIN_SPUR_MAX_M
             or not all(is_main(g.edges[e][3]) for e in p)]
    sections += _alternates(trail_id, g, spare, alt_strip, alternates, is_main,
                            [st for st in stops if st.lat is not None])
    return sections


def _pieces(g: TrailGraph, used: set[int]) -> list[list[int]]:
    """Connected pieces of the mapped edges no segment walked."""
    spare = [e for e, (_, _, _, _, bridge) in enumerate(g.edges) if e not in used and not bridge]
    by_vertex = defaultdict(list)
    for e in spare:
        u, v = g.edges[e][:2]
        by_vertex[u].append(e)
        by_vertex[v].append(e)
    seen: set[int] = set()
    out = []
    for e0 in spare:
        if e0 in seen:
            continue
        piece, stack = [], [e0]
        seen.add(e0)
        while stack:
            e = stack.pop()
            piece.append(e)
            for v in g.edges[e][:2]:
                for f in by_vertex[v]:
                    if f not in seen:
                        seen.add(f)
                        stack.append(f)
        out.append(piece)
    return out


def _alternates(trail_id: str, g: TrailGraph, pieces: list[list[int]],
                alt_strip: str | None, named: tuple, is_main, stops: list[Stop]) -> list[dict]:
    """Unwalked pieces long enough to matter, as alternates, longest first.

    Named from the registry when one of its points is on the piece; else from
    the relation most of it came in, unless that is the official route's own
    or only a code ("CDT jefGH"); else for the nearest stop, "near Pie Town".
    Pieces with one name are one alternate: a route the main line crosses
    comes apart into several."""
    strip = re.compile(alt_strip) if alt_strip else None
    by_title: dict[str, list] = {}
    for piece in pieces:
        metres = sum(g.edges[e][2] for e in piece)
        if metres < ALTERNATE_MIN_M:
            continue
        pts = np.array([g.xy[v] for e in piece for v in g.edges[e][:2]])
        title = None
        for alt in named:
            k = math.cos(math.radians(alt.lat))
            d = np.hypot((pts[:, 0] - alt.lng) * k * 111320.0, (pts[:, 1] - alt.lat) * 110540.0)
            if d.min() <= ALT_NAME_M:
                title = alt.title
                break
        if title is None:
            names = Counter(g.edges[e][3] for e in piece if g.edges[e][3])
            rel = names.most_common(1)[0][0] if names else ""
            if not is_main(rel):
                title = strip.sub("", rel).strip(" -–") if strip is not None else rel
            if title and not re.search(r"[a-z]{3,}.*[a-z]{3,}|[a-z]{4,}", title):
                title = None   # a code, not a name
        if not title and stops:
            mid = pts[len(pts) // 2]
            near = min(stops, key=lambda st: _m(mid[0], mid[1], st.lng, st.lat))
            title = f"near {near.place}"
        entry = by_title.setdefault(title or "", [0.0, []])
        entry[0] += metres
        entry[1].extend(piece)
    out = sorted(by_title.items(), key=lambda kv: -kv[1][0])
    sections = []
    for k, (title, (metres, piece)) in enumerate(out, start=1):
        sections.append({
            "id": f"{trail_id}-alt{k}", "name": _alt_label(title, k),
            "group": None, "runs": _edge_runs(g, piece), "distance_m": metres,
            "mapped": True, "alternate": True, "official_m": None,
        })
    return sections


def _alt_label(title: str, k: int) -> str:
    """"Alternate · Spotted Bear Route", but not "Alternate · Alternate to
    Silver City"."""
    if not title:
        return f"Alternate {k}"
    return title if re.search(r"(?i)\balternate\b", title) else f"Alternate · {title}"


def _edge_runs(g: TrailGraph, edge_ids: list[int]) -> list[list[list[float]]]:
    """Edges → as few drawable runs as walking them end to end allows."""
    left = set(edge_ids)
    at_vertex = defaultdict(set)
    for e in edge_ids:
        u, v = g.edges[e][:2]
        at_vertex[u].add(e)
        at_vertex[v].add(e)
    # Start at dead ends first, so a branch is one run rather than two halves.
    starts = sorted(at_vertex, key=lambda v: len(at_vertex[v]) != 1)
    runs = []
    for s in starts:
        while at_vertex[s] & left:
            run, at = [list(g.xy[s])], s
            while True:
                nxt_e = next(iter(at_vertex[at] & left), None)
                if nxt_e is None:
                    break
                left.discard(nxt_e)
                u, v = g.edges[nxt_e][:2]
                at = v if u == at else u
                run.append(list(g.xy[at]))
            runs.append(run)
    return runs
