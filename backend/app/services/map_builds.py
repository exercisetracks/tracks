# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The one queue every map-area build and removal runs through.

## Why a queue

Area builds used to be a daemon thread per request, in whichever uvicorn
worker took the request, guarded by in-process locks. With two or four
workers that meant (audit F12-F16, F19, F23):

* a browser build and a phone build ran at once and rewrote the same master
  archives under each other;
* a restart lost every build in flight, and the one worker that resumed them
  could resume builds another worker was still running;
* "stalled" meant twenty quiet minutes, so a long tile build was given up on
  while it ran, and deleting it purged files under it;
* a resume started the whole build again from nothing.

Now a request only writes a row (`queued`, or `deleting`/`cancelling`), and
every worker runs a builder thread that competes for one PostgreSQL advisory
lock. Whoever holds it works the queue one job at a time, at the machine's
full parallelism; the others wait. The lock belongs to a database session, so
when the process holding it dies the lock goes with it and another worker
picks up — any row still in a build state then is by definition abandoned,
and is resumed rather than duplicated.

## A build

Each phase writes its output into the area's work directory and records
itself in `phases_done`, so an interrupted build resumes at the next phase:

1. `extract` — basemap detail and terrain, from the planet archives.
2. `overlay` — trails, water and land for the ground the area *owns* (its box
   minus what installed areas already cover; see map_store).
3. `dem` — terrain published into master_dem.
4. `contours` — traced from master_dem for the box and a ring around it, so
   the seam with neighbouring areas is traced from both sides; published.
5. `basemap` — published into master_basemap_detail.
6. `publish` — the overlay part and its parcel file move into the area's
   directory, and master_overlay and master_publiclands are rebuilt.

Only then is the area `installed`. A failure stops the build with the phase
named in the error; whatever was published stays harmlessly (those tiles are
area-independent), and asking for the area again resumes it.

## A removal

`deleting` (or `cancelling`, for a build stopped part-way) drops from each
area-independent master the tiles no remaining area touches, rebuilds into a
remaining area any overlay ground it owned that is still covered, removes its
part, and marks the row deleted. Every step is idempotent, so a removal that
is interrupted simply runs again.
"""

from __future__ import annotations

import logging
import shutil
import signal
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import text

from app.config import settings
from app.services import download_cancel, map_store, region_registry, tile_archives
from app.services.global_download_tracker import global_download_tracker

logger = logging.getLogger(__name__)

# PostgreSQL advisory lock id for "the map writer" (ASCII "tmap").
LOCK_KEY = 0x746D6170
# How often an idle builder checks the queue. A new request wakes the builder
# in its own process at once (kick), but the lock may be held by another
# worker's builder, which only notices on its next check — at 10 s that was
# most of a small area's removal time.
POLL_S = 3.0
HEARTBEAT_S = 10.0
# A build that has started this many times without finishing stops trying: one
# that kills its process every time (out of memory, say) must not loop forever.
MAX_ATTEMPTS = 3

# Master rewrites run in their own processes (_start_parallel). The tests turn
# it off: their stand-in functions cannot cross into a spawned process.
PARALLEL = True

PHASES = ("extract", "overlay", "dem", "contours", "basemap", "publish")

# Bumped when the overlay builder changes what it puts in a part. Areas whose
# part was built by an older version get only their overlay rebuilt
# (upgrade_overlays), over the ground they own — nothing downloaded again.
#   2: public land reaching past the area's box is kept (boundary relations
#      completed in the OSM extract; see osmium_runner._extract_region).
#   3: public land from z4 (docs/public-lands-plan.md): every feature tagged
#      with its region, graded per connected part (grades 4 and 5 added),
#      centre labels carry label_z (ranked against each other and the planet
#      basemap's towns), edge points only from z12; Wilderness Study Areas no
#      longer drawn as wilderness, BLM field-office polygons drawn as unnamed
#      BLM land.
#   4: public land leaves the part: every public-land parcel touching the
#      area's ground is kept whole in a parcel file beside it, and
#      master_publiclands is drawn from every area's (map_store); no `region`
#      tag; nature reserves from z7.
#   5: public land carried a zoom before its grade, to fade in there and be
#      whole at it (tippecanoe_writer.FADE_LEAD). The part holds no public
#      land, but its parcels are rewritten and master_publiclands with them.
OVERLAY_VERSION = 5
_BUILD_STATUSES = {"downloading", "downloading_dem", "merging", "trails", "contours"}
_TEARDOWN_STATUSES = {"deleting", "cancelling"}

_wake = threading.Event()
_started = False
_started_lock = threading.Lock()


def kick() -> None:
    """Wake this process's builder now rather than at its next poll."""
    _wake.set()


def start() -> None:
    """Start this process's builder thread. Called once per worker at startup."""
    global _started
    with _started_lock:
        if _started:
            return
        _started = True
    threading.Thread(target=_loop, daemon=True, name="map-builder").start()
    kick()


def _loop() -> None:
    while True:
        _wake.wait(timeout=POLL_S)
        _wake.clear()
        try:
            drain()
        except Exception:
            logger.exception("Map build queue pass failed")


