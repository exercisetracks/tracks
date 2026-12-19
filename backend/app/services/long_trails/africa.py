# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The famous long trails of Africa.

To add one: put a `Trail(...)` line at the end of `TRAILS` below, then follow
README.md beside this file (look up its OSM ids, run the tests). Every field
is explained in model.py. A trail that crosses regions goes in the one where
it starts.
"""

from __future__ import annotations

from app.services.long_trails.model import Trail

# Roughly where this region's trails lie: (west, south, east, north). Only a
# check (the tests): a trail's box outside it was almost always written
# latitude first, or with a western longitude missing its minus sign.
BOUNDS = (-26.0, -36.0, 64.0, 38.0)


TRAILS: tuple[Trail, ...] = (
    Trail("otter", "Otter Trail", r"Otter Trail", (23.3, -34.2, 24.3, -33.8), "OT", "#1e8449"),
    Trail("drak", "Drakensberg Traverse", r"Drakensberg", (28.7, -30.4, 29.8, -28.5), "DRK", "#7e5109"),
    Trail("frc", "Fish River Canyon", r"Fish River Canyon", (17.3, -28.1, 18.0, -27.4), "FRC", "#a04000"),
    Trail("toubkal", "Toubkal Circuit", r"Toubkal", (-8.2, 30.9, -7.6, 31.3), "TBK", "#a04000"),
    Trail("simien", "Simien Traverse", r"Simien|Semien", (37.8, 12.9, 38.5, 13.4), "SIM", "#7d6608"),
    Trail("amatola", "Amatola Trail", r"^Amatola|^Amathole", (26.8, -32.8, 27.5, -32.5), "AMT"),
    Trail("tsitsikamma", "Tsitsikamma Trail", r"^Tsitsikamma", (23.4, -34.1, 24.2, -33.8), "TSI"),
)
