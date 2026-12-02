# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Map jobs run in a process of their own, so running out of memory costs a
build attempt, not the web server (map_builds._in_child)."""

import os
import signal
import subprocess
import threading
import time
from pathlib import Path

import pytest

from app.services import machine, map_builds, region_registry


# The children's work: module-level, since a spawned process imports it.

def _kill_self() -> None:
    os.kill(os.getpid(), signal.SIGKILL)


def _report_oom_score(out: str) -> None:
    Path(out).write_text(Path("/proc/self/oom_score_adj").read_text().strip())


def _start_tool_then_wait(out: str) -> None:
    tool = subprocess.Popen(["sleep", "60"])
    Path(out).write_text(str(tool.pid))
    time.sleep(60)


def _alive(pid: int) -> bool:
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except OSError:
        return False
    return state != "Z"


def test_a_job_killed_for_memory_leaves_the_server_running():
    """In the worker itself, the kernel's kill took the web server with it."""
    assert map_builds._in_child(_kill_self) == -signal.SIGKILL


def test_a_job_is_the_first_thing_the_kernel_kills_for_memory(tmp_path):
    """Before the web server or PostgreSQL, whichever is larger."""
    out = tmp_path / "score"
    assert map_builds._in_child(_report_oom_score, str(out)) == 0
    assert int(out.read_text()) == machine.OOM_SCORE_ADJ


def test_a_shutdown_ends_the_job_and_its_tools(tmp_path, monkeypatch):
    """A tool left running would write into the files the next attempt
    resumes from. Nor does a shutdown count as a failed attempt."""
    forgiven = []
    monkeypatch.setattr(region_registry, "forgive_attempt", forgiven.append)
    out = tmp_path / "tool.pid"
    job = {"id": 7, "status": "downloading"}
    codes = []
    runner = threading.Thread(target=lambda: codes.append(map_builds._in_child(_start_tool_then_wait, str(out))))
    runner.start()
    for _ in range(200):
        if out.exists() and out.read_text():
            break
        time.sleep(0.05)
    tool = int(out.read_text())
    map_builds._child = (map_builds._child[0], job)
    map_builds.stop()
    runner.join(10)
    assert codes == [-signal.SIGKILL]
    for _ in range(100):
        if not _alive(tool):
            break
        time.sleep(0.05)
    assert not _alive(tool)
    assert forgiven == [7]


def test_a_job_killed_for_memory_says_so_when_it_gives_up(monkeypatch):
    """"Could not finish this area" left the admin guessing at the cause."""
    rows = {5: {"id": 5, "bbox": [0, 0, 1, 1], "status": "downloading", "error": None, "phases_done": []}}
    monkeypatch.setattr(map_builds, "PARALLEL", True)
    monkeypatch.setattr(map_builds, "_in_child", lambda fn, job: -signal.SIGKILL)
    monkeypatch.setattr(region_registry, "get", lambda rid: rows[rid])
    monkeypatch.setattr(region_registry, "update_status",
                        lambda rid, status, error=None, **kw: rows[rid].update(status=status, error=error))
    map_builds.run(dict(rows[5]))
    assert rows[5]["status"] == "downloading"   # the queue takes it up again
    assert "out of memory" in rows[5]["error"]

    job = dict(rows[5], phases_done=["attempt"] * map_builds.MAX_ATTEMPTS)
    map_builds.build(job)
    assert rows[5]["status"] == "error"
    assert "out of memory" in rows[5]["error"]


def test_forgiving_takes_back_only_the_last_attempt(monkeypatch):
    stored = {"phases_done": ["attempt", "extract", "attempt"]}
    monkeypatch.setattr(region_registry, "phases_done", lambda rid: list(stored["phases_done"]))
    monkeypatch.setattr(region_registry, "_set", lambda rid, **kw: stored.update(kw))
    region_registry.forgive_attempt(3)
    assert stored["phases_done"] == ["attempt", "extract"]