def drain() -> bool:
    """Take the writer lock if it is free and work the queue until it is empty.

    Returns whether this call held the lock. Safe to call from anywhere: when
    another process is building, it returns at once.
    """
    from app.database import engine
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        if not conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": LOCK_KEY}).scalar():
            return False
        try:
            migrate_legacy_parts()
            recover_missing_masters()
            sweep_orphan_pois()
            upgrade_overlays()
            while True:
                job = next_job()
                if job is None:
                    break
                run(job)
            _markers_follow_database(conn)
            backfill_area_indexes()
            refresh_search_words()
        finally:
            conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": LOCK_KEY})
    return True


def next_job() -> dict | None:
    """Teardowns first (they free disk), then abandoned builds, then the queue."""
    rows = region_registry.list_active()
    for wanted in (_TEARDOWN_STATUSES, _BUILD_STATUSES | {"combining"}, {"queued"}):
        for r in rows:
            if r["status"] in wanted:
                return r
    return None


def run(job: dict) -> None:
    """Build or remove one area, in a process of its own (see _in_child)."""
    if not PARALLEL:
        _run(job)
        return
    code = _in_child(_run, job)
    # The child added this area's places to the index, or took them out, but
    # could not rebuild the map's places from it (poi_tiles.request_rebuild).
    # Asked whatever the outcome: a build that failed late may have indexed
    # its places already, and a rebuild of an unchanged index moves no tiles.
    from app.services import poi_tiles
    poi_tiles.request_rebuild()
    if code == 0:
        return
    # The row is still in the state it was in, so the next pass of the queue
    # takes it up again, and build() counts the attempt against MAX_ATTEMPTS.
    if code == -signal.SIGKILL:
        logger.error("Map job for area %s was killed (out of memory?)", job["id"])
        row = region_registry.get(job["id"])
        if row is not None:
            region_registry.update_status(
                job["id"], row["status"],
                error="The server ran out of memory building this area")
    else:
        logger.error("Map job for area %s ended with exit code %s", job["id"], code)


def _run(job: dict) -> None:
    status = job["status"]
    if status in _TEARDOWN_STATUSES:
        teardown(job)
    elif status == "combining":
        # Areas are no longer merged; a row an older version left mid-merge had
        # finished downloading, so it is settled rather than rebuilt.
        region_registry.update_status(job["id"], "installed", progress=100.0, detail=None)
    else:
        build(job)


# ── Build ────────────────────────────────────────────────────────────────────

class _Heartbeat:
    def __init__(self, region_id: int):
        self.region_id = region_id
        self._stop = threading.Event()

    def __enter__(self):
        region_registry.heartbeat(self.region_id)
        def beat():
            while not self._stop.wait(HEARTBEAT_S):
                try:
                    region_registry.heartbeat(self.region_id)
                except Exception:
                    logger.warning("Heartbeat for region %s failed", self.region_id, exc_info=True)
        threading.Thread(target=beat, daemon=True, name=f"heartbeat-{self.region_id}").start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        return False


