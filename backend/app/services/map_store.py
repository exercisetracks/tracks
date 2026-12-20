# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The served map archives, and the only code that writes them.

## Masters only

The server holds each map once. Every downloaded area's tiles live in five
master archives that go-pmtiles serves, one file per layer:

| Master | Holds | Per-area file kept? |
|---|---|---|
| `master_basemap_detail` | z13-15 basemap | no |
| `master_dem` | z8-12 terrain | no |
| `master_contours` | z8-12 contour lines | no |
| `master_overlay` | z6-15 trails, water, land, infra | yes: `regions/<id>/overlay*.pmtiles` |
| `master_publiclands` | z4-12 public land | yes: `regions/<id>/parcels*.ndjson` |

The first three layers are *area-independent*: a basemap or terrain tile is a
copy of the planet's tile at that address, identical whichever area fetched
it, and a contour tile is traced from the master terrain. So an area is added
by merging its freshly built tiles into the master (`publish`), and removed by
dropping the tiles no remaining area touches (`drop_area`). Nothing per area
needs to be kept; that used to be a full second copy of every map (1.6 GB for
a 1.6 GB region).

The overlay is the exception, and the reason is in what its tiles hold: OSM
features cut to an area's own ground. A tile on the edge between two areas
holds features from both, so removing one area from it means knowing which
features were its. Each area therefore keeps its overlay part — about 15% of a
map's size — cut to the ground it `owned` when it was built: its box minus
everything other areas already covered. Owned ground never overlaps, so the
master is exactly the union of the parts (tippecanoe_writer.merge_overlays
tile-joins only the tiles parts share), no feature is ever drawn twice, and
overlapping areas need no merging. When an area is deleted, the ground it
owned that another area still covers is rebuilt into that area's parts
(services.map_builds).

One more master is built from the areas, but not tile by tile:
`master_publiclands`, the public lands (docs/public-lands-plan.md). An area's
build keeps every public-land parcel that touches its ground, whole and
uncut, in a parcel file beside its overlay part (`parcels_path`). A parcel
crossing the area's edge reaches past it, so a small area inside a national
forest still shows the forest. Whenever the overlay master is rebuilt — an
area installed or removed — the master is rebuilt from the union of every
area's parcel files, each parcel once by its OSM id (`rebuild_publiclands`),
dissolved, graded and with every name ranked in one pass, so the names agree
across neighbouring areas. Its tiles are z4-12; the map overzooms them.

## Writes

Only the build queue (services.map_builds) calls the writers here, and it
holds a cross-process lock while it does, so two uvicorn workers can never
rewrite a master at once. Every write goes to a temp file beside the master
and is renamed over it: go-pmtiles and a phone pack being cut never see a
half-written archive, and a failed write leaves the previous one serving.

## Tile versions

Every rewrite here also rewrites `tile-versions.json` (`write_tile_versions`),
the versions the web map's merged tiles are cached under: one per z8 cell
that has areas, one for every other cell, one for z<8. The merged tile used
to carry one version for the whole world, so every install sent every
browser back for every tile, the unchanged planet included (audit F5). Per
cell, an install moves only the cells it touched, and the rest of the map
stays cached in every browser and in the tile server's cache. Each version is
a hash of what the cell's tiles are made from, never a file time, so a
rewrite that leaves a cell's inputs as they were leaves its version as it
was. docs/merged-tiles-versions.md is the format, for the readers in other
languages.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import logging
import math
import os
import tempfile
from pathlib import Path

from app.config import settings
from app.services import tile_archives

logger = logging.getLogger(__name__)

MASTER_BASEMAP = "master_basemap_detail"
MASTER_DEM = "master_dem"
MASTER_CONTOURS = "master_contours"
MASTER_OVERLAY = "master_overlay"
MASTER_PUBLICLANDS = "master_publiclands"
AREA_INDEPENDENT = (MASTER_BASEMAP, MASTER_DEM, MASTER_CONTOURS)


def data_dir() -> Path:
    return Path(settings.map_data_dir)


def master_path(name: str) -> Path:
    return data_dir() / f"{name}.pmtiles"


def work_dir(region_id: int) -> Path:
    """Scratch for one build: phase outputs live here until published."""
    return data_dir() / "work" / str(region_id)


def area_dir(region_id: int) -> Path:
    return data_dir() / "regions" / str(region_id)


