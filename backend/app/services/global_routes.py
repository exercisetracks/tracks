# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Build the region-independent long-route overview (master_routes.pmtiles).

Curated famous thru-hikes are fetched BY NAME as relation hierarchies and merged
to one trail each (route_hierarchy); the broad US network sweep fills in the rest,
with a generic prefix-grouping pass so any still-fragmented trail is unified under
its common name. Lets long trails show everywhere, not only inside downloaded
regions. Each route's per-section geometry is persisted for click-to-detail.
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import re
import shutil
import signal
import threading
import time
import uuid
from pathlib import Path


from app.config import settings
from app.services.overpass_client import POLITE_DELAY_S, _split_bbox
from app.services.route_geometry import _assemble_coords, _coords_length_m
from app.services.route_hierarchy import (
    _relation_to_trail, _trail_to_features, fetch_route_hierarchy, merge_trails, osm_sections,
)
from app.services.route_registry import (
    GLOBAL_ROUTE_CELL_DEG, GLOBAL_ROUTE_NETWORKS, GLOBAL_ROUTES_BBOX, LONG_TRAIL_MIN_M, trail_for,
)
from app.services.trail_registry import TRAILS, Trail
from app.services.trail_segments import cut
from app.services.trail_fetch import fetch_routes

logger = logging.getLogger(__name__)


def _routes_index_dir() -> Path:
    return Path(settings.map_data_dir) / "routes"


def _building_index_dir() -> Path:
    return Path(settings.map_data_dir) / "routes.building"


def write_route_index(entry: dict) -> None:
    """Persist one route's section geometry/distances for the detail endpoint.

    Into a directory of its own until the build finishes, so the trails on
    the map can still be opened while the next build runs (an hour or more)."""
    d = _building_index_dir()
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{entry['id']}.json").write_text(json.dumps(entry, separators=(",", ":")))


def _name_prefix(name: str) -> str:
    """Common trail name before a segment marker ("ADT - …" → "ADT",
    "Hayduke Trail #12" → "Hayduke Trail")."""
    n = re.sub(r"\s+#\s*\d+.*$", "", name or "")   # strip a trailing "#N …"
    for sep in (" - ", " ("):
        if sep in n:
            return n.split(sep)[0].strip()
    return n.strip()


# Each fetch's result, kept until the build finishes, so a build cut short
# picks up where it stopped. The build is a crawl of the whole world through
# Overpass, an hour or more when the mirrors are slow, and it began again from
# the first trail on every restart: on a server restarted more often than
# that, the long trails never arrived. Results older than this are fetched
# again, so a build resumed long after is not stitched from stale data.
_STEP_MAX_AGE_S = 7 * 86400


def _steps_dir() -> Path:
    return Path(settings.map_data_dir) / ".routes-build"


def forget_partial_build() -> None:
    """Drop a cut-short build's results: the next one starts afresh."""
    shutil.rmtree(_steps_dir(), ignore_errors=True)


class BuildSuperseded(Exception):
    """A map-data reset asked for this build to stop."""


def _step(key: str, fetch, halt=lambda: None):
    """`fetch()`'s result, from an earlier run of this build if it got that
    far. A fetch that raises is not kept, so it is tried again next time.
    Nor is one that finished after a reset stopped the build: the reset
    forgot the kept steps, and this one would slip back in after it."""
    path = _steps_dir() / f"{re.sub(r'[^A-Za-z0-9_.-]+', '_', key)}.json"
    try:
        if time.time() - path.stat().st_mtime < _STEP_MAX_AGE_S:
            return json.loads(path.read_text())
    except (OSError, ValueError):
        pass
    halt()
    result = fetch()
    halt()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(result))
        tmp.replace(path)
    except OSError as exc:
        logger.warning("Could not keep long-trail step %s: %s", key, exc)
    return result


def _polite(fetch):
    """A fetch that waits its turn with the Overpass mirrors first. Only
    fetches wait: a step read back from an earlier run asks nobody."""
    def run():
        time.sleep(POLITE_DELAY_S)
        return fetch()
    return run


