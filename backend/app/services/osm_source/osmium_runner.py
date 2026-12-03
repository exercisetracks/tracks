# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Download, slim-filter, and bbox-clip OSM data via the ``osmium`` CLI.

This is the disk/subprocess layer shared by both region-build paths:
  * ``_run_osmium`` — run an osmium subcommand, optionally killable via a
    download cancel token.
  * ``ensure_source`` — on first use, download the covering Geofabrik extract and
    immediately ``osmium tags-filter`` it down to the slim feature set we render,
    caching that PBF (the raw download is discarded). Subsequent calls hit cache.
  * ``_extract_region`` — ``osmium extract`` the exact bbox from the slim source
    into a tiny temp PBF for downstream parsing/export.
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import threading
from pathlib import Path

import httpx

from app.services.osm_source.config import (
    TAGS_FILTER_EXPR, USER_AGENT, _osm_dir, logger, osmium_available, tags_filter_stamp,
)
from app.services.osm_source.geofabrik import find_extract

# One lock per cached extract key, so concurrent builders for the same region
# don't download/filter it twice while still allowing different extracts to run
# in parallel.
_source_locks: dict[str, threading.Lock] = {}
_source_locks_guard = threading.Lock()


def _lock_for(key: str) -> threading.Lock:
    with _source_locks_guard:
        lock = _source_locks.get(key)
        if lock is None:
            lock = _source_locks[key] = threading.Lock()
        return lock


# osmium reads ahead into queues of decoded blocks, per input file. With its
# defaults, merging ten state extracts held 1.3 GB in those queues; at two
# blocks each it held 372 MB and wrote the same file, a few seconds slower.
# libosmium reads these at run time, so pyosmium takes them from os.environ.
OSMIUM_QUEUES = {"OSMIUM_MAX_INPUT_QUEUE_SIZE": "2", "OSMIUM_MAX_OSMDATA_QUEUE_SIZE": "2",
                 "OSMIUM_MAX_OUTPUT_QUEUE_SIZE": "2"}


def _osmium_env() -> dict:
    return {**os.environ, **OSMIUM_QUEUES}