def overlay_parts(region_id: int | None = None) -> list[Path]:
    """One area's overlay parts, or every area's, oldest area first."""
    root = data_dir() / "regions"
    if region_id is not None:
        return sorted((root / str(region_id)).glob("overlay*.pmtiles"))
    if not root.exists():
        return []
    dirs = sorted((d for d in root.iterdir() if d.is_dir() and d.name.isdigit()),
                  key=lambda d: int(d.name))
    return [p for d in dirs for p in sorted(d.glob("overlay*.pmtiles"))]


def parcels_path(part: str | Path) -> Path:
    """The parcel file beside an overlay part: `overlay.pmtiles` keeps its
    public land in `parcels.ndjson`, `overlay-from-9.pmtiles` in
    `parcels-from-9.ndjson`. Named by the part, so ground handed over from a
    removed area brings its parcels with it, and goes when the part does."""
    part = Path(part)
    stem = part.name.removesuffix(".pmtiles")
    return part.with_name("parcels" + stem.removeprefix("overlay") + ".ndjson")


def parcel_files(region_id: int | None = None) -> list[Path]:
    """One area's parcel files, or every area's, oldest area first."""
    root = data_dir() / "regions"
    if region_id is not None:
        return sorted((root / str(region_id)).glob("parcels*.ndjson"))
    if not root.exists():
        return []
    dirs = sorted((d for d in root.iterdir() if d.is_dir() and d.name.isdigit()),
                  key=lambda d: int(d.name))
    return [p for d in dirs for p in sorted(d.glob("parcels*.ndjson"))]


def write_reload_trigger() -> None:
    """Tell go-pmtiles' reload-wrapper to reopen the archives. Idempotent.

    The tile versions are rewritten first. Everything that changes what is
    served ends here -- an area's status settling, the POI and route builds,
    the planet downloads -- and several of those write no master through this
    module, so this is where their changes reach the versions."""
    write_tile_versions()
    trigger = data_dir() / ".reload-trigger"
    try:
        trigger.touch()
    except OSError:
        logger.warning("Could not write reload trigger at %s", trigger)


# ── Writers ──────────────────────────────────────────────────────────────────

def publish(name: str, part: str | Path, progress=None) -> int:
    """Merge an area's freshly built tiles into a master; the new tiles win.
    `progress(fraction)` follows the merge."""
    master = master_path(name)
    before = master.stat().st_size if master.exists() else 0
    n = tile_archives.merge([master, part], master, prototype=part,
                            progress=(lambda d, t: progress(d / max(t, 1))) if progress else None)
    logger.info("Published %s into %s: %d → %d bytes, %d tiles", Path(part).name, name,
                before, master.stat().st_size if master.exists() else 0, n)
    write_tile_versions()
    return n


def drop_area(name: str, area, remaining) -> int:
    """Remove from a master the tiles `area` touches and `remaining` does not.

    `area` and `remaining` are shapely geometries in lon/lat; `remaining` may be
    None (nothing else is installed). A tile on the border of both stays as it
    is: for these layers its content does not depend on which area fetched it.

    The tiles to drop are worked out as tile-id ranges, per zoom, by the same
    quadtree cover the size estimate uses (remote_estimate.rect_ranges), and
    each tile is then a binary search away from its answer. Testing every
    tile's bounds against the shapes in Python took 17 s for a state's 737,000
    basemap tiles, on one core.
    """
    import bisect

    from shapely.geometry import box
    from shapely.prepared import prep

    from app.services.remote_estimate import rect_ranges

    master = master_path(name)
    if not master.exists():
        return 0
    h = tile_archives.header(master)
    held = prep(remaining) if remaining is not None and not remaining.is_empty else None
    # Area envelopes are safe here: any tile inside an envelope but outside
    # the area's own shape was put there by another area, which `remaining`
    # protects.
    skip = (lambda w, s, e, n: held.contains(box(w, s, e, n))) if held else None
    skip_tile = (lambda w, s, e, n: held.intersects(box(w, s, e, n))) if held else None
    ranges = sorted(r for z in range(int(h["min_zoom"]), int(h["max_zoom"]) + 1)
                    for r in rect_ranges(area.bounds, z, skip, skip_tile))
    if not ranges:
        # Nothing only this area touched (it lay inside others): no rewrite.
        logger.info("Nothing to drop from %s", name)
        return tile_archives.tile_count(master)
    starts = [lo for lo, _ in ranges]
    dropped = 0

    def keep(tid: int) -> bool:
        nonlocal dropped
        i = bisect.bisect_right(starts, tid) - 1
        if i >= 0 and tid < ranges[i][1]:
            dropped += 1
            return False
        return True

    n = tile_archives.merge([master], master, keep=keep)
    logger.info("Dropped %d tiles from %s (%d remain)", dropped, name, n)
    write_tile_versions()
    return n


