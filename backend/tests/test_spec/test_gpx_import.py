# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The GPX importer against spec/fixtures/gpx_import.json — the file the
phone's GpxImportFixtureTest reads too, so the two make the same tracks and
places of one file. The fixture is made by this importer
(spec/make_gpx_import_fixtures.py); a case failing here is a change in what
a file becomes, which must be regenerated on purpose and carried to the phone.
"""

import base64
import json
from pathlib import Path

import pytest

from app.services import gpx_import

FIXTURES = json.loads(Path("/spec/fixtures/gpx_import.json").read_text())["cases"]


def _bytes(case: dict) -> bytes:
    return base64.b64decode(case["gpx_b64"]) if "gpx_b64" in case else case["gpx"].encode("utf-8")


@pytest.mark.parametrize("case", FIXTURES, ids=[c["name"] for c in FIXTURES])
def test_each_fixture_file_becomes_what_it_recorded(case):
    """Same file, same tracks and places, as the phone is held to."""
    if case.get("error"):
        with pytest.raises(gpx_import.GpxError):
            gpx_import.plan(gpx_import.read(_bytes(case)), case["filename"])
    else:
        assert gpx_import.plan(gpx_import.read(_bytes(case)), case["filename"]) == case["plan"]


def test_a_file_past_the_limits_is_cut_down_and_says_how_much():
    """Every phone keeps a copy of every place; a file of thousands more than
    anyone browses is cut to the limit, and the import reports the rest."""
    limit = gpx_import.GPX_LIMITS["places"]
    wpts = "".join(f'<wpt lat="10" lon="{-150 + i * 1e-5:.5f}"/>' for i in range(limit + 3))
    plan = gpx_import.plan(gpx_import.read(f"<gpx>{wpts}</gpx>".encode()), "many.gpx")
    assert len(plan["places"]) == limit
    assert plan["dropped"] == 3


def test_every_symbol_names_an_icon_a_place_can_have():
    """A symbol mapped to an icon the map has no sprite for would draw nothing."""
    from app.spec.gpx_import import GPX_ICONS, GPX_SYMBOLS
    assert set(GPX_SYMBOLS.values()) <= set(GPX_ICONS)
