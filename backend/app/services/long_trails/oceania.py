# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The famous long trails of Oceania.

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
BOUNDS = (110.0, -48.0, 180.0, 0.0)


TRAILS: tuple[Trail, ...] = (
    Trail("te", "Te Araroa", r"Te Araroa", (166.0, -47.5, 179.5, -34.0), "TA", "#117a65"),
    Trail("milford", "Milford Track", r"Milford Track", (167.5, -45.1, 168.3, -44.4), "MIL", "#1abc9c"),
    Trail("routeburn", "Routeburn Track", r"Routeburn", (167.9, -45.1, 168.4, -44.5), "RBN", "#16a085"),
    Trail("overland", "Overland Track", r"Overland Track", (145.6, -42.3, 146.4, -41.4), "OLT", "#2980b9"),
    Trail("larapinta", "Larapinta Trail", r"Larapinta", (132.4, -24.2, 134.2, -22.8), "LAR", "#ca5010"),
    Trail("bibb", "Bibbulmun Track", r"Bibbulmun", (115.4, -35.3, 118.0, -31.6), "BIB", "#196f3d"),
    Trail("aawt", "Australian Alps Walking Track", r"Australian Alps Walking", (146.0, -38.1, 149.2, -35.4),
          "AAWT", "#6c3483"),
    Trail("kepler", "Kepler Track", r"Kepler Track", (167.4, -45.6, 167.9, -45.2), "KEP", "#117a65"),
    Trail("abel", "Abel Tasman Coast Track", r"Abel Tasman", (172.8, -41.1, 173.2, -40.6), "ATC", "#16a085"),
    Trail("tongariro", "Tongariro Northern Circuit", r"Tongariro Northern Circuit|Tongariro Alpine Crossing",
          (175.4, -39.4, 175.85, -38.9), "TNC", "#ca5010"),
    Trail("heaphy", "Heaphy Track", r"Heaphy", (172.0, -41.3, 172.7, -40.7), "HEA", "#1e8449"),
    Trail("rakiura", "Rakiura Track", r"Rakiura", (167.6, -47.2, 168.35, -46.5), "RAK", "#6c3483"),
    Trail("paparoa", "Paparoa Track", r"Paparoa", (171.2, -42.5, 171.8, -41.9), "PAP", "#b9770e"),
    Trail("waikare", "Lake Waikaremoana Track", r"Waikaremoana", (176.8, -39.0, 177.35, -38.55), "WAI", "#1f618d"),
    Trail("threecapes", "Three Capes Track", r"Three Capes", (147.7, -43.4, 148.2, -42.95), "3CT", "#922b21"),
    Trail("c2cau", "Cape to Cape Track", r"Cape to Cape", (114.8, -34.5, 115.3, -33.4), "C2C", "#2980b9"),
    Trail("heysen", "Heysen Trail", r"Heysen", (137.8, -35.8, 139.3, -31.0), "HEY", "#8a6d1f"),
    Trail("gow", "Great Ocean Walk", r"Great Ocean Walk", (143.0, -39.0, 143.8, -38.5), "GOW", "#1abc9c"),
    Trail("hume-hovell", "Hume and Hovell Walking Track", r"^Hume (and|&) Hovell", (146.9, -36.1, 149.2, -34.6), "HH"),
    Trail("gnw", "Great North Walk", r"^Great North Walk", (150.9, -33.9, 151.8, -32.8), "GNW"),
    Trail("six-foot", "Six Foot Track", r"^Six Foot Track", (150.0, -33.9, 150.4, -33.6), "6FT"),
    Trail("thorsborne", "Thorsborne Trail", r"^Thorsborne", (146.0, -18.5, 146.4, -18.1), "TT"),
    Trail("gsww", "Great South West Walk", r"^Great South West Walk", (141.0, -38.5, 141.7, -37.9), "GSWW"),
    Trail("qct", "Queen Charlotte Track", r"^Queen Charlotte Track$", (173.8, -41.3, 174.4, -40.9), "QCT"),
    Trail("old-ghost", "Old Ghost Road", r"^Old Ghost Road", (171.9, -41.9, 172.4, -41.5), "OGR"),
    Trail("hollyford", "Hollyford Track", r"^Hollyford", (168.0, -44.8, 168.4, -44.3), "HFT"),
    Trail("rees-dart", "Rees-Dart Track", r"^Rees.Dart", (168.2, -44.8, 168.6, -44.4), "RDT"),
    Trail("hump-ridge", "Hump Ridge Track", r"^Hump Ridge", (167.3, -46.3, 167.6, -46.0), "HRT"),
)
