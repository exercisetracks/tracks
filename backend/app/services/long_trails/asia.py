# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The famous long trails of Asia and the Middle East.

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
BOUNDS = (25.0, -11.0, 180.0, 82.0)


TRAILS: tuple[Trail, ...] = (
    Trail("int", "Israel National Trail", r"Israel National Trail|Israel Trail", (34.0, 29.4, 35.9, 33.4),
          "INT", "#2471a3"),
    Trail("lycian", "Lycian Way", r"Lycian Way|Likya Yolu", (28.8, 36.0, 30.7, 37.1), "LYC", "#ca6f1e"),
    Trail("jordan", "Jordan Trail", r"Jordan Trail", (34.9, 29.1, 36.4, 32.9), "JT", "#935116"),
    Trail("annap", "Annapurna Circuit", r"Annapurna Circuit", (83.4, 28.1, 84.6, 29.0), "AC", "#1f618d"),
    Trail("ebc", "Everest Base Camp", r"Everest Base Camp|Khumbu", (86.4, 27.5, 87.1, 28.3), "EBC", "#515a5a"),
    Trail("kumano", "Kumano Kodo", r"Kumano Kodo", (135.3, 33.6, 136.3, 34.3), "KK", "#a93226"),
    Trail("manaslu", "Manaslu Circuit", r"Manaslu", (84.2, 27.9, 85.2, 28.8), "MAN", "#6e2c00"),
    Trail("markha", "Markha Valley", r"Markha", (76.9, 33.5, 77.8, 34.1), "MKV", "#935116"),
    Trail("nakasendo", "Nakasendo", r"^Nakasend|^中山道", (135.7, 35.0, 139.7, 36.5), "NKS"),
    Trail("shikoku", "Shikoku Pilgrimage", r"Shikoku|四国遍路|へんろ道", (132.4, 32.7, 134.8, 34.5), "88"),
    Trail("jeju", "Jeju Olle Trail", r"^(Jeju )?Olle|^Ollegil|올레", (126.1, 33.1, 127.0, 33.6), "OL"),
    Trail("snowman", "Snowman Trek", r"^Snowman", (89.4, 27.7, 90.6, 28.3), "SMT"),
    Trail("langtang", "Langtang Valley Trek", r"^Langtang", (85.2, 28.0, 85.8, 28.4), "LT"),
    Trail("ght", "Great Himalaya Trail", r"^Great Himalaya", (80.0, 26.5, 88.3, 30.5), "GHT"),
    Trail("masar", "Masar Ibrahim al-Khalil", r"^Masar Ibrahim|Abraham Path", (34.8, 31.2, 35.6, 32.6), "MI"),
)
