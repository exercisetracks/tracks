# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""How much memory this server has left, for sizing the map build's
parallel work, and running heavy work in a process of its own.

Tracks runs on anything from a 4 GB single-board computer to a workstation,
often in a container with a memory limit, so the build's parallelism cannot
come from the core count alone: a many-core server with modest memory started
more workers than it could hold, and the kernel killed one mid-build.
"""

from __future__ import annotations

import logging
import os
import signal
from pathlib import Path

logger = logging.getLogger(__name__)

_CGROUP = Path("/sys/fs/cgroup")


def _cgroup_available() -> int | None:
    """Headroom under the container's memory limit, or None without one.

    `memory.current` counts the page cache too, and after a build has read a
    few GB of map files most of it is cache the kernel gives back on demand.
    Counted as used, a 4 GB container looked full and the build ran one
    worker where it had room for several; the inactive file pages are
    subtracted, as the kernel itself does before it reclaims.
    """
    try:
        limit = (_CGROUP / "memory.max").read_text().strip()
        if limit == "max":
            return None
        used = int((_CGROUP / "memory.current").read_text())
    except (OSError, ValueError):
        return None
    try:
        for line in (_CGROUP / "memory.stat").read_text().splitlines():
            key, _, value = line.partition(" ")
            if key == "inactive_file":
                used -= int(value)
                break
    except (OSError, ValueError):
        pass
    return max(0, int(limit) - max(0, used))


def _host_available() -> int | None:
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


def available_bytes() -> int | None:
    """Memory this server can still use: the smaller of the container's
    headroom and the host's MemAvailable (a container with a limit larger
    than the host is limited by the host). None when neither is readable."""
    known = [v for v in (_cgroup_available(), _host_available()) if v is not None]
    return min(known) if known else None


def workers_that_fit(per_worker: int, want: int, share: float = 0.75) -> int:
    """How many of `want` workers costing `per_worker` bytes fit in `share`
    of the memory left (the rest is for everything else on the server).
    At least one: a build that cannot run in parallel still runs."""
    n = want
    available = available_bytes()
    if available is not None:
        n = min(n, int(available * share) // per_worker)
    return max(1, n)


def fits(nbytes: int, share: float = 0.75) -> bool:
    """Whether a step needing `nbytes` fits in `share` of the memory left.
    True when memory cannot be read: the step then runs as it always did."""
    available = available_bytes()
    return available is None or available * share >= nbytes


# ── Heavy work in a child process ────────────────────────────────────────────
#
# The map builds ran on threads of a uvicorn worker, and that cost the worker
# itself. uvicorn pings each worker and kills one that does not answer within
# five seconds; work that held the GIL in C (a large geometry, a big JSON
# document) or was pushed into swap by its tools could not answer, so the
# worker died with the web requests it was serving. On a small server memory
# was worse: the work's peak stayed in the long-lived worker after it ended,
# and when memory ran out the kernel could pick the web server or PostgreSQL.

# How much more willing than the rest the kernel is to kill this work when
# memory runs out (oom_score_adj runs -1000..1000; raising it needs no
# privilege): high enough to come before the web server and the database
# whatever their sizes.
OOM_SCORE_ADJ = 800
_PR_SET_PDEATHSIG = 1

#: True inside a run_in_child process. Work handed to a background thread is
#: lost there: the child exits when its function returns, and its threads with
#: it. Code that would start one asks this first and leaves it to the parent.
IS_CHILD = False


def run_in_child(fn, *args, started=None) -> int:
    """Run module-level `fn(*args)` in a spawned child process and wait for
    it; its exit code (negative: the signal that killed it).

    The child leads a process group of its own, so its tools (osmium,
    tippecanoe, pmtiles) end with it — a tool left running would write into
    files the next attempt resumes from. It dies with the thread that started
    it, so a restarted worker never finds an orphan still at work. And it is
    the kernel's first choice when memory runs out. `started(process)` is
    called once it runs, for a caller that may need to end it early.
    """
    import multiprocessing
    proc = multiprocessing.get_context("spawn").Process(
        target=_child_main, args=(os.getpid(), fn, args), name=getattr(fn, "__name__", "child"))
    proc.start()
    if started is not None:
        started(proc)
    proc.join()
    return proc.exitcode


def end_child(proc) -> None:
    """End a run_in_child process and everything it started, at once.

    Not waited for here: the thread in run_in_child is waiting on it, and of
    two threads waiting on one process only one learns how it ended.
    """
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        pass


def _child_main(parent: int, fn, args) -> None:
    os.setpgrp()
    try:
        import ctypes
        ctypes.CDLL(None, use_errno=True).prctl(_PR_SET_PDEATHSIG, signal.SIGTERM)
    except Exception:
        pass   # not Linux: an orphan is then possible, as before
    if os.getppid() != parent:
        os._exit(1)   # the parent died while this one was starting
    signal.signal(signal.SIGTERM, lambda *_: os.killpg(0, signal.SIGKILL))
    try:
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write(str(OOM_SCORE_ADJ))
    except OSError:
        pass
    import logging as _logging
    _logging.basicConfig(level=_logging.INFO,
                         format="%(asctime)s [%(name)s] %(levelname)s: %(message)s")
    global IS_CHILD
    IS_CHILD = True
    fn(*args)