def build(job: dict) -> None:
    rid, bbox = job["id"], job["bbox"]
    done = list(job.get("phases_done") or [])
    if done.count("attempt") >= MAX_ATTEMPTS:
        # Why the last attempt ended, when it is known (run() records an
        # out-of-memory kill), says more than the count does.
        region_registry.update_status(
            rid, "error",
            error=f"Stopped after {MAX_ATTEMPTS} attempts — "
                  + (job.get("error") or "the server could not finish this area"))
        return
    region_registry.record_attempt(rid)  # before the work, so a crash counts too
    done = set(done)
    # A fresh build, not an overlay-only rebuild or a terrain-only recovery:
    # only then is what the work directory holds the area's download size.
    downloaded = not done & {"extract", "basemap"}

    work = map_store.work_dir(rid)
    work.mkdir(parents=True, exist_ok=True)
    cancel = download_cancel.CancelToken(rid)
    cancel.start_watching()
    phase = "start"
    basemap_job = None
    basemap_pool = None

    def settle_basemap():
        # Whatever happens to the build, the background publish finishes (or
        # fails) before anything else touches that master.
        nonlocal basemap_job
        if basemap_pool is not None:
            basemap_pool.shutdown(wait=True)
        basemap_job = None

    high = [0.0]

    def status(state, pct, detail):
        # One overall percentage for the whole build, which only moves
        # forward: each phase owns a slice of the bar (_SPAN), and reports
        # how far through its own slice it is.
        lo, hi = _SPAN[phase]
        overall = lo + (hi - lo) * max(0.0, min(100.0, float(pct))) / 100.0
        # Never backwards, whatever a tool's own counter does (tippecanoe
        # restarts its percentage for each pass over the data).
        overall = high[0] = max(high[0], overall)
        region_registry.update_status(rid, state, progress=round(overall, 1), detail=detail)

    def finish(name):
        region_registry.add_phase_done(rid, name)
        done.add(name)
        cancel.raise_if_cancelled()

    try:
        with _Heartbeat(rid):
            phase = "extract"
            if phase not in done:
                status("downloading", 0, "Checking disk space…")
                preflight_disk(bbox)
                from app.services import region_downloader
                region_downloader.extract_layers(
                    bbox, work, progress=lambda p, d: status("downloading", p, d), cancel=cancel,
                    # The detail is in already when only the terrain was lost.
                    terrain_only="basemap" in done)
                finish(phase)

            phase = "overlay"
            if phase not in done:
                status("trails", 0, "Fetching trail data…")
                # Ground already owned stays owned: an overlay rebuild must not
                # recompute it against areas built since, which were cut around it.
                owned = map_store.shape(job.get("owned")) or _ground_to_own(rid, bbox)
                part = work / "overlay.pmtiles"
                if owned is not None:
                    from app.routes.regions.thematic import build_overlay_part
                    build_overlay_part(owned, part, progress=lambda p, d: status("trails", p, d),
                                       cancel=cancel)
                region_registry.set_owned(rid, map_store.geojson(owned))
                finish(phase)

            size = sum(p.stat().st_size for p in work.glob("*.pmtiles"))

            # The basemap detail is published in a process of its own while
            # the terrain and contours are done here: separate files, and
            # neither waits on the other.
            src = work / "source.pmtiles"
            if "basemap" not in done and src.exists() and PARALLEL:
                import multiprocessing
                from concurrent.futures import ProcessPoolExecutor
                basemap_pool = ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("spawn"),
                                                   initializer=child_logging)
                basemap_job = basemap_pool.submit(map_store.publish, map_store.MASTER_BASEMAP, str(src))

            phase = "dem"
            if phase not in done:
                if (work / "dem.pmtiles").exists():
                    status("merging", 0, "Adding terrain…")
                    map_store.publish(map_store.MASTER_DEM, work / "dem.pmtiles",
                                      progress=lambda f: status("merging", f * 100, f"Adding terrain… {f:.0%}"))
                finish(phase)

            phase = "contours"
            if phase not in done:
                if map_store.master_path(map_store.MASTER_DEM).exists():
                    status("contours", 0, "Tracing contour lines…")
                    _build_contours(rid, bbox, work, cancel,
                                    lambda d, t: status("contours", d / max(t, 1) * 100, f"{d} / {t} tiles"))
                finish(phase)

            phase = "basemap"
            if phase not in done:
                if basemap_job is not None:
                    status("merging", 50, "Adding map detail…")
                    basemap_job.result()
                    settle_basemap()
                elif src.exists():
                    status("merging", 0, "Adding map detail…")
                    map_store.publish(map_store.MASTER_BASEMAP, src,
                                      progress=lambda f: status("merging", f * 90, f"Adding map detail… {f:.0%}"))
                status("merging", 95, "Indexing places…")
                _index_area("places", rid, bbox, cancel)
                status("merging", 97, "Indexing street corners…")
                _index_area("corners", rid, bbox, cancel)
                status("merging", 98, "Indexing addresses…")
                _index_area("addresses", rid, bbox, cancel)
                status("merging", 99, "Indexing address ranges…")
                _index_area("ranges", rid, bbox, cancel)
                finish(phase)

            phase = "publish"
            if phase not in done:
                status("merging", 0, "Adding trails…")
                part = work / "overlay.pmtiles"
                parcels = map_store.parcels_path(part)
                dest = map_store.area_dir(rid)
                dest.mkdir(parents=True, exist_ok=True)
                if part.exists() or parcels.exists():
                    # The new part covers all the ground this area owns, any
                    # handed over from removed neighbours included.
                    for old in [*dest.glob("overlay-from-*.pmtiles"),
                                *dest.glob("parcels-from-*.ndjson")]:
                        old.unlink()
                if part.exists():
                    shutil.move(str(part), dest / "overlay.pmtiles")
                if parcels.exists():
                    shutil.move(str(parcels), dest / parcels.name)
                (dest / "overlay.version").write_text(str(OVERLAY_VERSION))
                map_store.rebuild_overlay(cancel=cancel,
                                          progress_cb=lambda pct, detail=None: status("merging", pct, detail or "Adding trails…"))
                finish(phase)

        region_registry.update_status(rid, "installed", progress=100.0, detail=None,
                                      size_bytes=(size or None) if downloaded else None)
        region_registry.reset_phases(rid)
        shutil.rmtree(work, ignore_errors=True)
        map_store.write_reload_trigger()
        logger.info("Area %s (%s) installed", rid, job["name"])
    except download_cancel.DownloadCancelled:
        settle_basemap()
        logger.info("Area %s cancelled during %s", rid, phase)
        region_registry.update_status(rid, "cancelling", progress=0.0, detail="Cancelling…")
        teardown(region_registry.get(rid) or job)
    except Exception as e:
        settle_basemap()
        if cancel.cancelled() or download_cancel.is_cancel_requested(rid):
            # A cancel that killed a tool mid-run can surface as that tool's
            # failure rather than DownloadCancelled. Recorded as an error,
            # the area was left half-built with nothing to remove it.
            logger.info("Area %s cancelled during %s (%s)", rid, phase, e)
            teardown(region_registry.get(rid) or job)
            return
        logger.exception("Area %s failed during %s", rid, phase)
        region_registry.update_status(rid, "error", error=f"{_PHASE_LABEL.get(phase, phase)}: {e}")
        map_store.write_reload_trigger()
    finally:
        settle_basemap()
        cancel.stop_watching()


# Each phase's slice of the overall progress bar, by how long it takes.
_SPAN = {
    "start": (0, 0), "extract": (0, 30), "overlay": (30, 70), "dem": (70, 76),
    "contours": (76, 86), "basemap": (86, 92), "publish": (92, 100),
}

_PHASE_LABEL = {
    "start": "Could not start",
    "extract": "Downloading the map failed",
    "overlay": "Building trails failed",
    "dem": "Adding terrain failed",
    "contours": "Tracing contours failed",
    "basemap": "Adding map detail failed",
    "publish": "Adding trails failed",
}


