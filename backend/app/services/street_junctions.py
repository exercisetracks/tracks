# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Finding every street corner in an OSM extract.

A corner is a node that two differently-named roads both use. OSM guarantees
this: ways that meet are connected through a shared node, not merely drawn
crossing each other, because routing depends on it. So this never intersects
any geometry — it counts node references and keeps the ones that belong to more
than one street name.

The counting is done by Postgres rather than in Python, and that is the whole
design. A state-sized extract has millions of node references among its named
roads; holding them in a dict costs hundreds of megabytes and gets worse with
every larger region, while a COPY into an unlogged staging table and one GROUP
BY is bounded, interruptible and about as fast.

Two passes over the file, because a way names its nodes by id and the
coordinates live on the nodes themselves:

  1. ways   → (node id, street name) for every named road
  2. nodes  → coordinates, but only for the ids that turned out to be corners

COVERAGE. Corners are kept only inside downloaded areas, as places are: an
area's build reads the named-roads files kept beside its extracts
(osmium_runner.ensure_roads, filtered to NAMED_ROAD_TYPES when the extract is
downloaded) and stores the corners inside the area's box (`build_for_area`);
removing the area drops those no other area covers (`drop_junctions`).

What follows is why the roads have a file of their own: the region cache
under /map-data/osm is not a general one. Its tags-filter (osm_source.config.TAGS_FILTER_EXPR)
keeps path, track, footway, service, unclassified and tertiary — the roads a
trail map needs — and drops residential, primary, secondary and motorway
entirely. Run against that cache, one mountain state yields ~19k corners, which are real
and correctly placed but skew rural: a corner of two tertiary streets is there,
"Maple and Broadway" is not, because Broadway is a secondary road the cache
never stored.