def _run_osmium(args: list[str], timeout: int = 1800, cancel=None) -> bool:
    """Run an osmium subcommand. Returns True on success, False on failure.

    With ``cancel`` (a download_cancel.CancelToken) the run is killable: the
    process is registered so the cancel watcher can terminate it, and a
    cancel-kill raises DownloadCancelled instead of returning False.
    """
    if cancel is None:
        try:
            subprocess.run(["osmium", *args], check=True, timeout=timeout, env=_osmium_env(),
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            return True
        except subprocess.CalledProcessError as exc:
            logger.warning("osmium %s failed: %s", args[0] if args else "?",
                           (exc.stderr or b"").decode("utf-8", "replace")[:400])
        except Exception as exc:
            logger.warning("osmium %s error: %s", args[0] if args else "?", exc)
        return False

    from app.services.download_cancel import DownloadCancelled
    proc = subprocess.Popen(["osmium", *args], stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE, env=_osmium_env())
    cancel.add_proc(proc)
    try:
        _, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        logger.warning("osmium %s timed out", args[0] if args else "?")
        return False
    finally:
        cancel.discard_proc(proc)
    if cancel.cancelled():
        raise DownloadCancelled()
    if proc.returncode != 0:
        logger.warning("osmium %s failed: %s", args[0] if args else "?",
                       (err or b"").decode("utf-8", "replace")[:400])
        return False
    return True


# A cached extract older than this is refreshed in the background; builds keep
# using it meanwhile (OSM changes slowly, a download should not wait on it).
REFRESH_AFTER_S = 30 * 24 * 3600
_DOWNLOAD_TIMEOUT = httpx.Timeout(connect=30.0, read=120.0, write=60.0, pool=30.0)
_DOWNLOAD_TRIES = 4


def ensure_source(bbox: tuple[float, float, float, float], cancel=None,
                  progress=None) -> Path | None:
    """A slim, tag-filtered PBF covering ``bbox`` — one extract, or several
    merged when the box crosses a border (geofabrik.find_cover). None on any
    failure. ``progress(detail, fraction)`` hears about first-time downloads.
    """
    from app.services.osm_source.geofabrik import find_cover
    if not osmium_available():
        logger.warning("osmium not installed — falling back to Overpass")
        return None
    cover = find_cover(bbox)
    if not cover:
        return None
    slims = []
    for extract_id, url in cover:
        slim = ensure_extract(extract_id, url, cancel=cancel, progress=progress)
        if slim is None:
            return None
        slims.append(slim)
    return slims[0] if len(slims) == 1 else slims


def ensure_extract(extract_id: str, url: str, cancel=None, progress=None) -> Path | None:
    """One Geofabrik extract, downloaded and slimmed once, then cached."""
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", extract_id)
    slim = _osm_dir() / f"{safe}.filtered.osm.pbf"
    with _lock_for(safe):
        if slim.exists() and slim.stat().st_size > 0:
            import time
            if (time.time() - slim.stat().st_mtime > REFRESH_AFTER_S
                    or _stamp_of(slim) != tags_filter_stamp()):
                # Old, or filtered for less than is drawn now: the copy here
                # serves until the fresh one lands.
                _refresh_later(extract_id, url, slim)
            return slim
        return _fetch_and_slim(extract_id, url, slim, cancel=cancel, progress=progress)


def _stamp_path(slim: Path) -> Path:
    return slim.with_name(slim.name + ".filter")


def _stamp_of(slim: Path) -> str | None:
    """The filter a slim extract was made with; None for one made before stamps."""
    try:
        return _stamp_path(slim).read_text().strip()
    except OSError:
        return None


_refreshing: set[str] = set()


def _refresh_later(extract_id: str, url: str, slim: Path) -> None:
    """Fetch a fresh copy in the background; the old one serves until it lands."""
    if extract_id in _refreshing:
        return
    _refreshing.add(extract_id)

    def run():
        try:
            fresh = slim.with_name(slim.name.replace(".filtered.", ".refresh."))
            if _fetch_and_slim(extract_id, url, fresh) is not None:
                fresh.replace(slim)
                _stamp_path(fresh).replace(_stamp_path(slim))
                logger.info("Refreshed OSM extract %s", extract_id)
        except Exception:
            logger.exception("Refreshing OSM extract %s failed", extract_id)
        finally:
            _refreshing.discard(extract_id)

    threading.Thread(target=run, daemon=True, name=f"osm-refresh-{extract_id}").start()


def _fetch_and_slim(extract_id: str, url: str, slim: Path, cancel=None, progress=None) -> Path | None:
    from app.services.download_cancel import DownloadCancelled
    safe = slim.name.split(".")[0]
    raw = _osm_dir() / f"{safe}.raw.osm.pbf"
    try:
        _download_resumable(url, raw, extract_id, cancel=cancel, progress=progress)
    except DownloadCancelled:
        raise
    except Exception as exc:
        # The partial file stays: the next attempt resumes it.
        logger.warning("Geofabrik download failed (%s): %s", extract_id, exc)
        return None

    logger.info("Filtering %s (%.0f MB) → slim PBF …", extract_id, raw.stat().st_size / 1e6)
    if progress:
        progress(f"Preparing {extract_id} trail data…", 1.0)
    tmp = slim.with_suffix(".tmp.pbf")
    try:
        ok = _run_osmium(["tags-filter", "-O", "-o", str(tmp), str(raw),
                          *TAGS_FILTER_EXPR], cancel=cancel)
    except DownloadCancelled:
        tmp.unlink(missing_ok=True)
        raise
    if ok and tmp.exists():
        _slim_roads(raw, roads_path(slim), cancel=cancel)
        _slim_addresses(raw, addresses_path(slim), cancel=cancel)
    raw.unlink(missing_ok=True)
    if not ok or not tmp.exists():
        tmp.unlink(missing_ok=True)
        return None
    tmp.replace(slim)
    _stamp_path(slim).write_text(tags_filter_stamp())
    logger.info("Cached slim extract %s (%.0f MB)", extract_id, slim.stat().st_size / 1e6)
    return slim


def roads_path(slim: Path) -> Path:
    """The named-roads file kept beside an extract's slim trail file."""
    return slim.with_name(slim.name.replace(".filtered.osm.pbf", ".roads.osm.pbf"))


def _slim_roads(raw: Path, roads: Path, cancel=None) -> None:
    """Keep the streets people name corners by, from the raw extract, while it
    is still on disk.

    The trail file drops residential, secondary and primary roads (the trail
    map never draws them), which left the corner index almost all rural:
    "Maple and Broadway" needs Broadway. A second streaming filter here costs
    one more pass over a file already being read, where keeping the raw
    extract, or widening the trail filter and so rebuilding every map, would
    cost far more. Best effort: an area without it still builds, with no
    corners.
    """
    from app.services.street_junctions import NAMED_ROAD_TYPES
    from app.services.download_cancel import DownloadCancelled
    tmp = roads.with_suffix(".tmp.pbf")
    try:
        ok = _run_osmium(["tags-filter", "-O", "-o", str(tmp), str(raw),
                          "w/highway=" + ",".join(sorted(NAMED_ROAD_TYPES))], cancel=cancel)
    except DownloadCancelled:
        tmp.unlink(missing_ok=True)
        raise
    if ok and tmp.exists():
        tmp.replace(roads)
        logger.info("Cached named roads %s (%.0f MB)", roads.name, roads.stat().st_size / 1e6)
    else:
        tmp.unlink(missing_ok=True)
        logger.warning("Filtering named roads into %s failed; no corners from it", roads.name)


def addresses_path(slim: Path) -> Path:
    """The addresses file kept beside an extract's slim trail file."""
    return slim.with_name(slim.name.replace(".filtered.osm.pbf", ".addresses.osm.pbf"))


# Everything carrying a house number: a house's node, or its building's
# outline. tags-filter keeps the nodes a way uses, so an outline's position
# can be worked out from the file alone. Interpolation lines are not kept:
# their two ends are ordinary numbered nodes, and the search estimates a
# number between two neighbours whether or not a line joins them
# (routes/poi/addresses.py).
ADDRESS_FILTER_EXPR = ["nw/addr:housenumber"]


def _slim_addresses(raw: Path, out: Path, cancel=None) -> None:
    """Keep the addresses from the raw extract, as the roads are kept: the
    trail file never had them, and "123 Maple Street" needs them. Best
    effort: an area without it still builds, with no address search."""
    from app.services.download_cancel import DownloadCancelled
    tmp = out.with_suffix(".tmp.pbf")
    try:
        ok = _run_osmium(["tags-filter", "-O", "-o", str(tmp), str(raw), *ADDRESS_FILTER_EXPR],
                         cancel=cancel)
    except DownloadCancelled:
        tmp.unlink(missing_ok=True)
        raise
    if ok and tmp.exists():
        tmp.replace(out)
        logger.info("Cached addresses %s (%.0f MB)", out.name, out.stat().st_size / 1e6)
    else:
        tmp.unlink(missing_ok=True)
        logger.warning("Filtering addresses into %s failed; no address search from it", out.name)


def _ensure_beside(bbox, path_of, cancel=None, progress=None) -> list[Path]:
    """The file `path_of(slim)` of every extract covering ``bbox``.

    An extract cached before that file existed is fetched again (the raw
    file is gone), which brings its trail file and the other files beside it
    up to date as well. Empty when any could not be had: an index built from
    part of an area would look complete.
    """
    from app.services.osm_source.geofabrik import find_cover
    if not osmium_available():
        return []
    files = []
    for extract_id, url in find_cover(bbox) or []:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", extract_id)
        slim = _osm_dir() / f"{safe}.filtered.osm.pbf"
        with _lock_for(safe):
            if not path_of(slim).exists():
                _fetch_and_slim(extract_id, url, slim, cancel=cancel, progress=progress)
        if not path_of(slim).exists():
            return []
        files.append(path_of(slim))
    return files


def ensure_roads(bbox: tuple[float, float, float, float], cancel=None, progress=None) -> list[Path]:
    """The named-roads files of every extract covering ``bbox``."""
    return _ensure_beside(bbox, roads_path, cancel=cancel, progress=progress)


def ensure_addresses(bbox: tuple[float, float, float, float], cancel=None, progress=None) -> list[Path]:
    """The addresses files of every extract covering ``bbox``."""
    return _ensure_beside(bbox, addresses_path, cancel=cancel, progress=progress)


def _download_resumable(url: str, dest: Path, label: str, cancel=None, progress=None) -> None:
    """Download to ``dest`` (via ``dest.part``), resuming with Range after a
    dropped connection and across restarts.

    It used to be one stream with no timeout at all: a stalled connection hung
    the build forever where no cancel could reach it, and any failure threw
    away everything fetched so far (audit F21).
    """
    from app.services.download_cancel import DownloadCancelled
    part = dest.with_name(dest.name + ".part")
    last_error = None
    for attempt in range(_DOWNLOAD_TRIES):
        have = part.stat().st_size if part.exists() else 0
        headers = {"User-Agent": USER_AGENT}
        if have:
            headers["Range"] = f"bytes={have}-"
        try:
            with httpx.stream("GET", url, headers=headers, timeout=_DOWNLOAD_TIMEOUT,
                              follow_redirects=True) as r:
                if r.status_code == 416:      # already complete
                    break
                r.raise_for_status()
                if have and r.status_code != 206:
                    have = 0                   # server ignored the range: start over
                total = have + int(r.headers.get("content-length") or 0)
                logger.info("Downloading Geofabrik extract %s%s …", label,
                            f" (resuming at {have / 1e6:.0f} MB)" if have else "")
                with open(part, "ab" if have else "wb") as fh:
                    done = have
                    for chunk in r.iter_bytes(1 << 20):
                        if cancel is not None and cancel.cancelled():
                            raise DownloadCancelled()
                        fh.write(chunk)
                        done += len(chunk)
                        if progress and total:
                            progress(f"Downloading {label} trail data… "
                                     f"{done / 1e6:.0f} / {total / 1e6:.0f} MB", done / total)
            part.replace(dest)
            return
        except DownloadCancelled:
            raise
        except Exception as exc:
            last_error = exc
            logger.warning("Geofabrik download of %s interrupted (try %d): %s",
                           label, attempt + 1, exc)
    if part.exists() and not dest.exists():
        part.replace(dest)
        return
    raise RuntimeError(f"could not download {label}: {last_error}")


# What `osmium extract -s smart` holds, whatever the size of its input: it
# keeps its object ids in bitmaps laid out over every id OSM has issued, and
# OSM's ids follow time, not place, so even a small region touches all of
# them. Measured at 3.4-4.0 GB for inputs from 36 to 250 MB (osmium 1.18);
# no option or environment variable changes it.
EXTRACT_BYTES = 4 * 1024**3


def _temp_pbf() -> Path:
    fd, out = tempfile.mkstemp(suffix=".osm.pbf", dir=str(_osm_dir()))
    os.close(fd)
    Path(out).unlink(missing_ok=True)  # osmium writes it fresh
    return Path(out)


#: Scratch disk the whole-sources route takes, per byte of source: the merged
#: sources (1x) and their GeoJSON export beside them, measured at 4.5-6x the
#: PBF (docs/server-memory.md).
WHOLE_SCRATCH = 7


def _check_whole_disk(sources: list[Path]) -> None:
    """Refuse the whole-sources route on a disk that cannot hold its scratch.

    The build's own disk check (map_builds.preflight_disk) sizes the area from
    its box, before the sources are downloaded: on this route the export is of
    every source whole, several times larger, and would fill the disk part way
    through, after the download and the merge.
    """
    import shutil
    need = sum(p.stat().st_size for p in sources) * WHOLE_SCRATCH + (1 << 30)
    free = shutil.disk_usage(_osm_dir()).free
    if free < need:
        raise RuntimeError(
            f"Not enough disk space on the server: with too little memory to cut this area "
            f"out of its OSM extracts, they are read whole, which needs about "
            f"{need / 1e9:.1f} GB free and {free / 1e9:.1f} GB is")


def _whole_sources(sources: list[Path], cancel=None) -> Path | None:
    """The sources themselves, as one temp PBF the caller may delete: the
    route for a server without the memory to cut the box out of them
    (EXTRACT_BYTES). Everything downstream keeps only what reaches the box,
    so the result is the same, read from more data. A merge streams its
    inputs; one source is linked, not copied."""
    _check_whole_disk(sources)
    out = _temp_pbf()
    if len(sources) == 1:
        try:
            os.link(sources[0], out)
        except OSError:
            import shutil
            shutil.copyfile(sources[0], out)
        return out
    ok = _run_osmium(["merge", "-O", "-o", str(out), *map(str, sources)], timeout=1800, cancel=cancel)
    if not ok or not out.exists():
        out.unlink(missing_ok=True)
        return None
    return out


def _extract_region(bbox: tuple[float, float, float, float], source,
                    cancel=None) -> Path | None:
    """osmium-extract the exact bbox from the slim source → a tiny temp PBF.

    ``source`` may be several extracts (a box across a border): each is clipped
    and the clips are merged, which is far cheaper than reading their parent.
    Without the memory the cut takes (EXTRACT_BYTES), the sources whole.
    """
    from app.services import machine
    if not machine.fits(EXTRACT_BYTES):
        logger.info("Too little memory to cut the box out of its OSM extract; reading it whole")
        return _whole_sources(list(source) if isinstance(source, (list, tuple)) else [source],
                              cancel=cancel)
    if isinstance(source, (list, tuple)):
        clips = []
        try:
            for one in source:
                clip = _extract_region(bbox, one, cancel=cancel)
                if clip is None:
                    return None
                clips.append(clip)
            out = _temp_pbf()
            ok = _run_osmium(["merge", "-O", "-o", str(out), *map(str, clips)], timeout=600, cancel=cancel)
            if not ok or not out.exists():
                out.unlink(missing_ok=True)
                return None
            return out
        finally:
            for c in clips:
                c.unlink(missing_ok=True)
    w, s, e, n = bbox
    out = _temp_pbf()
    # `smart` completes relations that only partly fall in the box — but by
    # default only type=multipolygon. National forests, parks and wilderness
    # are mostly type=boundary relations, so for a box inside one (smaller than
    # the forest around it) the relation came out with most of its ring
    # missing, could not be assembled into an area, and the public land simply
    # was not on the map; only areas wholly inside the box survived. Measured on
    # Colville National Forest: 0 polygons without `boundary` here, 1 with.
    ok = _run_osmium(["extract", "-O", "-s", "smart", "-S", "types=multipolygon,boundary",
                      "-b", f"{w},{s},{e},{n}", "-o", str(out), str(source)], timeout=600, cancel=cancel)
    if not ok or not out.exists():
        out.unlink(missing_ok=True)
        return None
    return out