def rebuild_overlay(progress_cb=None, cancel=None) -> int:
    """master_overlay = the union of every area's overlay parts; and, since
    the set of areas has changed, master_publiclands with it."""
    from app.services import tippecanoe_writer
    parts = [str(p) for p in overlay_parts()]
    master = master_path(MASTER_OVERLAY)
    if not parts:
        master.unlink(missing_ok=True)
        write_tile_versions()
        _publiclands_after_areas_changed(cancel)
        return 0
    tippecanoe_writer.merge_overlays(parts, master, progress_cb=progress_cb, cancel=cancel)
    write_tile_versions()
    if progress_cb is not None:
        progress_cb(100.0, "Adding public lands…")
    _publiclands_after_areas_changed(cancel)
    if progress_cb is not None:
        progress_cb(100.0, "Trails added")
    return tile_archives.tile_count(master)


def _publiclands_after_areas_changed(cancel=None) -> None:
    """Rebuild the public lands; a failure is logged, never the area's.

    An area whose trails are in does not fail for its public lands: the
    previous master keeps serving, and `ensure_publiclands` tries again on the
    builder's next pass (map_builds.recover_missing_masters). A cancel still
    stops the build it belongs to."""
    from app.services import download_cancel
    try:
        rebuild_publiclands(cancel=cancel)
    except download_cancel.DownloadCancelled:
        raise
    except Exception:
        logger.exception("Rebuilding the public lands failed; the previous ones stay")


#: master_publiclands' zooms: z4, where public lands fade in with the state
#: labels, to z12, which the map overzooms (go-pmtiles/merged's `pl_` band and
#: the phone's packs read it so).
PUBLICLANDS_MIN_ZOOM = 4
PUBLICLANDS_MAX_ZOOM = 12
#: How the master is made from the parcels: classified, graded, ranked
#: (landuse_builder). Part of the stamp below, because parcels keep their
#: raw tags and a master built by older code would otherwise stand until an
#: area changed. Bump it when that code changes what the master holds.
#: 2: features a zoom before their grade (FADE_LEAD); Park Service units are
#: parks from z4.
#: 3: edges are lines where a category ends (landuse_builder._boundary_lines),
#: and small parts are held back longer (_AREA_GRADES).
#: 4: names at each part's pole of inaccessibility, and more across big areas
#: (_more_label_points).
#: 5: route shields, in a `shields` layer (shield_points).
#: 6: no shields for business loops, spurs and other modified US networks.
#: 7: soft seams between neighbouring areas of one category (_seam_lines).
PUBLICLANDS_BUILD = 7
#: What the master was last built from (`_parcel_inputs`), beside it.
_PUBLICLANDS_INPUTS = ".publiclands-inputs"
#: Inputs a rebuild failed on, in this process: not tried again every pass.
_publiclands_failed: str | None = None


def _parcel_inputs(files: list[Path]) -> str:
    """A digest of the parcel files: their paths, sizes and mtimes. A file
    is only ever replaced by a rename or removed, so this moves exactly when
    an area's public land does. The areas' high-res parts and the planet
    basemap are in it too, for the shields: placed on the basemap's roads
    inside the parts' bounds (shield_points)."""
    parts = []
    shields = sorted(p for p in (data_dir() / "regions").glob("*/overlay*.pmtiles")
                     if ".building" not in p.name)
    for p in [*files, *shields, data_dir() / "planet_basemap.pmtiles"]:
        try:
            st = p.stat()
        except FileNotFoundError:
            continue
        parts.append(f"{p.relative_to(data_dir())}:{st.st_size}:{st.st_mtime_ns}")
    return _short("parcels", f"build{PUBLICLANDS_BUILD}", *parts)