def _ground_to_own(rid: int, bbox: list[float]):
    """This area's box minus what installed areas already cover, or None."""
    from shapely.geometry import box
    mine = box(*bbox)
    others = region_registry.coverage(exclude_id=rid)
    owned = mine if others is None else mine.difference(others)
    # Slivers from floating-point edges are not ground anyone can see.
    if owned.is_empty or owned.area < 1e-8:
        return None
    return owned


# One z12 tile is ~0.088° wide; half of one reaches the tiles bordering the
# box, so the seam between this area and its neighbours is retraced with
# terrain on both sides (it was traced from one side when the neighbour was
# built alone).
_CONTOUR_RING_DEG = 0.05


def _build_contours(rid, bbox, work: Path, cancel, progress) -> None:
    from app.services.contour_generator import build_contours_pmtiles
    w, s, e, n = bbox
    ring = _CONTOUR_RING_DEG
    out = work / "contours.pmtiles"
    out.unlink(missing_ok=True)
    build_contours_pmtiles(map_store.master_path(map_store.MASTER_DEM), out,
                           bbox=(w - ring, s - ring, e + ring, n + ring),
                           progress_cb=progress, cancel=cancel)
    if out.exists():
        map_store.publish(map_store.MASTER_CONTOURS, out)


def preflight_disk(bbox: list[float]) -> None:
    """Refuse a build the disk cannot hold, before downloading any of it.

    A full disk halfway through a merge used to fail with whatever the tool
    printed, after minutes of work (audit F22). A publish writes the new master
    beside the old one, so the biggest master counts too.
    """
    data = map_store.data_dir()
    try:
        from app.routes.regions.crud import estimate_bytes
        need = int(estimate_bytes(bbox) * 1.6)
    except Exception:
        logger.info("Could not size the area before building; skipping the disk check")
        return
    largest = max((map_store.master_path(n).stat().st_size
                   for n in (*map_store.AREA_INDEPENDENT, map_store.MASTER_OVERLAY)
                   if map_store.master_path(n).exists()), default=0)
    need += largest + (1 << 30)
    free = shutil.disk_usage(data).free
    if free < need:
        raise RuntimeError(
            f"Not enough disk space on the server: this area needs about {need / 1e9:.1f} GB "
            f"free and {free / 1e9:.1f} GB is")


# ── Running map work in a process of its own ─────────────────────────────────
#
# A build used to run on a thread of the uvicorn worker that held the queue,
# and that cost the worker itself. uvicorn pings each worker every few seconds
# and kills one that does not answer in five; a build that held the GIL in C
# (a large geometry, a big JSON document) or was pushed into swap by its tools
# could not answer, so the worker died — the web requests it was serving with
# it — and the build counted a failed attempt. On a small server memory was
# worse: the build's peak stayed in the long-lived worker after it finished,
# and when memory ran out the kernel could pick the web server or PostgreSQL.
#
# So each job runs in a child of its own (machine.run_in_child), which takes
# its tools with it when it ends, dies with the worker that started it, and
# is the first thing the kernel kills when memory runs out: running out of
# memory costs one build attempt and nothing more.

#: The child running now: (process, job), for stop().
_child: tuple | None = None


def _in_child(fn, *args) -> int:
    """Run module-level `fn(*args)` in a child process (machine.run_in_child);
    its exit code. Called on the queue's own thread, which lives as long as
    the worker: the child's death signal is tied to the thread that started it.
    """
    from app.services import machine
    global _child

    def started(proc):
        global _child
        _child = (proc, args[0] if args else None)
    try:
        return machine.run_in_child(fn, *args, started=started)
    finally:
        _child = None


def stop() -> None:
    """At shutdown: end the running job, and do not count it as an attempt.

    A restart is not the build failing. Counted, three restarts during one
    long build (an update, a crash elsewhere) stopped it for good.
    """
    running = _child
    if running is None:
        return
    proc, job = running
    from app.services import machine
    machine.end_child(proc)
    if job and job.get("status") not in _TEARDOWN_STATUSES:
        region_registry.forgive_attempt(job["id"])
    logger.info("Map job for area %s stopped for shutdown; it resumes on start", job and job["id"])


# ── Parallel work ────────────────────────────────────────────────────────────

def child_logging() -> None:
    """A spawned process starts with no logging set up; give it the server's."""
    import logging
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(levelname)s: %(message)s")


def _start_parallel(calls: list[tuple]):
    """Run (function, *args) calls in separate processes; returns at once, and
    calling the result waits for them all (raising any failure).

    The masters are separate files, so rewriting several at once is safe, and
    each rewrite is Python-bound — threads would share one core under the GIL.
    Spawned rather than forked: this runs on a thread of a multi-threaded
    server, where a fork can inherit a lock some other thread held.
    """
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor
    if not calls:
        return lambda: []
    if not PARALLEL:
        results = [fn(*args) for fn, *args in calls]
        return lambda: results
    pool = ProcessPoolExecutor(max_workers=len(calls), mp_context=multiprocessing.get_context("spawn"),
                               initializer=child_logging)
    futures = [pool.submit(fn, *args) for fn, *args in calls]

    def wait():
        try:
            return [f.result() for f in futures]
        finally:
            pool.shutdown(wait=True)
    return wait