def _long_candidates(els: list[dict]) -> list[dict]:
    """A sweep cell's relations that could be long trails of their own: not
    part of a curated trail, and long enough. Kept per cell instead of the
    raw relations, which carry every member's geometry and would make the
    kept steps gigabytes."""
    out = []
    for el in els:
        if el.get("type") != "relation":
            continue
        if trail_for((el.get("tags") or {}).get("name", "")):
            continue   # belongs to a curated trail — don't re-leak as a fragment
        trail = _relation_to_trail(el)
        coords = _assemble_coords(trail["sections"][0]["ways"])
        if _coords_length_m(coords) < LONG_TRAIL_MIN_M:
            continue
        out.append({"rid": el.get("id"), "trail": trail})
    return out


def build_global_routes(output_path, bbox=GLOBAL_ROUTES_BBOX,
                        min_zoom: int = 3, max_zoom: int = 12, progress_cb=None,
                        cancelled=lambda: False) -> int:
    """Fetch + tile long routes across `bbox` (z3-12). Returns feature count.

    Raises BuildSuperseded between steps once `cancelled()` is true. A fetch
    already sent to Overpass is let finish (it cannot be called back), so a
    stop takes effect within one request, a few minutes at worst."""
    def _halt():
        if cancelled():
            raise BuildSuperseded()

    def _report(pct, detail):
        # A stopped build's last word would overwrite the next one's.
        if progress_cb is not None and not cancelled():
            try:
                progress_cb(pct, detail)
            except Exception:
                pass

    feats: list[tuple] = []
    seen: set = set()
    shutil.rmtree(_building_index_dir(), ignore_errors=True)

    def _emit(trail: dict, sections: list[dict] | None = None) -> int:
        line_feats, point_feats, entry = _trail_to_features(
            trail, osm_sections(trail) if sections is None else sections)
        if not line_feats:
            return 0
        feats.extend(line_feats)
        feats.extend(point_feats)
        write_route_index(entry)
        return len(line_feats)

    # ── Curated famous thru-hikes FIRST, each merged to one trail under its
    #    canonical name. Mark every matched relation id seen so the sweep skips it. ──
    for j, curated in enumerate(TRAILS):
        try:
            trails = _step(f"curated-{curated.name}",
                           _polite(lambda t=curated: fetch_route_hierarchy(t.regex, t.bbox)),
                           _halt)
        except BuildSuperseded:
            raise
        except Exception as exc:
            logger.warning("Curated trail '%s' failed: %s", curated.name, exc)
            continue
        if not trails:
            continue
        for t in trails:
            _seen_add(seen, t["id"])
            for sec in t["sections"]:
                _seen_add(seen, sec["id"])
        merged = merge_trails(trails, curated.name)
        merged["id"] = curated.id
        added = _emit(merged, curated_sections(curated, merged))
        logger.info("Curated %d/%d '%s': %d roots, +%d ways",
                    j + 1, len(TRAILS), curated.name, len(trails), added)
        _report(round((j + 1) / len(TRAILS) * 40), f"famous trails {j + 1}")

    # ── Broad network sweep (iwn/nwn/rwn), length-filtered. Collect survivors,
    #    then prefix-group so any still-fragmented trail unifies under its name. ──
    cells = _split_bbox(bbox, GLOBAL_ROUTE_CELL_DEG)
    survivors: list[dict] = []
    for i, cell in enumerate(cells):
        try:
            cands = _step("cell-" + "_".join(f"{v:.3f}" for v in cell), _polite(
                lambda cell=cell: _long_candidates(fetch_routes(cell, networks=GLOBAL_ROUTE_NETWORKS))),
                _halt)
        except BuildSuperseded:
            raise
        except Exception as exc:
            logger.warning("Sweep cell %d/%d failed: %s", i + 1, len(cells), exc)
            continue
        for c in cands:
            if c["rid"] in seen:
                continue
            seen.add(c["rid"])
            survivors.append(c["trail"])
        _report(40 + round((i + 1) / len(cells) * 40), f"trail networks {i + 1}/{len(cells)}")

    for canonical, group in _group_by_prefix(survivors):
        _emit(merge_trails(group, canonical) if len(group) > 1 else group[0])

    if not feats:
        logger.warning("No global route features fetched")
        return 0

    _halt()
    _report(80, "writing tiles…")
    _write_tiles(feats, output_path, min_zoom, max_zoom, _report)
    _halt()
    forget_partial_build()
    _report(100, "done")
    return len(feats)


