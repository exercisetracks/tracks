# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reading how much memory the server has left, inside a container or not."""

import pytest

from app.services import machine

GB = 1024**3


@pytest.fixture
def cgroup(tmp_path, monkeypatch):
    monkeypatch.setattr(machine, "_CGROUP", tmp_path)
    monkeypatch.setattr(machine, "_host_available", lambda: 64 * GB)

    def write(limit, current, inactive_file=0):
        (tmp_path / "memory.max").write_text(f"{limit}\n")
        (tmp_path / "memory.current").write_text(f"{current}\n")
        (tmp_path / "memory.stat").write_text(f"anon 1\ninactive_file {inactive_file}\nactive_file 5\n")
    return write


def test_file_cache_the_kernel_gives_back_counts_as_free(cgroup):
    """After reading a few GB of map files a 4 GB container looked full, and
    the build ran one worker where several fitted."""
    cgroup(4 * GB, 3 * GB + GB // 2, inactive_file=2 * GB)
    assert machine.available_bytes() == 2 * GB + GB // 2


def test_a_container_without_a_limit_has_what_the_host_has(cgroup):
    cgroup("max", 3 * GB)
    assert machine.available_bytes() == 64 * GB


def test_a_limit_larger_than_the_host_is_limited_by_the_host(cgroup, monkeypatch):
    cgroup(32 * GB, 1 * GB)
    monkeypatch.setattr(machine, "_host_available", lambda: 3 * GB)
    assert machine.available_bytes() == 3 * GB


def test_at_least_one_worker_runs_however_little_is_free(monkeypatch):
    monkeypatch.setattr(machine, "available_bytes", lambda: 0)
    assert machine.workers_that_fit(GB, 8) == 1