# ── Teardown ─────────────────────────────────────────────────────────────────

def teardown(job: dict) -> None:
    """Remove an area: its tiles no other area needs, and its overlay ground."""
    rid = job["id"]
    try:
        with _Heartbeat(rid):
            region_registry.update_status(rid, job["status"] if job["status"] in _TEARDOWN_STATUSES
                                          else "deleting", progress=10.0, detail="Removing…")
            area = region_registry.region_geom(job)
            remaining = region_registry.coverage(exclude_id=rid, include_partial=True)
            # The three tile masters at once, each in its own process, while
            # the overlay is rebuilt here: nothing of one waits on the others.
            drops = _start_parallel([(map_store.drop_area, name, area, remaining)
                                     for name in map_store.AREA_INDEPENDENT
                                     if map_store.master_path(name).exists()])
            try:
                parts = map_store.overlay_parts(rid)
                if parts:
                    region_registry.update_status(rid, job["status"], progress=50.0,
                                                  detail="Rebuilding trails for neighbouring areas…")
                    _hand_over_ground(job, remaining)
                shutil.rmtree(map_store.area_dir(rid), ignore_errors=True)
                map_store.rebuild_overlay()
            finally:
                drops()
            drop_pois(area, remaining)
            from app.services.street_junctions import drop_junctions
            drop_junctions(area, remaining)
            from app.services.street_addresses import drop_addresses
            drop_addresses(area, remaining)
            from app.services.address_ranges import drop_ranges
            drop_ranges(area, remaining)
            shutil.rmtree(map_store.work_dir(rid), ignore_errors=True)
        region_registry.mark_deleted(rid)
        map_store.write_reload_trigger()
        logger.info("Area %s (%s) removed", rid, job.get("name"))
    except Exception as e:
        logger.exception("Removing area %s failed", rid)
        region_registry.update_status(
            rid, "error", error=f"Removing this area failed: {e} — try removing it again")


def _hand_over_ground(job: dict, remaining) -> None:
    """Rebuild the overlay for ground this area owned that others still cover.

    Its part held every trail on that ground; the areas that also cover it
    hold none (they were cut around it). The regained ground goes to the oldest
    of them, as an extra part, before this area's part is removed — so if the
    rebuild fails, nothing has been lost yet.
    """
    if remaining is None:
        return
    owned = map_store.shape(job.get("owned")) or region_registry.region_geom(job)
    regained = owned.intersection(remaining)
    if regained.is_empty or regained.area < 1e-8:
        return
    heirs = [r for r in region_registry.list_active()
             if r["status"] == "installed" and r["id"] != job["id"]
             and region_registry.region_geom(r).intersects(regained)]
    if not heirs:
        return
    heir = min(heirs, key=lambda r: r["id"])
    from app.routes.regions.thematic import build_overlay_part
    dest = map_store.area_dir(heir["id"])
    dest.mkdir(parents=True, exist_ok=True)
    part = dest / f"overlay-from-{job['id']}.pmtiles"
    build_overlay_part(regained, part)
    heir_owned = map_store.shape(heir.get("owned"))
    region_registry.set_owned(
        heir["id"], map_store.geojson(regained if heir_owned is None else heir_owned.union(regained)))


# ── One-time: per-area parts → masters only ──────────────────────────────────

def migrate_legacy_parts() -> None:
    """Delete the per-area copies of the area-independent layers.

    Before masters-only, every area kept source/dem/contours files beside the
    masters that were assembled from them — a full second copy of the map. The
    masters already hold those tiles, so the copies are simply removed. Areas
    keep their overlay part, and get `owned` set to their own shape (they never
    overlapped: older versions merged overlapping areas into one).
    Idempotent; cheap when there is nothing left to do.
    """
    root = map_store.data_dir() / "regions"
    if not root.exists():
        return
    masters_present = all(map_store.master_path(n).exists()
                          for n in (map_store.MASTER_BASEMAP,))
    rows = {r["id"]: r for r in region_registry.list_active()}
    for d in root.iterdir():
        if not d.is_dir() or not d.name.isdigit():
            continue
        rid = int(d.name)
        row = rows.get(rid)
        if row is None:
            # A directory no area owns (a cancel used to leave these behind).
            if not any(d.glob("overlay*.pmtiles")):
                shutil.rmtree(d, ignore_errors=True)
            continue
        if row["status"] != "installed":
            continue
        legacy = [d / f for f in ("source.pmtiles", "dem.pmtiles", "contours.pmtiles")]
        if any(p.exists() for p in legacy) and masters_present:
            for p in legacy:
                p.unlink(missing_ok=True)
            logger.info("Area %s: removed per-area copies now held only by the masters", rid)
        if row.get("owned") is None:
            region_registry.set_owned(rid, map_store.geojson(region_registry.region_geom(row)))


def upgrade_overlays() -> None:
    """Queue an overlay-only rebuild for installed areas built before OVERLAY_VERSION."""
    for r in region_registry.list_active():
        if r["status"] != "installed":
            continue
        marker = map_store.area_dir(r["id"]) / "overlay.version"
        try:
            built = int(marker.read_text())
        except (OSError, ValueError):
            built = 1
        if built >= OVERLAY_VERSION:
            continue
        if r.get("owned") is None:
            region_registry.set_owned(r["id"], map_store.geojson(region_registry.region_geom(r)))
        region_registry.reset_phases(r["id"])
        for phase in ("extract", "dem", "contours", "basemap"):
            region_registry.add_phase_done(r["id"], phase)
        region_registry.update_status(r["id"], "queued", progress=0.0,
                                      detail="Updating trails and public lands…")
        logger.info("Area %s: rebuilding its overlay (built by version %s, now %s)",
                    r["id"], built, OVERLAY_VERSION)