def _built_from(inputs: str, master: Path) -> str:
    """What the stamp says: the inputs, and whether they made a master (parcel
    files can hold no parcel), so a master removed by hand is noticed."""
    return inputs if master.exists() else inputs + ":none"


def read_parcels(files: list[Path]):
    """`(geometry, tags)` of every parcel in `files`, each parcel once.

    Two areas that both reach a parcel each keep a copy, so the copies are
    told apart by the parcel's OSM id (landuse_builder.parcel_id), not by
    their geometry, which differs when the areas were built from extracts of
    different dates. The newest file's copy wins, being the freshest data."""
    seen: set[str] = set()
    newest_first = sorted(files, key=lambda p: p.stat().st_mtime_ns, reverse=True)
    for path in newest_first:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    feat = json.loads(line)
                except ValueError:
                    continue
                pid = feat.get("id")
                if not isinstance(pid, str) or pid in seen or not feat.get("geometry"):
                    continue
                seen.add(pid)
                yield feat["geometry"], feat.get("properties") or {}


def rebuild_publiclands(progress_cb=None, cancel=None) -> int:
    """master_publiclands = the union of every area's public-land parcels,
    and the route shields inside the areas (shield_points: placed once here
    so they hold still as the map zooms; in this master because it already
    spans the areas from z4 and reaches the web and the phone's packs).

    The union is dissolved, graded and its names ranked in one pass
    (landuse_builder.build_landuse_features): ranked area by area, two
    neighbours would each place the name of the forest they share, and the
    map would print it twice. With no parcels the master is removed. It is
    written to a temp file and renamed over the old one (build_overlay), so
    a failed build leaves the previous master serving. Returns its features.
    """
    global _publiclands_failed
    from app.services import download_cancel, landuse_builder, shield_points, tippecanoe_writer

    files = parcel_files()
    inputs = _parcel_inputs(files)
    master = master_path(MASTER_PUBLICLANDS)
    stamp = data_dir() / _PUBLICLANDS_INPUTS
    try:
        feats = landuse_builder.build_landuse_features(read_parcels(files)) if files else []
        if cancel is not None:
            cancel.raise_if_cancelled()
        shields = shield_points.shield_features(data_dir())
        if cancel is not None:
            cancel.raise_if_cancelled()
        if not feats and not shields:
            master.unlink(missing_ok=True)
        else:
            work = data_dir() / "work"
            work.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="publiclands-", dir=work) as tmp:
                ndjson = Path(tmp) / "landuse.ndjson"
                tippecanoe_writer.features_to_ndjson(
                    feats, ndjson, max_zoom=PUBLICLANDS_MAX_ZOOM, layer="landuse")
                shield_ndjson = Path(tmp) / "shields.ndjson"
                tippecanoe_writer.features_to_ndjson(
                    shields, shield_ndjson, max_zoom=PUBLICLANDS_MAX_ZOOM, layer="shields")
                tippecanoe_writer.build_overlay(
                    {"landuse": ndjson, "shields": shield_ndjson}, master,
                    min_zoom=PUBLICLANDS_MIN_ZOOM, max_zoom=PUBLICLANDS_MAX_ZOOM,
                    progress_cb=progress_cb, cancel=cancel,
                    extra_args=("-n", "Public lands", "-A", "© OpenStreetMap contributors"))
    except download_cancel.DownloadCancelled:
        raise
    except Exception:
        # A cancel is not remembered: those inputs never failed, and the
        # next pass should build them.
        _publiclands_failed = inputs
        raise
    _publiclands_failed = None
    stamp.write_text(_built_from(inputs, master))
    write_tile_versions()
    logger.info("Public lands rebuilt from %d parcel file(s): %d features, %d shields",
                len(files), len(feats), len(shields))
    return len(feats)


def ensure_publiclands() -> None:
    """Rebuild the public lands when they were not built from the parcel
    files there now: a rebuild that failed, a master removed by hand, an
    install from before parcel files. Cheap when current (a stat per area),
    and it runs on every pass of the build queue, so inputs it has already
    failed on in this process are not tried again until they change."""
    if not data_dir().is_dir():
        return
    inputs = _parcel_inputs(parcel_files())
    try:
        built = (data_dir() / _PUBLICLANDS_INPUTS).read_text()
    except OSError:
        built = None
    if built == _built_from(inputs, master_path(MASTER_PUBLICLANDS)) or inputs == _publiclands_failed:
        return
    try:
        rebuild_publiclands()
    except Exception:
        logger.exception("Rebuilding the public lands failed; the previous ones stay")


