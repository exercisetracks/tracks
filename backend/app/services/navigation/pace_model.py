# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A person's own pace by grade, from their recent activities (see `pace`).

Each mode reads the activities of its sports: hiking and mountaineering for
hiking, mountain rides for MTB, every other outdoor ride for cycling. The
most recent `RECENT` within `YEARS` are used, since fitness changes and a
pace from five years ago prices a route nobody will walk.

Only moving time counts: a route's expected time is the time spent going,
as every map app gives it, and a lunch stop on one hike is not a slower pace
on the next. The samples are read in 10 s buckets (speed and barometric
altitude averaged), joined into windows of about `WINDOW_M`, and each
window's grade is its climb over its distance. A bin's pace is its total
time over its total distance, which is the right mean for predicting a time.

Speeds are the device's own (`data_points.speed`); positions are encrypted
at rest and are never read here.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from app.services.navigation import pace

logger = logging.getLogger(__name__)

RECENT = 40
YEARS = 3
BUCKET_S = 10
# Moving speed bounds (m/s): below, stopped; above, a GPS jump.
_MOVING = {"hiking": (0.3, 4.0), "cycling": (1.0, 25.0), "mtb": (1.0, 20.0)}
# As long as the window a route's grade is measured over: measured shorter,
# a person's pace on short steep pitches would be priced onto long gentle
# grades.
WINDOW_M = {mode: 2 * pace.GRADE_HALF_WINDOW_M for mode in pace.PERSONAL_MODES}
# Enough data to replace the fallback: activities and moving kilometres.
MIN_ACTIVITIES = 3
MIN_KM = {"hiking": 10.0, "cycling": 30.0, "mtb": 20.0}
# A bin's own ratio counts as much as the overall ratio once it holds this
# much distance (m); below MIN_BIN_M it is not used at all.
SHRINK_M = {"hiking": 1000.0, "cycling": 3000.0, "mtb": 2000.0}
MIN_BIN_M = 200.0
_RATIO_BOUNDS = (0.33, 3.0)

_SPORTS = {
    "hiking": "a.sport IN ('hiking', 'mountaineering')",
    "mtb": "a.sport = 'cycling' AND a.sub_sport IN ('mountain', 'downhill')",
    "cycling": ("a.sport = 'cycling' AND COALESCE(a.sub_sport, 'generic') NOT IN "
                "('mountain', 'downhill', 'indoor_cycling', 'virtual_activity', 'spin', "
                "'track_cycling', 'e_bike_mountain', 'e_bike_fitness', 'hand_cycling')"),
}

_cache: dict[tuple[int, str], tuple[tuple, dict | None]] = {}
_lock = threading.Lock()


def model_for(db, user_id: int, mode: str) -> dict | None:
    """The pace model for `mode`: the person's own, else the generic
    fallback (Tobler for hiking), else None (BRouter's times)."""
    if mode not in pace.PERSONAL_MODES:
        return None
    ids, fingerprint = _recent(db, user_id, mode)
    key = (user_id, mode)
    with _lock:
        hit = _cache.get(key)
    if hit and hit[0] == fingerprint:
        own = hit[1]
    else:
        own = build(mode, _buckets(db, ids)) if ids else None
        with _lock:
            _cache[key] = (fingerprint, own)
    if own is not None:
        return own
    return pace.TOBLER if mode == "hiking" else None


def _recent(db, user_id: int, mode: str) -> tuple[list[int], tuple]:
    since = datetime.now(timezone.utc) - timedelta(days=365 * YEARS)
    rows = db.execute(text(f"""
        SELECT a.id, a.updated_at FROM activities a
        WHERE a.user_id = :uid AND {_SPORTS[mode]}
          AND NOT a.is_merged AND NOT a.hidden AND a.started_at >= :since
        ORDER BY a.started_at DESC LIMIT :n"""), {"uid": user_id, "since": since, "n": RECENT}).fetchall()
    # Ids and edit times: a new, removed or re-imported activity rebuilds.
    return [r[0] for r in rows], tuple((r[0], str(r[1])) for r in rows)