def drop_pois(area, remaining) -> int:
    """Remove the places an area's build indexed, except where another area
    still covers them.

    Only the places an area's build indexed — from its OSM data ('osm_poi')
    and its basemap ('pois', 'places'); GNIS and Natural Earth are global imports, kept
    everywhere. Left behind,
    a removed area's places went on appearing as map icons and search results
    over ground with no map under them.
    """
    from shapely.geometry import Point
    from shapely.prepared import prep

    from app.database import SessionLocal
    w, s, e, n = area.bounds
    inside = prep(area)
    keep = prep(remaining) if remaining is not None and not remaining.is_empty else None
    db = SessionLocal()
    try:
        rows = db.execute(text(
            "SELECT id, lng, lat FROM poi_search WHERE source IN ('osm_poi', 'pois', 'places') "
            "AND point(lng, lat) <@ box(point(:w, :s), point(:e, :n))"),
            {"w": w, "s": s, "e": e, "n": n}).fetchall()
        doomed = [r.id for r in rows
                  if inside.covers(Point(r.lng, r.lat)) and not (keep and keep.covers(Point(r.lng, r.lat)))]
        for i in range(0, len(doomed), 5000):
            db.execute(text("DELETE FROM poi_search WHERE id = ANY(:ids)"), {"ids": doomed[i:i + 5000]})
        db.commit()
        if doomed:
            logger.info("Removed %d places indexed for a removed area", len(doomed))
        return len(doomed)
    finally:
        db.close()


_orphans_swept = False


def sweep_orphan_pois() -> None:
    """Once per process: places left by areas removed before drop_pois existed."""
    global _orphans_swept
    if _orphans_swept:
        return
    _orphans_swept = True
    from shapely.geometry import box
    try:
        drop_pois(box(-180, -90, 180, 90), region_registry.coverage(include_partial=True))
    except Exception:
        logger.exception("Sweeping orphaned places failed")


def _build_corners(bbox, cancel):
    from app.services.street_junctions import build_for_area
    return build_for_area(bbox, cancel=cancel)


def _build_addresses(bbox, cancel):
    from app.services.street_addresses import build_for_area
    return build_for_area(bbox, cancel=cancel)


def _build_ranges(bbox, cancel):
    from app.services.address_ranges import build_for_area
    return build_for_area(bbox, cancel=cancel)


def _build_places(bbox, cancel):
    from app.services.poi_indexer import index_area
    return index_area(bbox, cancel=cancel)


# What each installed area keeps indexed in the database beside its map, so
# search can find it: name → (version, builder). An area's directory holds a
# `<name>.version` marker for each index it has; bumping a version here
# rebuilds that index for every area, one area a pass (backfill_area_indexes).
# A builder returns the count stored, or None when its input could not be had.
# In the order the backfill takes them: places first, because they need
# nothing but the master on disk, while the others may have to fetch an
# extract, or the Census Bureau's files, again.
AREA_INDEXES = {
    # The basemap's places (cafes, parks, fuel…), from the master's detail
    # (poi_indexer.index_area). Version 1 is the first kept per area: before
    # it, a restart emptied them (see index_area).
    "places": (1, _build_places),
    # Street corners, from the extracts' named roads (street_junctions).
    "corners": (1, _build_corners),
    # House numbers, from the extracts' addresses files (street_addresses).
    "addresses": (1, _build_addresses),
    # The house numbers along each block of each street, from the Census
    # Bureau's address ranges for the counties the area touches
    # (address_ranges, tiger). An area outside the United States has none
    # and fetches nothing.
    "ranges": (1, _build_ranges),
}
# (index, area) pairs that failed in this process: when each is tried again,
# and how long it was left. Not each poll, which comes every few seconds, so
# a missing extract fetched on each would never let the server rest. Not
# never either: an area with an index missing reads as still indexing to
# every phone (endpoints._indexes_pending), which fetches the area's places
# again on each launch until it is done, and a fetch that failed once
# (census.gov down for an afternoon) used to wait for a restart. An hour
# after the first failure, then twice as long each time, a day at most.
_index_failed: dict[tuple[str, int], tuple[float, float]] = {}
_RETRY_FIRST_S = 3600
_RETRY_MOST_S = 86400


def _index_marker(name: str, rid: int) -> Path:
    return map_store.area_dir(rid) / f"{name}.version"


def _index_current(name: str, rid: int) -> bool:
    marker = _index_marker(name, rid)
    return marker.exists() and marker.read_text().strip() == str(AREA_INDEXES[name][0])


def _index_area(name: str, rid: int, bbox, cancel=None) -> bool:
    """Build one of the area's search indexes, best effort.

    Search is a convenience on top of the map, so an index failing never
    fails the area: the marker is left unwritten and backfill_area_indexes
    tries again on a later pass.
    """
    version, build = AREA_INDEXES[name]
    try:
        count = build(bbox, cancel)
    except download_cancel.DownloadCancelled:
        raise
    except Exception:
        logger.exception("Area %s: indexing its %s failed", rid, name)
        return False
    if count is None:
        return False
    marker = _index_marker(name, rid)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(str(version))
    logger.info("Area %s: %d %s indexed", rid, count, name)
    return True


