# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What a place is, where its source cannot say: shared by every importer
that writes poi_search (gnis_downloader, poi_builder, poi_indexer), so a
place is the same kind whichever one brought it in.

**Hot springs.** GNIS has one class for every spring, hot or cold, and the
basemap and plenty of OSM mappers tag a hot spring as a plain spring too. The
name is then the only sign: GNIS names hundreds of its springs a "Hot
Spring" or "Warm Spring" for every few dozen OSM points tagged as one. Searching
"hot springs" used to answer with every spring in view, cold ones included,
because the category had to take the whole class to find GNIS's at all. A
spring named hot or warm is now recorded as `hot_spring` (in kind_detail,
beside OSM's own tag), and the category asks for that alone.

The migration that applied this to rows already imported is
alembic/versions/20261219_f651b748cfef_hot_springs.py, with its own copy of
`HOT_SPRING_SQL`: a change to the rule here needs a new migration for the rows
already imported.
"""

from __future__ import annotations

import re

HOT_SPRING = "hot_spring"

#: "Hot Spring", "Warm Springs", "Upper Hot Springs" — not "Hotel Spring" or
#: "Springwater Hot Tub": a whole word hot or warm, then spring(s).
_HOT_NAME = re.compile(r"\b(hot|warm)\s+springs?\b", re.IGNORECASE)
#: The same, for Postgres (`~*`), whose word boundaries are \m and \M.
HOT_SPRING_SQL = r"\m(hot|warm)\s+springs?\M"


def spring_detail(kind: str | None, name: str | None, detail: str | None) -> str | None:
    """The kind_detail to store: `hot_spring` for a spring whose name says it
    is one, `detail` unchanged for everything else (a geyser stays a geyser)."""
    if (kind or "").lower() == "spring" and detail != "geyser" and name and _HOT_NAME.search(name):
        return HOT_SPRING
    return detail