# ── Tile versions ────────────────────────────────────────────────────────────

TILE_VERSIONS = "tile-versions.json"
TILE_VERSIONS_SCHEMA = 1
#: The z8 grain, shared with the phone's packs (map_packs.CELL_ZOOM).
VERSION_CELL_ZOOM = 8
#: The cell layers the merged tile joins (MERGED_ARCHIVES): the basemap
#: (planet z8-12, detail z13-15), the overlay, the contours and the places.
#: Terrain is not in it. The routes are global and are added on their own.
MERGED_CELL_LAYERS = ("basemap", "overlay", "contours", "pois")
#: The archives the web map's merged tile is joined from, in join order. The
#: join itself is the Go tile server's (go-pmtiles/merged, the tiles-merged
#: service); this list is here only for merged_version(), whose parts come in
#: this order. The Go server's list (server/join.go) must stay the same. The
#: public-lands master was added last, so the six parts before it kept their
#: places.
MERGED_ARCHIVES = ("planet_basemap", "master_basemap_detail", "master_overlay",
                   "master_routes", "master_contours", "master_pois", MASTER_PUBLICLANDS)


def merged_version() -> str:
    """The merged tile's one global version: each archive's mtime in whole
    seconds, "-"-joined in MERGED_ARCHIVES order, 0 for a missing one.

    /api/tiles/version serves it as `merged`, and it is what every tile has
    when there is no manifest (write_tile_versions removes one it cannot
    compute). The Go tile server rebuilds this string from the same files as
    its fallback version (server/versions.go, ArchiveMtimes; the goldens in
    spec/merged-tiles/ carry it) and refuses a `v` it does not match, so the
    format has to stay exactly this, int(st_mtime) included: the Go side
    reproduces CPython's rounding of st_mtime (pmt.Identity.PythonMtime).
    """
    parts = []
    for name in MERGED_ARCHIVES:
        p = master_path(name)
        parts.append(str(int(p.stat().st_mtime)) if p.is_file() else "0")
    return "-".join(parts)


def tile_versions_path() -> Path:
    return data_dir() / TILE_VERSIONS


def _short(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]


def tile_version_key(z: int, x: int, y: int) -> str:
    """The manifest key a merged tile's version is under: its z8 cell, or
    `low` for a tile that spans many cells."""
    if z < VERSION_CELL_ZOOM:
        return "low"
    d = z - VERSION_CELL_ZOOM
    return f"{x >> d}/{y >> d}"


def tile_version(manifest: dict, z: int, x: int, y: int) -> str:
    key = tile_version_key(z, x, y)
    if key == "low":
        return manifest["low"]
    return manifest["cells"].get(key, manifest["default"])