def _backfill_one(name: str, rid: int, bbox: list[float]) -> None:
    if not _index_area(name, rid, bbox):
        raise SystemExit(1)


#: Which database the area index markers describe (_markers_follow_database).
INDEX_DATABASE = "area-indexes.database"
_database_checked = False


def _database_identity(conn) -> str:
    """The Postgres cluster and the database in it. Both change when the
    database is made again: a fresh volume, or tracks-restore, which drops
    the database and creates it anew."""
    oid = conn.execute(text(
        "SELECT oid FROM pg_database WHERE datname = current_database()")).scalar()
    try:
        # Superusers only, which the server's own role is on both stacks
        # (initdb -U tracks, the postgres image's POSTGRES_USER); the OID
        # alone still tells a recreated database apart.
        cluster = conn.execute(text("SELECT system_identifier FROM pg_control_system()")).scalar()
    except Exception:
        cluster = "?"
    return f"{cluster}/{oid}"


def _markers_follow_database(conn) -> None:
    """Forget the area index markers when the database is not the one they
    were written against.

    The markers live on disk with the maps; the rows they stand for live in
    Postgres. A database made again under the same map files (a lost volume
    on a new machine, a restore from an older backup) left every marker
    saying "indexed" over tables with none of those rows, and search found
    nothing in the areas while the map showed them. Once a process: the
    database does not change under a running server.

    An install from before this file adopts the database it finds rather
    than indexing every area again on its first start after the update.
    """
    global _database_checked
    if _database_checked or not map_store.data_dir().is_dir():
        return
    _database_checked = True
    now = _database_identity(conn)
    stamp = map_store.data_dir() / INDEX_DATABASE
    try:
        was = stamp.read_text().strip()
    except OSError:
        was = None
    if was == now:
        return
    if was is not None:
        root = map_store.data_dir() / "regions"
        gone = 0
        for name in AREA_INDEXES:
            for marker in root.glob(f"*/{name}.version"):
                marker.unlink(missing_ok=True)
                gone += 1
        logger.warning("The database is not the one the areas were indexed in: "
                       "indexing them again (%d markers cleared)", gone)
    stamp.write_text(now)


