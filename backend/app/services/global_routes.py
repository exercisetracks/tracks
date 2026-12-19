# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Build the region-independent long-route overview (master_routes.pmtiles).

Every trail in the registry (long_trails/, joined by trail_registry) is
fetched from OSM by its relation ids, several to a query, or by its name
where its relations have gone, then merged to one trail and cut into its
sections (route_hierarchy, trail_segments). Lets long trails show
everywhere, not only inside downloaded regions. Each trail's per-section
geometry is persisted for click-to-detail.

The registry is the whole list. A sweep of the US for any long national or
regional route used to add about ninety more, under whatever names OSM gave
them (a few unnamed, one trail in a dozen stages); those worth having are in
the registry now, and the sweep's half of the crawl is gone.

Built on each server rather than shipped with a release, so the trails keep
following OSM's edits on an install years after its last update: a build
older than a month is made again (`keep_fresh`).
"""

from __future__ import annotations

import fcntl
import gzip
import hashlib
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
from app.services.overpass_client import OVERPASS_MIRRORS, spread
from app.services.route_hierarchy import (
    _trail_to_features, fetch_route_hierarchy, fetch_trails_by_ids, merge_trails, osm_sections,
)
from app.services.trail_registry import TRAILS, Trail, osm_ids
from app.services.trail_segments import cut

logger = logging.getLogger(__name__)


def _routes_index_dir() -> Path:
    return Path(settings.map_data_dir) / "routes"


def _building_index_dir() -> Path:
    return Path(settings.map_data_dir) / "routes.building"


def write_route_index(entry: dict) -> None:
    """Persist one route's section geometry/distances for the detail endpoint.

    Into a directory of its own until the build finishes, so the trails on
    the map can still be opened while the next build runs."""
    _carry_profiles(entry)
    d = _building_index_dir()
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{entry['id']}.json").write_text(json.dumps(entry, separators=(",", ":")))


def _carry_profiles(entry: dict) -> None:
    """Give each section the elevation profile it had in the index in use,
    where its line is unchanged. Sampling the elevation of every section in
    the world takes minutes after each build, and most sections are the same
    line as last time."""
    try:
        old = json.loads((_routes_index_dir() / f"{entry['id']}.json").read_text())
    except (OSError, ValueError):
        return
    before = {sec.get("id"): sec for sec in old.get("sections", [])}
    for sec in entry.get("sections", []):
        prev = before.get(sec.get("id"))
        if (prev and prev.get("profile") is not None and sec.get("profile") is None
                and prev.get("coords") == sec.get("coords")):
            sec["profile"] = prev["profile"]


# Each fetch's result, kept on the map volume from one build to the next.
# The build is a crawl of the whole world through Overpass, an hour or more
# when the mirrors are slow. It once began again from the first trail on
# every restart, so a server restarted more often than that never got its
# long trails; and the results were dropped once a build finished, so every
# later build (a change of format, a trail added to the registry) crawled the
# whole world again to cut and draw trails it already had. Now a result
# younger than this is used as it is, and a build after a code change takes
# minutes; an older one is fetched again, so trails follow OSM's edits.
_FRESH_S = 30 * 86400


def _steps_dir() -> Path:
    return Path(settings.map_data_dir) / ".routes-build"


def forget_partial_build() -> None:
    """Drop every kept fetch: the next build asks OSM for everything again.
    For a map-data reset, which is for data gone wrong."""
    shutil.rmtree(_steps_dir(), ignore_errors=True)


class BuildSuperseded(Exception):
    """A map-data reset asked for this build to stop."""


def _step_path(key: str) -> Path:
    return _steps_dir() / f"{re.sub(r'[^A-Za-z0-9_.-]+', '_', key)}.json.gz"


def _age(key: str) -> float | None:
    """How long ago a kept fetch was made, in seconds; None if none is kept."""
    try:
        return time.time() - _step_path(key).stat().st_mtime
    except OSError:
        return None


def _kept(key: str):
    """A kept fetch, or None."""
    try:
        with gzip.open(_step_path(key), "rt") as f:
            return json.load(f)
    except (OSError, ValueError, EOFError):
        return None


def _keep(key: str, result) -> None:
    """Gzipped: the raw geometry of every trail in the world is a few hundred
    megabytes as JSON, a fifth of that compressed."""
    path = _step_path(key)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        with gzip.open(tmp, "wt", compresslevel=5) as f:
            json.dump(result, f, separators=(",", ":"))
        tmp.replace(path)
    except OSError as exc:
        logger.warning("Could not keep long-trail step %s: %s", key, exc)


def _key(kind: str, name: str, *query) -> str:
    """A fetch's key names what it asks for, so a trail whose pattern or box
    changes in the registry is fetched again rather than read back."""
    digest = hashlib.sha1(json.dumps(query).encode()).hexdigest()[:10]
    return f"{kind}-{name}-{digest}"


def _prune_steps(keep: set[str]) -> None:
    """Drop kept fetches this build had no use for (a trail taken out of the
    registry, a pattern since changed), and the uncompressed steps of builds
    from before they were kept."""
    wanted = {_step_path(k).name for k in keep}
    try:
        for f in _steps_dir().iterdir():
            if f.name not in wanted:
                f.unlink(missing_ok=True)
    except OSError:
        pass


# Trails asked for in one query by id. Most come back in a few seconds; a
# batch holding the biggest (the CDT, the E-paths) is bounded by keeping one
# whose last fetch was large to a batch of its own.
_BATCH = 8
_BIG_BYTES = 1_500_000


def _batches(trails: list[Trail]) -> list[list[Trail]]:
    out, cur = [], []
    for t in trails:
        if (_kept_size(t) or 0) >= _BIG_BYTES:
            out.append([t])
            continue
        cur.append(t)
        if len(cur) == _BATCH:
            out.append(cur)
            cur = []
    return out + ([cur] if cur else [])


def _trail_key(t: Trail) -> str:
    return _key("trail", t.id, list(osm_ids(t.id)), t.regex, t.bbox)


def _kept_size(t: Trail) -> int | None:
    try:
        return _step_path(_trail_key(t)).stat().st_size
    except OSError:
        return None


def build_global_routes(output_path, min_zoom: int = 3, max_zoom: int = 12, progress_cb=None,
                        cancelled=lambda: False) -> int:
    """Fetch + tile every registry trail (z3-12). Returns feature count.

    Raises BuildSuperseded between steps once `cancelled()` is true. A fetch
    already sent to Overpass is left to finish unheard (it cannot be called
    back), and the build stops at once."""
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
    shutil.rmtree(_building_index_dir(), ignore_errors=True)
    keys = {t.id: _trail_key(t) for t in TRAILS}
    _halt()
    stale = [t for t in TRAILS if (age := _age(keys[t.id])) is None or age >= _FRESH_S]
    if stale:
        logger.info("Long trails: fetching %d of %d from OSM, the rest kept from the last build",
                    len(stale), len(TRAILS))
        _fetch(stale, keys, cancelled, _report)
        _halt()
    _report(75, "cutting trails…")

    for j, curated in enumerate(TRAILS):
        _halt()
        trails = _kept(keys[curated.id])
        if not trails:
            continue
        merged = merge_trails(trails, curated.name)
        merged["id"] = curated.id
        line_feats, point_feats, entry = _trail_to_features(
            merged, curated_sections(curated, merged))
        if not line_feats:
            continue
        feats.extend(line_feats)
        feats.extend(point_feats)
        write_route_index(entry)
        logger.info("Long trail %d/%d '%s': %d roots, +%d ways",
                    j + 1, len(TRAILS), curated.name, len(trails), len(line_feats))

    if not feats:
        logger.warning("No global route features fetched")
        return 0

    _halt()
    _report(80, "writing tiles…")
    _write_tiles(feats, output_path, min_zoom, max_zoom, _report)
    _halt()
    _prune_steps(set(keys.values()))
    # Trails no build has ever fetched (a fetch failed with no earlier copy):
    # the refresh tries them again in a day rather than a month. A trail
    # fetched and found empty is not one of them.
    missing = [t.id for t in TRAILS if _age(keys[t.id]) is None]
    if missing:
        logger.warning("Long trails not fetched, tried again in a day: %s", ", ".join(missing))
    _missing_path().write_text(json.dumps(missing))
    _report(100, "done")
    return len(feats)


def _fetch(stale: list[Trail], keys: dict[str, str], cancelled, report) -> None:
    """Fetch `stale` trails and keep each: by id, several to a query, then by
    name for any whose relations are gone (or never looked up). A trail that
    cannot be fetched keeps its copy from an earlier build, however old,
    rather than leaving the map."""
    by_id = [t for t in stale if osm_ids(t.id)]
    batches = _batches(by_id)
    found: set[str] = set()
    done = 0

    def _batch_done(key, result):
        nonlocal done
        for tid, trails in result.items():
            _keep(keys[tid], trails)
            found.add(tid)
        done += 1
        report(round(done / len(batches) * 50), f"fetching trails {done}/{len(batches)}")

    jobs = {f"batch-{i}": (lambda run, b=b: fetch_trails_by_ids(
                {t.id: list(osm_ids(t.id)) for t in b}, run=run))
            for i, b in enumerate(batches)}
    failed = spread(jobs, mirrors=OVERPASS_MIRRORS, cancelled=cancelled, on_result=_batch_done)
    if cancelled():
        return
    lost = {t.id for i, b in enumerate(batches) if f"batch-{i}" in failed for t in b}
    for key, exc in failed.items():
        logger.warning("Long-trail %s failed: %s", key, exc)

    # By name: trails with no ids, those whose relations a mapper has since
    # replaced, and those of a failed batch with no earlier copy to fall back on.
    by_name = [t for t in stale if t.id not in found
               and (t.id not in lost or _age(keys[t.id]) is None)]
    for t in by_name:
        # Only a batch that answered can say a relation is gone; a failed
        # one says nothing about OSM.
        if osm_ids(t.id) and t.id not in lost:
            logger.info("Long trail '%s': its relations are gone from OSM, found by name instead"
                        " (app.scripts.trail_ids brings the ids up to date)", t.name)
    named = 0

    def _named(tid, trails):
        nonlocal named
        _keep(keys[tid], trails)
        named += 1
        report(50 + round(named / len(by_name) * 25), f"finding trails by name {named}/{len(by_name)}")

    failed = spread({t.id: (lambda run, t=t: fetch_route_hierarchy(t.regex, t.bbox, run=run))
                     for t in by_name},
                    mirrors=OVERPASS_MIRRORS, cancelled=cancelled, on_result=_named)
    for tid, exc in failed.items():
        logger.warning("Long trail %s could not be fetched (%s)%s", tid, exc,
                       "; using the copy from an earlier build" if _age(keys[tid]) is not None else "")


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
# cut into their official segments, slug route ids. 3: every route a registry
# trail (no sweep), its emblem named by trail id alone, from the sprite.
# 4: badge tiers that keep one spacing on screen at every zoom, none below 6.
# 5: that spacing measured across the map, not along the trail's pieces.
ROUTES_FORMAT = 5

# A build this old is made again, so the trails follow OSM's edits on a server
# that is never updated. Kept fetches go stale at the same age (_FRESH_S), so
# the rebuild asks OSM for everything; by id that is a few dozen queries.
_REFRESH_S = 30 * 86400
# How often a running server looks: the build can come due, or fail and want
# another try, long after the last restart.
_CHECK_S = 6 * 3600
# A build that could not fetch some trail is made again after this long; the
# rest come from the kept fetches, so the retry asks OSM for those alone.
_RETRY_S = 86400


def _format_path() -> Path:
    return Path(settings.map_data_dir) / "master_routes.format"


def _missing_path() -> Path:
    return Path(settings.map_data_dir) / "master_routes.missing"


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
    """The archive exists, in the current format, and is under a month old."""
    try:
        return (routes_path().exists() and int(_format_path().read_text()) == ROUTES_FORMAT
                and time.time() - routes_path().stat().st_mtime < _REFRESH_S)
    except (OSError, ValueError):
        return False


def _retry_due() -> bool:
    """The last build left trails unfetched, a day or more ago."""
    try:
        path = _missing_path()
        return bool(json.loads(path.read_text())) and time.time() - path.stat().st_mtime >= _RETRY_S
    except (OSError, ValueError):
        return False


def _refresh_due(maps_on) -> bool:
    return bool(maps_on()) and (not routes_current() or _retry_due())


def keep_fresh(maps_on) -> None:
    """Build the long trails whenever they are missing, out of date or a month
    old, now and every few hours for as long as the server runs, while
    `maps_on()` says an admin has turned maps on (app.services.maps_switch).
    Until then nothing is fetched: a fresh install calls out to no one before
    its admin opts in.

    A failed build leaves the last archive in place and is tried again at the
    next check, so a month of mirror trouble costs nothing but freshness."""
    def loop():
        while True:
            try:
                if _refresh_due(maps_on):
                    start_global_routes_build()
            except Exception:
                logger.exception("Long-trail refresh check failed")
            time.sleep(_CHECK_S)

    threading.Thread(target=loop, daemon=True, name="routes-refresh").start()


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
            # The build holds every long trail in the world in memory and
            # tiles them (after a crawl of up to an hour the first time):
            # in a process of its own, not the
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
