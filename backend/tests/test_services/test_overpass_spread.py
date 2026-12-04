# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Spreading a long crawl over the Overpass mirrors: as fast as the healthy
mirrors together, one query at a time on each, and no fetch lost to one
mirror being down or slow."""

import threading
import time

import pytest

from app.services import overpass_client
from app.services.overpass_client import spread

MIRRORS = ["m1", "m2", "m3"]


def _fast(**kw):
    return dict(mirrors=MIRRORS, delay_s=0, backoff_s=0, **kw)


def _job(log, key, answer=None, sleep=0.0):
    """A fetch that records which mirror ran it and when."""
    def run(ask):
        ep = ask.args[0]
        log.append((key, ep, "start", time.monotonic()))
        time.sleep(sleep)
        log.append((key, ep, "end", time.monotonic()))
        if isinstance(answer, Exception):
            raise answer
        if callable(answer):
            return answer(ep)
        return answer if answer is not None else key
    return run


def test_every_mirror_takes_a_share_one_query_at_a_time():
    """Raced, each query went to every mirror and the crawl ran one query at
    a time; queued one per mirror, it runs as many as there are mirrors."""
    log, got = [], {}
    jobs = {f"t{i}": _job(log, f"t{i}", sleep=0.05) for i in range(9)}
    assert spread(jobs, on_result=got.__setitem__, **_fast()) == {}
    assert got == {k: k for k in jobs}
    assert {ep for _, ep, _, _ in log} == set(MIRRORS)
    for ep in MIRRORS:
        events = sorted((t, kind) for _, e, kind, t in log if e == ep)
        depth = 0
        for _, kind in events:
            depth += 1 if kind == "start" else -1
            assert depth <= 1, f"{ep} was asked two things at once"


def test_a_fetch_a_mirror_fails_is_answered_by_another():
    """A mirror out of its database answers every query with an error; the
    trails it drew would have been left off the map."""
    log, got = [], {}
    def m1_broken(ep):
        if ep == "m1":
            raise RuntimeError("runtime error: open64: No such file")
        return "ok"
    jobs = {f"t{i}": _job(log, f"t{i}", answer=m1_broken) for i in range(6)}
    assert spread(jobs, on_result=got.__setitem__, **_fast()) == {}
    assert got == {k: "ok" for k in jobs}


def test_a_fetch_every_mirror_fails_is_given_up_and_reported():
    """It must not be tried for ever, and the build must know to fall back."""
    log = []
    jobs = {"bad": _job(log, "bad", answer=RuntimeError("504")), "good": _job(log, "good")}
    failed = spread(jobs, **_fast(tries=2))
    assert list(failed) == ["bad"]
    assert len([1 for k, _, kind, _ in log if k == "bad" and kind == "start"]) == 6


def test_a_fetch_stuck_on_a_slow_mirror_is_sent_to_an_idle_one():
    """A mirror can sit on a query for its whole timeout: the build waited
    those minutes with every other mirror idle."""
    got = {}
    started = threading.Event()

    def job(ask):
        if not started.is_set():
            started.set()
            time.sleep(1.0)      # the first mirror to take it sits on it
        return ask.args[0]
    t0 = time.monotonic()
    spread({"slow": job}, on_result=got.__setitem__, **_fast(hedge_after_s=0.1))
    assert time.monotonic() - t0 < 0.8, "the idle mirror's answer was taken"
    assert "slow" in got


def test_a_cancelled_crawl_keeps_nothing_more():
    """A reset forgets the kept fetches; one landing after it would slip back."""
    got = {}
    stop = threading.Event()
    def first(ask):
        stop.set()
        return "late"
    spread({"a": first}, on_result=got.__setitem__, cancelled=stop.is_set, **_fast())
    assert got == {}


def test_a_shutdown_in_a_fetch_stops_the_crawl():
    """A restart mid-crawl must stop the build, not leave it waiting."""
    def dies(ask):
        raise SystemExit("restart")
    with pytest.raises(SystemExit):
        spread({"a": dies}, **_fast())


def test_an_answer_that_ran_out_of_time_is_not_taken(monkeypatch):
    """Overpass answers 200 with what it had when a query times out, and a
    remark saying so: kept as the trail, it would be cut off part way."""
    class Reply:
        status_code = 200

        def json(self):
            return {"elements": [{"id": 1}], "remark": 'runtime error: Query timed out in "query" at line 1'}
    monkeypatch.setattr(overpass_client.httpx, "post", lambda *a, **k: Reply())
    res, err = overpass_client._overpass_one("https://mirror", "q", 10)
    assert res is None and "timed out" in err