def backfill_area_indexes() -> None:
    """One missing or outdated area index a pass, after the queue is empty.

    Areas installed before an index existed (or before its version changed)
    lack it. One a pass, so a new download never waits behind a backfill of
    every area.
    """
    areas = [r for r in region_registry.list_active() if r["status"] == "installed"]
    now = time.time()
    for name in AREA_INDEXES:
        for r in areas:
            rid = r["id"]
            failed = _index_failed.get((name, rid))
            if (failed and now < failed[0]) or _index_current(name, rid):
                continue
            bbox = list(region_registry.region_geom(r).bounds)
            logger.info("Area %s: indexing its %s", rid, name)
            ok = (_in_child(_backfill_one, name, rid, bbox) == 0) if PARALLEL \
                else _index_area(name, rid, bbox)
            if ok and name == "places":
                # The basemap's places are drawn from the places archive too,
                # which the child could not rebuild (see run).
                from app.services import poi_tiles
                poi_tiles.request_rebuild()
            if ok:
                _index_failed.pop((name, rid), None)
            else:
                wait = min(failed[1] * 2, _RETRY_MOST_S) if failed else _RETRY_FIRST_S
                _index_failed[(name, rid)] = (time.time() + wait, wait)
                logger.info("Area %s: its %s tried again in %d min", rid, name, wait // 60)
            return


def refresh_search_words() -> None:
    """Rebuild the words search corrects typing against, when the places or
    streets have changed (search_words). Best effort, like the indexes it
    follows: without it, search still finds names typed right."""
    from app.database import SessionLocal
    from app.services import search_words
    db = SessionLocal()
    try:
        search_words.refresh_if_changed(db)
    except Exception:
        db.rollback()
        logger.exception("Rebuilding the search words failed")
    finally:
        db.close()


def recover_missing_masters() -> None:
    """Areas whose tiles are gone from disk go back in the queue.

    The masters are the only copy now, so a volume restored without them (or a
    master deleted by hand) leaves installed areas with nothing behind them.
    They are rebuilt from their boxes — the old answer, marking them failed for
    someone to notice and re-download one by one, assumed per-area copies the
    masters could be reassembled from. Contours alone missing are retraced from
    master_dem without re-downloading anything; the trails are merged again
    from the areas' own parts; terrain missing is fetched again, alone. The public lands are rebuilt
    from the areas' parcel files when they were not built from the ones there
    now (map_store.ensure_publiclands): a rebuild that failed, or a removed
    master.
    """
    map_store.ensure_publiclands()
    installed = [r for r in region_registry.list_active() if r["status"] == "installed"]
    if not installed:
        return
    if not map_store.master_path(map_store.MASTER_BASEMAP).exists():
        logger.warning("Map detail archive missing — queuing %d area(s) to build again", len(installed))
        for r in installed:
            region_registry.reset_phases(r["id"])
            region_registry.update_status(r["id"], "queued", progress=0.0,
                                          detail="Map files were missing — downloading again…")
        return
    global _remerge_failed, _low_contours_tried
    parts = tuple(map_store.overlay_parts())
    if (parts and parts != _remerge_failed
            and not map_store.master_path(map_store.MASTER_OVERLAY).exists()):
        # Each area keeps its own part of the trails, so the master is merged
        # again from those; nothing is downloaded. Not again from the same
        # parts once that failed: this runs on every pass of the queue.
        logger.warning("Trails archive missing — merging it again from the areas' parts")
        _remerge_failed = None if _remerged() else parts
    dem = map_store.master_path(map_store.MASTER_DEM)
    contours = map_store.master_path(map_store.MASTER_CONTOURS)
    if settings.dem_source_url and not dem.exists():
        # Terrain is kept nowhere else, so each area fetches its own again;
        # its map detail, trails and places are in place and are left be.
        logger.warning("Terrain archive missing — queuing %d area(s) to fetch it again", len(installed))
        for r in installed:
            region_registry.reset_phases(r["id"])
            for phase in ("overlay", "basemap", "publish",
                          *(("contours",) if contours.exists() else ())):
                region_registry.add_phase_done(r["id"], phase)
            region_registry.update_status(r["id"], "queued", progress=0.0,
                                          detail="Terrain files were missing — downloading again…")
        return
    if dem.exists() and not contours.exists():
        logger.warning("Contours missing — tracing them again from the terrain")
        if PARALLEL:
            _in_child(_retrace_contours, str(dem), str(contours))
        else:
            _retrace_contours(str(dem), str(contours))
    elif dem.exists() and not _low_contours_tried and _contour_zooms_missing(contours):
        # Once a process: this runs on every pass of the queue, and terrain
        # with nothing at those zooms would be read through each time.
        _low_contours_tried = True
        logger.warning("Contours start after z%d — tracing the zooms before", _contour_min_zoom())
        if PARALLEL:
            _in_child(_trace_missing_contour_zooms, str(dem), str(contours))
        else:
            _trace_missing_contour_zooms(str(dem), str(contours))


#: The overlay parts a re-merge of master_overlay last failed on, if it did.
_remerge_failed: tuple | None = None
#: Whether this process has traced the contour zooms an older install lacks.
_low_contours_tried = False


def _remerge_overlay() -> None:
    map_store.rebuild_overlay()
    map_store.write_reload_trigger()


def _remerged() -> bool:
    """Whether the re-merge went through. In a child, a failure is its exit
    code; here, its exception."""
    if PARALLEL:
        return _in_child(_remerge_overlay) == 0
    try:
        _remerge_overlay()
    except Exception:
        logger.exception("Merging the trails again failed")
        return False
    return True


def _retrace_contours(dem: str, contours: str) -> None:
    from app.services.contour_generator import build_contours_pmtiles
    with _contour_progress("Tracing contours again") as progress:
        build_contours_pmtiles(Path(dem), Path(contours), progress_cb=progress)
    map_store.write_reload_trigger()


@contextmanager
def _contour_progress(doing: str):
    """Show a startup trace in the map's progress pill.

    It runs with no area being downloaded, so the areas' progress has
    nothing to say, and nothing showed while a large server traced for
    minutes. The global tracker is the one every worker reads, from a file,
    which a child process (`_in_child`) can write too.
    """
    tracker = global_download_tracker
    tracker.start("contours")

    def progress(done: int, total: int) -> None:
        pct = 100.0 * done / max(1, total)
        tracker.set_progress("contours", pct, f"{doing}… {pct:.0f}%")

    try:
        yield progress
    except BaseException as e:
        tracker.fail("contours", str(e) or type(e).__name__)
        raise
    tracker.complete("contours")


def _contour_min_zoom() -> int:
    from app.services.contour_generator import CONTOUR_MIN_ZOOM
    return CONTOUR_MIN_ZOOM


def _contour_zooms_missing(contours: Path) -> bool:
    """Whether the contours were traced from a later zoom than they start at
    now (CONTOUR_MIN_ZOOM moved down), as every install's were before z8."""
    if not contours.exists():
        return False
    try:
        return int(tile_archives.header(contours).get("min_zoom", 0)) > _contour_min_zoom()
    except Exception:
        logger.exception("Reading the contours' header failed")
        return False


def _trace_missing_contour_zooms(dem: str, contours: str) -> None:
    """Trace only the zooms an older install's contours lack and merge them
    in: the rest are what a whole retrace would make again, and a whole
    retrace of a large server takes hours where the low zooms take minutes
    (each zoom down is a quarter of the tiles of the one above)."""
    from app.services.contour_generator import build_contours_pmtiles
    first = int(tile_archives.header(Path(contours)).get("min_zoom", 0))
    part = Path(contours).with_name("contours-low.pmtiles")
    part.unlink(missing_ok=True)
    try:
        with _contour_progress("Adding low-zoom contours") as progress:
            build_contours_pmtiles(Path(dem), part, min_zoom=_contour_min_zoom(), max_zoom=first - 1,
                                   progress_cb=progress)
        if part.exists():
            map_store.publish(map_store.MASTER_CONTOURS, part)
            map_store.write_reload_trigger()
    finally:
        part.unlink(missing_ok=True)


def wait_idle(timeout: float = 30.0) -> bool:
    """For tests and the reset route: drain the queue in this thread."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        drain()
        if next_job() is None:
            return True
        time.sleep(0.2)
    return False