def curated_sections(curated: Trail, merged: dict) -> list[dict]:
    """A curated trail's sections: its official segments cut from all its
    mapped ways when the registry gives them, else its OSM relations."""
    if not curated.stops:
        return osm_sections(merged)
    leave_out = re.compile(curated.exclude, re.I) if curated.exclude else None
    ways = [([(p["lon"], p["lat"]) for p in w["geometry"]], sec["name"])
            for sec in merged["sections"] for w in sec["ways"]
            if len(w.get("geometry") or []) >= 2
            and not (leave_out and leave_out.search(sec["name"] or ""))]
    return cut(curated.id, ways, curated.stops, curated.unit, curated.main,
               curated.alt_strip, curated.alternates)


def _group_by_prefix(trails: list[dict]) -> list[tuple[str, list[dict]]]:
    """Group sweep survivors by common name prefix; merge groups of ≥3 under that
    prefix (a fragmented un-curated trail), keep the rest individually."""
    groups: dict[str, list[dict]] = {}
    for t in trails:
        groups.setdefault(_name_prefix(t["name"]), []).append(t)
    out: list[tuple[str, list[dict]]] = []
    for prefix, ts in groups.items():
        if len(ts) >= 3:
            out.append((prefix, ts))
        else:
            out.extend((t["name"], [t]) for t in ts)
    return out


def _write_tiles(feats, output_path, min_zoom, max_zoom, report) -> None:
    from app.services import tippecanoe_writer
    output_path = Path(output_path)
    nd = output_path.with_suffix(".routes.ndjson")
    nd.unlink(missing_ok=True)
    try:
        tippecanoe_writer.features_to_ndjson(feats, nd, max_zoom=max_zoom)
        tippecanoe_writer.build_overlay(
            {"routes": nd}, output_path, min_zoom=min_zoom, max_zoom=max_zoom,
            progress_cb=lambda pct: report(80 + round(pct * 0.2), "writing tiles…"))
    finally:
        nd.unlink(missing_ok=True)


def _seen_add(seen: set, val) -> None:
    try:
        seen.add(int(val))
    except (TypeError, ValueError):
        pass


# Which build is wanted, as a file on the map volume: a reset writes a new
# ticket, and the build holding an older one stops at its next step. Not a
# flag in memory, because the build runs in whichever worker started it at
# startup and the reset is served by any of them. It says too whether a
# build is wanted at all (a reset with map downloads off wants none).
def _ticket_path() -> Path:
    return Path(settings.map_data_dir) / ".routes-build-ticket"


def _read_ticket() -> dict:
    try:
        return json.loads(_ticket_path().read_text())
    except (OSError, ValueError):
        return {}


def _write_ticket(rebuild: bool) -> str:
    ticket = uuid.uuid4().hex
    path = _ticket_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps({"id": ticket, "build": rebuild}))
    tmp.replace(path)
    return ticket


def supersede_global_routes_build(rebuild: bool) -> None:
    """Stop the long-trail build wherever it is running, for a map-data reset.

    With `rebuild`, a fresh build follows: started by the reset when no build
    holds the lock, else by the stopped build itself as it lets go of it. The
    overview is optional, so the reset is not refused while it builds — it
    used to be, for the hour or more the crawl takes, which made "delete all
    map data" unusable on a fresh install.
    """
    from app.services.global_download_tracker import global_download_tracker
    _write_ticket(rebuild)
    if rebuild:
        global_download_tracker.start("routes")
    else:
        global_download_tracker.idle("routes")


def _try_lock() -> int | None:
    """An exclusive lock on the build, across every worker process (a
    threading.Lock held in one says nothing to the others). Released with the
    descriptor, so a process that dies holding it frees it."""
    path = Path(settings.map_data_dir) / ".routes-build.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    return fd


def routes_path() -> Path:
    return Path(settings.map_data_dir) / "master_routes.pmtiles"


# What the tiles and route index carry, as a number written beside the
# archive by the build that made it. Raised when that changes, so a server
# updated past the change builds the long trails again rather than serving
# tiles the clients no longer read. 2: trail_id in the tiles, curated trails
# cut into their official segments, slug route ids.
ROUTES_FORMAT = 2


