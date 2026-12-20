# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Hot springs told from cold ones by name, where the source has one class
for both: searching "hot springs" answered with every spring in view."""

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text

from app.services.poi_kinds import HOT_SPRING_SQL, spring_detail

NAMES = {
    "Hot Spring": True, "Upper Warm Springs": True, "BIG HOT SPRINGS": True,
    "Cold Spring": False, "Hotel Spring": False, "Spring Hot Tub": False,
    "Hotsprings Creek": False, "Bear Spring": False,
}


@pytest.mark.parametrize("name,hot", NAMES.items())
def test_a_spring_named_hot_or_warm_is_a_hot_spring(name, hot):
    """GNIS calls every spring "Spring"; the name is the only sign."""
    assert (spring_detail("spring", name, "Spring") == "hot_spring") is hot


def test_only_springs_are_made_hot_springs_and_a_geyser_stays_one():
    """A town called Hot Springs is a town, and a geyser keeps its own detail."""
    assert spring_detail("locality", "Hot Springs", None) is None
    assert spring_detail("spring", "Warm Spring Geyser", "geyser") == "geyser"
    assert spring_detail("Spring", "Hot Spring", "Spring") == "hot_spring"


def test_postgres_reads_the_name_as_the_importers_do(db):
    """The migration matches in SQL, whose word boundaries are spelled
    differently; a rule that disagreed would mark a different set of rows."""
    for name, hot in NAMES.items():
        got = db.execute(text("SELECT :n ~* :p"), {"n": name, "p": HOT_SPRING_SQL}).scalar()
        assert got is hot, name


def test_the_migration_uses_the_importers_rule():
    """It carries its own copy, so the two can drift apart unnoticed."""
    path = next((Path(__file__).parents[2] / "alembic" / "versions").glob("*_hot_springs.py"))
    spec = importlib.util.spec_from_file_location("hot_springs_migration", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.HOT_NAME == HOT_SPRING_SQL