Widening TAGS_FILTER_EXPR would re-download and re-build every map region to
serve a search feature, which is the wrong trade; a second filter of the raw
extract into a roads-only file, while it is on disk anyway, is the cheap one.
"""

from __future__ import annotations

import csv
import logging
import os
import tempfile

import osmium
from sqlalchemy import text

from app.database import SessionLocal

log = logging.getLogger(__name__)

# Roads people give directions with. Deliberately excludes footways, cycleways
# and service roads: "Maple and Broadway" never means the alley behind the
# shops, and including them buries real corners under driveways.
NAMED_ROAD_TYPES = {
    "motorway", "trunk", "primary", "secondary", "tertiary",
    "unclassified", "residential", "living_street", "pedestrian",
    "motorway_link", "trunk_link", "primary_link", "secondary_link",
    "tertiary_link",
}


class _WayNodes(osmium.SimpleHandler):
    """Pass one: every (node id, name) pair belonging to a named road."""

    def __init__(self, sink):
        super().__init__()
        self.sink = sink
        self.ways = 0

    def way(self, w):
        tags = w.tags
        if tags.get("highway") not in NAMED_ROAD_TYPES:
            return
        name = tags.get("name")
        if not name:
            return
        self.ways += 1
        write = self.sink.writerow
        for node in w.nodes:
            write((node.ref, name))


class _NodeCoords(osmium.SimpleHandler):
    """Pass two: coordinates for the nodes that turned out to be corners,
    inside `bbox` when one is given."""

    def __init__(self, wanted: set[int], sink, bbox=None):
        super().__init__()
        self.wanted = wanted
        self.sink = sink
        self.bbox = bbox
        self.found = 0

    def node(self, n):
        if n.id not in self.wanted:
            return
        if self.bbox is not None:
            w, s, e, nn = self.bbox
            lon, lat = n.location.lon, n.location.lat
            if not (w <= lon <= e and s <= lat <= nn):
                return
        # Located once: an area across a border reads both extracts, and a
        # node on the line is in each, which would store the corner twice.
        self.wanted.discard(n.id)
        self.found += 1
        self.sink.writerow((n.id, n.location.lat, n.location.lon))


def _copy_from(conn, table: str, columns: str, path: str) -> None:
    """Stream a CSV file into a table with COPY, via the raw psycopg2 cursor."""
    with open(path, "r", encoding="utf-8") as fh:
        cursor = conn.connection.cursor()
        cursor.copy_expert(
            f"COPY {table} ({columns}) FROM STDIN WITH (FORMAT csv)", fh
        )


def build_junctions(pbf_path: str | list[str], bbox=None) -> int:
    """Store the corners in one or more OSM files. Returns the corner count.

    With `bbox` (west, south, east, north), only corners inside it are kept,
    and every corner already stored inside it is replaced: a rebuild is how an
    area is corrected, and a merge would keep corners the new data says are
    gone. Rows outside are untouched, so areas are built one after another.
    Several files are read as one (an area across a border), so a corner of
    two streets from neighbouring extracts is still found.
    """
    paths = [pbf_path] if isinstance(pbf_path, (str, os.PathLike)) else list(pbf_path)
    paths = [str(p) for p in paths]
    for p in paths:
        if not os.path.exists(p):
            raise FileNotFoundError(p)
    # Scratch tables of this process's own: two areas built at once must not
    # empty each other's.
    refs_t, nodes_t, coords_t = (f"_junction_{k}_{os.getpid()}" for k in ("refs", "nodes", "coords"))

    tmpdir = tempfile.mkdtemp(prefix="street-junctions-")
    refs_path = os.path.join(tmpdir, "refs.csv")
    coords_path = os.path.join(tmpdir, "coords.csv")

    try:
        log.info("street junctions: reading ways from %s", ", ".join(paths))
        with open(refs_path, "w", encoding="utf-8", newline="") as fh:
            handler = _WayNodes(csv.writer(fh))
            for p in paths:
                handler.apply_file(p)
        log.info("street junctions: %d named roads", handler.ways)

        db = SessionLocal()
        try:
            # Unlogged: this table is scratch, and not writing WAL for millions
            # of rows is most of the speed. It is dropped either way.
            db.execute(text(f"DROP TABLE IF EXISTS {refs_t}"))
            db.execute(text(
                f"CREATE UNLOGGED TABLE {refs_t} "
                "(node_id bigint NOT NULL, name text NOT NULL)"
            ))
            db.commit()

            conn = db.connection()
            _copy_from(conn, f"{refs_t}", "node_id, name", refs_path)
            db.commit()

            # A corner is a node used by two or more *differently named* roads.
            # One road passing through a node many times is not a corner.
            db.execute(text(f"DROP TABLE IF EXISTS {nodes_t}"))
            db.execute(text(f"""
                CREATE UNLOGGED TABLE {nodes_t} AS
                SELECT node_id, array_agg(DISTINCT name ORDER BY name) AS names
                FROM {refs_t}
                GROUP BY node_id
                HAVING count(DISTINCT name) >= 2
            """))
            db.execute(text(
                f"CREATE INDEX ON {nodes_t} (node_id)"
            ))
            db.commit()

            wanted = {
                row[0] for row in
                db.execute(text(f"SELECT node_id FROM {nodes_t}")).fetchall()
            }
            log.info("street junctions: %d corners to locate", len(wanted))
            if not wanted:
                _clear_box(db, bbox)
                db.commit()
                return 0
        finally:
            db.close()

        log.info("street junctions: reading node positions")
        with open(coords_path, "w", encoding="utf-8", newline="") as fh:
            coords = _NodeCoords(wanted, csv.writer(fh), bbox)
            for p in paths:
                coords.apply_file(p)
        log.info("street junctions: located %d", coords.found)

        db = SessionLocal()
        try:
            db.execute(text(f"DROP TABLE IF EXISTS {coords_t}"))
            db.execute(text(
                f"CREATE UNLOGGED TABLE {coords_t} "
                "(node_id bigint NOT NULL, lat double precision NOT NULL, "
                " lng double precision NOT NULL)"
            ))
            db.commit()
            _copy_from(db.connection(), f"{coords_t}",
                       "node_id, lat, lng", coords_path)
            db.execute(text(f"CREATE INDEX ON {coords_t} (node_id)"))
            db.commit()

            # Tokens are built here, in SQL, from the same rules the query side
            # uses — see app.routes.poi.streets.street_tokens, which this must
            # agree with or a corner is stored under words nobody searches.
            _clear_box(db, bbox)
            inserted = _write_junctions(db, nodes_t, coords_t)
            db.commit()
            log.info("street junctions: stored %d", inserted)
            return inserted
        finally:
            db.execute(text(f"DROP TABLE IF EXISTS {refs_t}"))
            db.execute(text(f"DROP TABLE IF EXISTS {nodes_t}"))
            db.execute(text(f"DROP TABLE IF EXISTS {coords_t}"))
            db.commit()
            db.close()
    finally:
        for path in (refs_path, coords_path):
            if os.path.exists(path):
                os.unlink(path)
        os.rmdir(tmpdir)


def _clear_box(db, bbox) -> None:
    if bbox is None:
        return
    w, s, e, n = bbox
    db.execute(text("DELETE FROM street_junctions WHERE lng BETWEEN :w AND :e AND lat BETWEEN :s AND :n"),
               {"w": w, "s": s, "e": e, "n": n})


def _write_junctions(db, nodes_t: str, coords_t: str) -> int:
    """Join names to coordinates, tokenise, and upsert."""
    from app.routes.poi.streets import street_tokens

    rows = db.execute(text(f"""
        SELECT n.node_id, c.lat, c.lng, n.names
        FROM {nodes_t} n
        JOIN {coords_t} c USING (node_id)
    """)).fetchall()

    payload = []
    for node_id, lat, lng, names in rows:
        tokens = sorted({t for name in names for t in street_tokens(name)})
        if len(names) < 2 or not tokens:
            continue
        payload.append({"id": node_id, "lat": lat, "lng": lng,
                        "names": list(names), "tokens": tokens})

    if not payload:
        return 0

    # Chunked so one statement never carries a whole state's corners.
    statement = text("""
        INSERT INTO street_junctions (id, lat, lng, names, tokens)
        VALUES (:id, :lat, :lng, :names, :tokens)
        ON CONFLICT (id) DO UPDATE
            SET lat = EXCLUDED.lat, lng = EXCLUDED.lng,
                names = EXCLUDED.names, tokens = EXCLUDED.tokens
    """)
    for start in range(0, len(payload), 5000):
        db.execute(statement, payload[start:start + 5000])
    return len(payload)


def build_for_area(bbox, cancel=None) -> int | None:
    """The corners inside a downloaded area, from its extracts' named roads.

    Returns the count stored, or None when the roads could not be had (no
    network, no osmium), which leaves the area without corners rather than
    failing it; the caller tries again later.
    """
    from app.services.osm_source.osmium_runner import ensure_roads
    roads = ensure_roads(tuple(bbox), cancel=cancel)
    if not roads:
        log.warning("street junctions: no named roads for %s; the area has no corners yet", bbox)
        return None
    return build_junctions([str(p) for p in roads], bbox=tuple(bbox))


def drop_junctions(area, remaining) -> int:
    """Remove the corners inside `area` that no area in `remaining` covers.

    Corners are kept only where a map is, as places are (map_builds.drop_pois):
    left behind, a removed area's corners went on answering searches over
    ground with no map under them.
    """
    from shapely.geometry import Point
    from shapely.prepared import prep

    w, s, e, n = area.bounds
    inside = prep(area)
    keep = prep(remaining) if remaining is not None and not remaining.is_empty else None
    db = SessionLocal()
    try:
        rows = db.execute(text(
            "SELECT id, lng, lat FROM street_junctions "
            "WHERE lng BETWEEN :w AND :e AND lat BETWEEN :s AND :n"),
            {"w": w, "s": s, "e": e, "n": n}).fetchall()
        doomed = [r.id for r in rows if inside.covers(Point(r.lng, r.lat))
                  and not (keep and keep.covers(Point(r.lng, r.lat)))]
        for i in range(0, len(doomed), 5000):
            db.execute(text("DELETE FROM street_junctions WHERE id = ANY(:ids)"), {"ids": doomed[i:i + 5000]})
        db.commit()
        return len(doomed)
    finally:
        db.close()