def tile_versions() -> dict:
    """The versions manifest for the current state (format in
    docs/merged-tiles-versions.md).

    Every area not deleted counts, not only installed ones: a build publishes
    into the masters phase by phase and is marked installed only after the
    last, so counting installed areas alone would leave its cells on their old
    versions while their tiles changed under them. An area's part is its id
    and last change (map_packs.cell_version). A building area's row changes
    with its progress and its heartbeat, and once more when it is marked
    installed (after which the reload trigger rewrites this), so the cells
    near it end on a version they have not had before.

    The public-lands master reaches past the areas, as far as their parcels
    do, so its identity is in the version of every cell its bounds cover,
    those without areas included, and not in `default`: rebuilt on every
    area change, in `default` it would send every browser back for the whole
    planet each time (audit F5). Its bounds are read from the archive's
    header. Bounds covering more than _PUBLICLANDS_MAX_CELLS cells (a parcel
    across the antimeridian spans the world) put it in `default` instead,
    which is coarse but never stale.
    """
    from app.services import map_packs, poi_tiles, region_registry

    # The archives are stat'ed first, before anything is hashed, and the
    # caller holds the manifest lock. A version computed afterwards can then
    # only describe these files or newer ones, never older: an archive renamed
    # in while the versions are being computed has a new inode, so the tile
    # server finds it does not match what is recorded here and serves its
    # tiles no-cache until the next write (the renamer's own, queued on the
    # lock). Stat'ed last, the record could name the new file beside versions
    # computed before it existed, and the tile server would serve its bytes
    # immutable under a version that never described them.
    archives = _archive_identities()
    areas = region_registry.list_active()
    planet = map_packs._file_identity(data_dir() / "planet_basemap.pmtiles")
    routes = map_packs._file_identity(master_path("master_routes"))
    public_master = master_path(MASTER_PUBLICLANDS)
    public = map_packs._file_identity(public_master) if public_master.is_file() else None
    public_cells = _publiclands_cells(public_master) if public else set()
    everywhere = (public,) if public and public_cells is None else ()
    near = map_packs._NEAR_DEG
    candidates: set[tuple[int, int]] = set(public_cells or ())
    for a in areas:
        w, s, e, n = region_registry.region_geom(a).bounds
        candidates.update(map_packs.cells_for([w - near, s - near, e + near, n + near]))
    cells = {}
    for x, y in sorted(candidates):
        # Filtering once here is the same filter cell_version applies, which
        # then has a handful of areas to look at instead of all of them.
        here = map_packs._areas_near(x, y, areas)
        lands = (public,) if public_cells and (x, y) in public_cells else everywhere
        if not here and not (public_cells and (x, y) in public_cells):
            continue
        layers = [map_packs.cell_version(layer, x, y, here) for layer in MERGED_CELL_LAYERS]
        cells[f"{x}/{y}"] = _short("cell", str(TILE_VERSIONS_SCHEMA), *layers, routes, *lands)
    # Cells without areas are the planet's basemap, the routes and the places.
    # Places are per cell too, but listing every cell with a place would list
    # the country; one digest of all theirs keeps the file small, at the cost
    # of moving `default` when a place changes outside the areas (GNIS).
    digests = poi_tiles.cell_digests()
    if digests is None:
        pois = map_packs._file_identity(poi_tiles.path())
    else:
        pois = _short(*(f"{k}={v}" for k, v in sorted(digests.items()) if k not in cells))
    default = _short("default", str(TILE_VERSIONS_SCHEMA), planet, routes, pois, *everywhere)
    # Below z8 a tile spans many cells, so it moves when any of them does.
    low = _short("low", str(TILE_VERSIONS_SCHEMA), default,
                 *(f"{k}={v}" for k, v in sorted(cells.items())))
    return {"schema": TILE_VERSIONS_SCHEMA, "cell_zoom": VERSION_CELL_ZOOM,
            "low": low, "default": default, "cells": cells, "archives": archives}


#: The most z8 cells the public lands' bounds may cover and still be versioned
#: cell by cell (tile_versions): about a 40° square at mid-latitudes, far more
#: than any area's parcels reach, and a manifest of a few hundred KB.
_PUBLICLANDS_MAX_CELLS = 16384


def _publiclands_cells(master: Path) -> set[tuple[int, int]] | None:
    """The z8 cells the public-lands master's bounds cover, or None when they
    cannot be read or cover too many (tile_versions)."""
    from app.services import map_packs
    try:
        h = tile_archives.header(master)
        w, s, e, n = (h[k] / 1e7 for k in ("min_lon_e7", "min_lat_e7", "max_lon_e7", "max_lat_e7"))
    except Exception:
        return None
    if not (w <= e and s <= n):
        return None
    x0, y0 = map_packs._lonlat_to_tile(w, n, VERSION_CELL_ZOOM)
    x1, y1 = map_packs._lonlat_to_tile(e, s, VERSION_CELL_ZOOM)
    if (x1 - x0 + 1) * (y1 - y0 + 1) > _PUBLICLANDS_MAX_CELLS:
        return None
    return set(map_packs.cells_for([w, s, e, n]))


