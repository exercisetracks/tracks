# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The famous long trails of South America.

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
BOUNDS = (-92.0, -56.0, -32.0, 13.0)


TRAILS: tuple[Trail, ...] = (
    Trail("inca", "Inca Trail", r"Inca Trail|Camino Inca", (-72.7, -13.5, -71.9, -12.9), "INCA", "#b7950b"),
    Trail("tdp", "Torres del Paine Circuit", r"Torres del Paine|Paine Circuit", (-73.3, -51.5, -72.6, -50.7),
          "TDP", "#1f618d"),
    Trail("huay", "Huayhuash Circuit", r"Huayhuash", (-77.3, -10.6, -76.6, -9.9), "HUA", "#117864"),
    Trail("perdida", "Ciudad Perdida", r"Ciudad Perdida|Lost City|Teyuna", (-74.2, 10.9, -73.7, 11.4), "CP", "#117864"),
    Trail("choque", "Choquequirao", r"Choquequirao", (-73.1, -13.7, -72.4, -13.0), "CHQ", "#b7950b"),
    Trail("gpt", "Greater Patagonian Trail", r"^Greater Patagonian", (-75.0, -55.0, -68.0, -33.0), "GPT"),
    Trail("ausangate", "Ausangate Circuit", r"^Ausangate", (-71.4, -13.9, -71.1, -13.7), "AUS"),
)
