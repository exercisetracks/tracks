# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Word lists shared by the POI searches.

  _POI_ABBREV  abbreviations and the words they stand for, so "mt hood" finds
               Mount Hood (name_search), and "st" both Saint and Street.
  _JUNK_KINDS  named things nobody searches for, left out of every list.
"""

from __future__ import annotations

# Common geographic abbreviations → their full forms, so "mt hood" finds
# "Mount Hood", "ft worth" → "Fort Worth", "st marys" → "Saint Marys". A typed
# word matches as itself or any of its expansions (name_search._group).
_POI_ABBREV: dict[str, list[str]] = {
    "mt": ["mount"], "mtn": ["mountain"], "mtns": ["mountains"],
    "mts": ["mountains"], "mont": ["mount"],
    "ft": ["fort"], "st": ["saint", "street"], "ste": ["sainte"],
    "ck": ["creek"], "cr": ["creek"], "crk": ["creek"],
    "spg": ["spring"], "spgs": ["springs"], "sprgs": ["springs"],
    "jct": ["junction"], "lk": ["lake"], "ldg": ["landing"],
    "pt": ["point"], "pk": ["peak"], "mdw": ["meadow"], "mdws": ["meadows"],
    "rdg": ["ridge"], "vly": ["valley"], "cyn": ["canyon"], "cnyn": ["canyon"],
    "res": ["reservoir"], "resvr": ["reservoir"], "rvr": ["river"],
    "n": ["north"], "s": ["south"], "e": ["east"], "w": ["west"],
    "ne": ["northeast"], "nw": ["northwest"], "se": ["southeast"], "sw": ["southwest"],
    "natl": ["national"], "nat": ["national"], "monu": ["monument"],
}


# ── things nobody searches for ───────────────────────────────────────────────
#
# A fifth of this gazetteer was storage tanks — 14,644 of them against 849
# named peaks — plus guideposts, benches, street lamps and survey masts, all
# swept in by the OSM importer because they carry a `name` tag. They are real
# features and they belong on the map; they do not belong in a list of places
# somebody might type the name of, where they crowd out the mountain that
# shares a word with them.
#
# Excluded at query time rather than at index time on purpose: the same rows
# feed the map's icon layer, which does want them, and a filter here can be
# adjusted without a reindex.
_JUNK_KINDS: tuple[str, ...] = (
    "storage_tank", "guidepost", "board", "mast", "street_lamp", "bench",
    "waste_basket", "bollard", "surveillance", "fire_hydrant", "manhole",
    "utility_pole", "power_pole", "tree", "bicycle_parking", "vending_machine",
    "post_box", "telephone", "clock", "advertising_column", "planter",
)