def _format_path() -> Path:
    return Path(settings.map_data_dir) / "master_routes.format"


def _swap_in_index() -> None:
    """The finished build's route index in place of the last one's."""
    new, cur = _building_index_dir(), _routes_index_dir()
    if not new.exists():
        return
    old = cur.with_name("routes.old")
    shutil.rmtree(old, ignore_errors=True)
    if cur.exists():
        cur.rename(old)
    new.rename(cur)
    shutil.rmtree(old, ignore_errors=True)


def routes_current() -> bool:
    """The archive exists and was built in the current format."""
    try:
        return routes_path().exists() and int(_format_path().read_text()) == ROUTES_FORMAT
    except (OSError, ValueError):
        return False


# Off in the tests, whose stand-in crawl cannot cross into a spawned process.
IN_CHILD = True
# _build_into's exit code for a build a reset stopped.
_SUPERSEDED = 3


def _build_into(tmp: str, ticket: str) -> int:
    """The build itself, in the child: its exit code."""
    from app.services.global_download_tracker import global_download_tracker
    try:
        build_global_routes(
            tmp, cancelled=lambda: _read_ticket().get("id") != ticket,
            progress_cb=lambda pct, detail: global_download_tracker.set_progress("routes", pct, detail))
    except BuildSuperseded:
        return _SUPERSEDED
    except Exception:
        logger.exception("Global routes build failed")
        return 1
    return 0


def _precompute_profiles() -> None:
    """Elevation profiles for the fresh routes, so a trail's panel opens at once."""
    from app.services.route_profile import precompute_route_profiles
    try:
        precompute_route_profiles()
    except Exception:
        logger.exception("Route profile precompute failed")


def start_global_routes_build() -> bool:
    """Build master_routes.pmtiles in the background, tracked as "routes".

    Called at startup when the archive is missing, and by the basemap reset,
    which deletes it. The reset used to leave that to the next restart: the
    long trails stayed gone, every route tile answered 404, and the download
    list went on showing the *previous* build as complete.

    Written to a temp file and renamed into place, so a restart mid-build
    never leaves a truncated archive that an exists() check would take for
    done. Returns False when a build is already running.
    """
    fd = _try_lock()
    if fd is None:
        return False
    ticket = _read_ticket().get("id") or _write_ticket(True)

    def _run():
        from app.services import machine, region_merger
        from app.services.global_download_tracker import global_download_tracker

        out = routes_path()
        tmp = out.with_suffix(".building.pmtiles")
        global_download_tracker.register("routes", "Building long-trail overview", "")
        global_download_tracker.start("routes")
        try:
            # The crawl holds every long trail in the world in memory and
            # tiles them, an hour or more: in a process of its own, not the
            # web server's (machine.run_in_child says why).
            code = (machine.run_in_child(_build_into, str(tmp), ticket) if IN_CHILD
                    else _build_into(str(tmp), ticket))
            if code == 0:
                tmp.replace(out)
                _swap_in_index()
                _format_path().write_text(str(ROUTES_FORMAT))
                global_download_tracker.complete("routes")
                region_merger.write_reload_trigger()
                if IN_CHILD:
                    machine.run_in_child(_precompute_profiles)
                else:
                    _precompute_profiles()
            elif code == _SUPERSEDED:
                logger.info("Long-trail build stopped by a map-data reset")
                tmp.unlink(missing_ok=True)
            else:
                global_download_tracker.fail(
                    "routes", "The server ran out of memory building the long trails"
                    if code == -signal.SIGKILL else f"The long-trail build failed (exit {code})")
                logger.error("Global routes build failed with exit code %s", code)
                tmp.unlink(missing_ok=True)
        except Exception as exc:
            global_download_tracker.fail("routes", str(exc))
            logger.exception("Global routes build failed")
            tmp.unlink(missing_ok=True)
        finally:
            os.close(fd)
        # A reset that came while this build held the lock could not start
        # the next one; this build does, now the lock is free. Also after a
        # build that finished just as the reset came: the reset deleted what
        # it wrote.
        wanted = _read_ticket()
        if wanted.get("id") != ticket and wanted.get("build"):
            start_global_routes_build()

    threading.Thread(target=_run, daemon=True, name="global-routes").start()
    return True