def _archive_identities() -> dict:
    """Which files the versions are computed from: inode, size and mtime in
    nanoseconds of each of MERGED_ARCHIVES that exists, keyed by file name.

    Correctness decision: the tile server caches a tile for good only while
    every archive it reads is the very file recorded here (server/versions.go,
    settledUnder). Identity rather than a time, because the obvious rule,
    "archive older than the manifest", reads the archive's ctime, and ctime
    moves on chown and chmod too: the backend's entrypoint chowns /map-data
    on every start, and a restore, a backup tool or an admin's chmod do the
    same, each leaving every tile no-cache. None of the three fields here
    moves on either, while an archive is only ever replaced by a rename, which
    is a new inode. These archives are every file the versions depend on: the
    planet basemap, routes, places and public lands are hashed by their own
    identity, and the other masters are what the areas' versions describe.

    A missing archive is left out, and the tile server reads "missing here,
    missing there" as a match. Any other stat error raises, so the manifest
    is removed rather than written with a record that may be wrong.
    """
    import stat as stat_
    out = {}
    for name in MERGED_ARCHIVES:
        p = master_path(name)
        try:
            st = p.stat()
        except FileNotFoundError:
            continue
        if stat_.S_ISREG(st.st_mode):
            out[p.name] = {"ino": st.st_ino, "size": st.st_size, "mtime_ns": st.st_mtime_ns}
    return out


def write_tile_versions() -> None:
    """Rewrite tile-versions.json for the current state. Never raises.

    Called right after each master rewrite, so the versions move as close to
    the content as the order of two renames allows. A tile fetched between
    the two is new content under the old version. Once this runs that
    version is not handed out again, unless the cell's inputs return to
    exactly that state (tile_versions explains why a building area's cells
    end on a fresh one; docs/merged-tiles-versions.md lists the exceptions),
    so the copy is orphaned rather than served.

    Writers are serialised by a file lock beside the manifest, not by the map
    writer's advisory lock: the POI and route builds and the reload trigger
    run outside it, and the basemap is published from a child process. Each
    writer computes under the lock, so the last rename always comes from the
    newest state; two unserialised writers could leave the older one's file
    in place.

    The file is written to a temp file and renamed over the old one, so the
    tile server and the API never read half a manifest. When it cannot be
    computed it is removed rather than left: a missing manifest sends every
    reader back to the one global version (merged_version), which is
    coarse but always moves, where a stale one would serve new tiles under
    versions browsers have already cached.
    """
    target = tile_versions_path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target.parent / ".tile-versions.lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                body = json.dumps(tile_versions(), sort_keys=True, separators=(",", ":"))
            except Exception:
                logger.exception("Tile versions could not be computed; removing %s", target)
                target.unlink(missing_ok=True)
                return
            try:
                if target.read_text() == body:
                    # Unchanged, so no rename, but the mtime still moves. The
                    # body records each archive's inode, so a rewritten archive
                    # always changes it and lands below; this is the case of
                    # nothing having changed at all. A tile server from before
                    # the record compares the archives' ctimes with this
                    # file's mtime instead, and the write at every start
                    # (main.py) then brings the manifest back past the ctimes
                    # the entrypoint's chown just moved.
                    os.utime(target)
                    return
            except (OSError, UnicodeDecodeError):
                pass
            fd, tmp = tempfile.mkstemp(prefix=".tile-versions-", suffix=".json", dir=target.parent)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(body)
                # mkstemp makes the file 0600. The tile server reads it, and is
                # not always the user that wrote it; one that cannot would fall
                # back to the global version and refuse every per-cell URL with
                # a 409. Nothing in it is private: it lists hashes of public
                # tiles and the inode numbers and sizes of the public archives.
                os.chmod(tmp, 0o644)
                os.replace(tmp, target)
            except BaseException:
                Path(tmp).unlink(missing_ok=True)
                raise
    except Exception:
        logger.exception("Writing %s failed", target)
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass


def read_tile_versions() -> dict | None:
    """The manifest as written, or None when there is none (or it is not one
    this code understands)."""
    try:
        doc = json.loads(tile_versions_path().read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict) or doc.get("schema") != TILE_VERSIONS_SCHEMA:
        return None
    return doc


# ── Geometry ─────────────────────────────────────────────────────────────────

def tile_bounds(z: int, x: int, y: int) -> tuple[float, float, float, float]:
    """(west, south, east, north) of an XYZ tile."""
    n = 2 ** z
    west = x / n * 360.0 - 180.0
    east = (x + 1) / n * 360.0 - 180.0
    north = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))
    south = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + 1) / n))))
    return west, south, east, north


def geojson(geom) -> dict | None:
    from shapely.geometry import mapping
    if geom is None or geom.is_empty:
        return None
    return mapping(geom)


def shape(doc):
    from shapely.geometry import shape as _shape
    return _shape(doc) if doc else None
