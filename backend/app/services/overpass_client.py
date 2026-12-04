# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shared Overpass fetch + geometry helpers.

Low-level building blocks used by every OSM feature builder (trails, water,
infra, landuse, areas, poi): a mirror-racing Overpass client, a pool that
spreads a long crawl over the mirrors, the bbox splitter
for large queries, and a crude metric length estimator for zoom grading. Kept in
one small module so the builders import the same primitives without pulling in
the whole trail-classification surface.
"""

from __future__ import annotations

import functools
import logging
import math
import threading
import time
from collections import Counter
from typing import Any, Callable

import httpx
from shapely.geometry import LineString

logger = logging.getLogger(__name__)

USER_AGENT = "Tracks/1.0 (self-hosted fitness app; trail data)"

# Public Overpass mirrors — raced in parallel with a retry pass. The public
# endpoints are frequently busy (504/timeout); racing them makes the fetch
# reliable. A proper User-Agent is required (default agents get 406).
OVERPASS_MIRRORS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
]

# Large regions exceed one Overpass query, so the bbox is split into cells of at
# most this many degrees per side and fetched (politely) one at a time.
MAX_CELL_DEG = 0.4
POLITE_DELAY_S = 1.0


def _overpass_one(ep: str, query: str, timeout: int):
    """Single mirror POST → (elements, None) on 200, else (None, error)."""
    try:
        r = httpx.post(ep, content=query.encode(),
                       headers={"User-Agent": USER_AGENT, "Content-Type": "text/plain"},
                       timeout=timeout)
        if r.status_code == 200:
            body = r.json()
            # A query that ran out of time or memory still answers 200, with
            # whatever it had gathered and a remark saying so. Taken as an
            # answer, a trail cut off part way would be kept as the whole of it.
            remark = body.get("remark") or ""
            if "runtime error" in remark:
                return None, f"{ep} -> {remark[:120]}"
            return body.get("elements", []), None
        return None, f"{ep} -> HTTP {r.status_code}"
    except Exception as exc:
        return None, f"{ep} -> {type(exc).__name__}"


def _overpass(query: str, timeout: int = 180) -> list[dict]:
    """POST a query to all Overpass mirrors in parallel; first 200 wins.

    Racing the mirrors (rather than rotating sequentially) means a busy mirror's
    504/timeout no longer stalls the whole fetch — the fastest healthy endpoint
    answers immediately. Used for the one-time global-routes overview and as a
    fallback when the local OSM extract is unavailable.
    """
    import concurrent.futures as cf

    last = "no response"
    for attempt in range(2):
        ex = cf.ThreadPoolExecutor(max_workers=len(OVERPASS_MIRRORS))
        futs = [ex.submit(_overpass_one, ep, query, timeout) for ep in OVERPASS_MIRRORS]
        try:
            for fut in cf.as_completed(futs):
                res, err = fut.result()
                if res is not None:
                    return res
                last = err
        finally:
            # Don't block on slow/hung mirrors still in flight.
            ex.shutdown(wait=False, cancel_futures=True)
        if attempt == 0:
            time.sleep(2)
    raise RuntimeError(f"Overpass fetch failed (all mirrors): {last}")


def _overpass_at(ep: str, query: str, timeout: int = 180) -> list[dict]:
    """`query` on one mirror only: its elements, or an error raised."""
    res, err = _overpass_one(ep, query, timeout)
    if res is None:
        raise RuntimeError(err)
    return res


# How long a fetch may run on one mirror before an idle mirror is sent the
# same query too. Most answer within a minute, but a mirror under load can sit
# on a query for its whole timeout and then fail it: that one fetch used to
# hold up everything queued behind it.
HEDGE_AFTER_S = 90.0
# Tries each mirror gets at one fetch before the fetch is given up.
TRIES_PER_MIRROR = 2


def spread(jobs: dict[str, Callable[[Callable[..., list[dict]]], Any]], *,
           mirrors: list[str] | None = None, cancelled: Callable[[], bool] = lambda: False,
           on_result: Callable[[str, Any], None] = lambda key, result: None,
           hedge_after_s: float = HEDGE_AFTER_S, tries: int = TRIES_PER_MIRROR,
           delay_s: float = POLITE_DELAY_S, backoff_s: float = 2.0) -> dict[str, Exception]:
    """Run many fetches spread over the mirrors, one at a time on each.

    For crawls of hundreds of queries (the long trails). `_overpass` races
    every query on every mirror, which makes one fetch quick but sends each
    query four times and runs the crawl one query at a time; here each mirror
    works through the queue at its own pace, so the crawl goes as fast as the
    healthy mirrors together and asks each of them for one query at a time,
    as polite as a single client. A failed fetch goes to another mirror; one
    left waiting on a slow mirror is sent to an idle one too, and the first
    answer counts.

    Each job is called with `run(query, timeout)`, bound to one mirror, and
    returns what `on_result(key, result)` is given. `on_result` runs for each
    fetch that succeeds before `cancelled()` is true, one at a time. Returns
    the jobs that every mirror failed, with the last error. Returns as soon
    as `cancelled()` is true, leaving any fetch in flight to finish unheard.
    A BaseException from a job (a shutdown) is raised here.
    """
    mirrors = list(mirrors or OVERPASS_MIRRORS)
    cond = threading.Condition()
    pending = list(jobs)
    inflight: dict[str, dict[str, float]] = {}
    attempts: dict[str, Counter] = {k: Counter() for k in jobs}
    done: set[str] = set()
    failed: dict[str, Exception] = {}
    aborted: list[BaseException] = []

    def stopping() -> bool:
        return bool(aborted) or cancelled()

    def pick(ep: str) -> str | None:
        for key in pending:
            if attempts[key][ep] < tries:
                pending.remove(key)
                return key
        now = time.monotonic()
        for key, eps in inflight.items():
            if (ep not in eps and attempts[key][ep] < tries
                    and now - min(eps.values()) >= hedge_after_s):
                return key
        return None

    def worker(ep: str) -> None:
        streak = 0   # failures in a row on this mirror
        while True:
            if streak:
                # A mirror that keeps failing (down, or out of its database)
                # waits longer each time, and leaves the queue to the others.
                time.sleep(min(30.0, backoff_s * 2.0 ** (streak - 1)))
            with cond:
                while True:
                    if stopping():
                        return
                    key = pick(ep)
                    if key is not None:
                        break
                    if not pending and not inflight:
                        return
                    # Woken by any fetch ending, and at least this often
                    # to see whether one in flight has waited long enough
                    # to be sent here too.
                    cond.wait(min(1.0, hedge_after_s / 4))
                attempts[key][ep] += 1
                inflight.setdefault(key, {})[ep] = time.monotonic()
            time.sleep(delay_s)
            err: Exception | None = None
            try:
                result = jobs[key](functools.partial(_overpass_at, ep))
            except Exception as exc:
                err = exc
            except BaseException as exc:
                with cond:
                    aborted.append(exc)
                    cond.notify_all()
                return
            with cond:
                eps = inflight.get(key, {})
                eps.pop(ep, None)
                if not eps:
                    inflight.pop(key, None)
                if key in done:
                    pass   # the other copy answered first
                elif err is None:
                    if not cancelled():
                        done.add(key)
                        inflight.pop(key, None)
                        on_result(key, result)
                    streak = 0
                else:
                    streak += 1
                    logger.info("Overpass fetch %s failed on %s: %s", key, ep, err)
                    if key not in inflight:
                        if any(attempts[key][m] < tries for m in mirrors):
                            pending.insert(0, key)
                        else:
                            failed[key] = err
                cond.notify_all()

    for ep in mirrors:
        threading.Thread(target=worker, args=(ep,), daemon=True, name="overpass-spread").start()
    with cond:
        while not (stopping() or (not pending and not inflight)):
            cond.wait(1.0)
    if aborted:
        raise aborted[0]
    return failed


def _split_bbox(bbox, max_deg=MAX_CELL_DEG):
    """Split (w,s,e,n) into a grid of cells ≤ max_deg per side."""
    w, s, e, n = bbox
    nx = max(1, math.ceil((e - w) / max_deg))
    ny = max(1, math.ceil((n - s) / max_deg))
    cells = []
    for ix in range(nx):
        for iy in range(ny):
            cells.append((w + (e - w) * ix / nx, s + (n - s) * iy / ny,
                          w + (e - w) * (ix + 1) / nx, s + (n - s) * (iy + 1) / ny))
    return cells


def _approx_length_m(ls: LineString) -> float:
    """Crude length in metres (~96 km per degree at mid-latitude) for zoom grading."""
    return ls.length * 96000.0