def _buckets(db, ids: list[int]) -> list[list[tuple[int, float, float]]]:
    """Per activity, (bucket number, mean speed, mean altitude) in order."""
    rows = db.execute(text("""
        SELECT activity_id, floor(extract(epoch FROM recorded_at) / :b)::bigint AS k,
               avg(speed), avg(altitude)
        FROM data_points
        WHERE activity_id = ANY(:ids) AND speed IS NOT NULL AND altitude IS NOT NULL
        GROUP BY 1, 2 ORDER BY 1, 2"""), {"ids": ids, "b": BUCKET_S}).fetchall()
    out: dict[int, list] = {}
    for aid, k, v, alt in rows:
        out.setdefault(aid, []).append((int(k), float(v), float(alt)))
    return list(out.values())


def windows(mode: str, buckets: list[tuple[int, float, float]]) -> list[tuple[float, float, float]]:
    """(grade, metres, seconds) of each moving window of one activity."""
    lo, hi = _MOVING[mode]
    out = []
    start = None  # (index of the window's first bucket)
    dist = secs = 0.0
    for j in range(1, len(buckets)):
        (k0, v0, a0), (k1, v1, a1) = buckets[j - 1], buckets[j]
        gap = k1 - k0
        moving = lo <= v0 <= hi and lo <= v1 <= hi
        if not moving or gap > 3:
            # A stop or a gap in the recording ends the window, unfinished.
            start, dist, secs = None, 0.0, 0.0
            continue
        if start is None:
            start = j - 1
        dt = gap * BUCKET_S
        dist += (v0 + v1) / 2 * dt
        secs += dt
        if dist >= WINDOW_M[mode]:
            out.append(((a1 - buckets[start][2]) / dist, dist, secs))
            start, dist, secs = None, 0.0, 0.0
    return out


def build(mode: str, activities: list[list[tuple[int, float, float]]]) -> dict | None:
    """The model from bucketed activities, or None when there is too little."""
    per_bin: dict[int, list[float]] = {}  # bin → [metres, seconds, generic seconds]
    used = 0
    total_m = total_s = total_generic = 0.0
    for buckets in activities:
        found = windows(mode, buckets)
        if not found:
            continue
        used += 1
        for grade, metres, secs in found:
            if abs(grade) > pace.MAX_GRADE[mode]:
                continue
            generic = metres * pace.generic_pace(mode, grade)
            acc = per_bin.setdefault(pace.grade_bin(mode, grade), [0.0, 0.0, 0.0])
            acc[0] += metres
            acc[1] += secs
            acc[2] += generic
            total_m += metres
            total_s += secs
            total_generic += generic
    if used < MIN_ACTIVITIES or total_m < MIN_KM[mode] * 1000 or total_generic <= 0:
        return None
    lo, hi = _RATIO_BOUNDS
    overall = min(hi, max(lo, total_s / total_generic))
    shrink = SHRINK_M[mode]
    measured = {}
    for b in sorted(per_bin):
        metres, secs, generic = per_bin[b]
        if metres < MIN_BIN_M:
            continue
        own = min(hi, max(lo, secs / generic))
        measured[b] = (metres * own + shrink * overall) / (metres + shrink)
    if not measured:
        return None
    # Every bin gets a ratio. Between measured bins it is interpolated;
    # beyond them the nearest measured one carries on, since the overall
    # ratio is mostly flat ground and would make the first unmeasured
    # descent jump faster than the last measured one.
    known = sorted(measured)
    top = pace.grade_bin(mode, pace.MAX_GRADE[mode])
    bins = []
    for b in range(-top, top + 1):
        if b in measured:
            r = measured[b]
        elif b < known[0]:
            r = measured[known[0]]
        elif b > known[-1]:
            r = measured[known[-1]]
        else:
            below = max(k for k in known if k < b)
            above = min(k for k in known if k > b)
            r = measured[below] + (measured[above] - measured[below]) * (b - below) / (above - below)
        bins.append([b, round(r, 4)])
    return {
        "source": "your_pace",
        "ratio": round(overall, 4),
        "bins": bins,
        "activities": used,
        "km": round(total_m / 1000, 1),
    }
