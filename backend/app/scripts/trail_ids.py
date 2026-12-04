# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Find each registry trail's OSM relations and write them to trail_osm.json.

    python -m app.scripts.trail_ids              # every trail
    python -m app.scripts.trail_ids ct pct       # just these, the rest kept

The build fetches a trail by these ids: a handful of queries for every trail
in the world, where searching each trail's name inside its box took one slow
query apiece. A trail's ids are the top relations its `regex` finds in its
`bbox` (those no other match contains), so segments mapped later under them
arrive by themselves. If one of them is deleted or replaced, the build falls
back to the name search for that trail, so an install keeps up with OSM
years after its release; rerunning this brings the ids back up to date.

Prints any trail with more than three top relations: usually feeder paths
caught by too loose a pattern, worth a narrower `regex` or an `exclude`.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from app.services.overpass_client import spread
from app.services.trail_registry import OSM_IDS_PATH, TRAILS


def _roots_query(regex: str, bbox) -> str:
    w, s, e, n = bbox
    return ('[out:json][timeout:220];'
            f'rel["route"~"^(hiking|foot)$"]["name"~"{regex}",i]({s},{w},{n},{e});out body;')


def _roots(els: list[dict], exclude: str | None) -> list[dict]:
    import re
    leave_out = re.compile(exclude, re.I) if exclude else None
    rels = [e for e in els if e.get("type") == "relation"
            and not (leave_out and leave_out.search((e.get("tags") or {}).get("name", "")))]
    inner = {m["ref"] for r in rels for m in r.get("members", []) if m.get("type") == "relation"}
    return [r for r in rels if r["id"] not in inner]


def main(argv: list[str]) -> int:
    wanted = [t for t in TRAILS if not argv or t.id in argv]
    path = Path(OSM_IDS_PATH)
    known = json.loads(path.read_text()) if path.exists() else {}
    found: dict[str, list[dict]] = {}

    def job(t):
        return lambda run: _roots(run(_roots_query(t.regex, t.bbox), 240), t.exclude)

    failed = spread({t.id: job(t) for t in wanted}, on_result=found.__setitem__)
    for t in wanted:
        roots = found.get(t.id)
        if roots is None:
            print(f"{t.id}: fetch failed ({failed.get(t.id)}), kept as it was")
            continue
        if not roots:
            # Kept: a mirror whose database is broken can answer with nothing,
            # and stale ids cost only the build's fallback to the name search.
            print(f"{t.id}: nothing found, {'ids kept as they were' if t.id in known else 'no ids'}")
            continue
        known[t.id] = sorted(r["id"] for r in roots)
        if len(roots) > 3:
            names = sorted({(r.get("tags") or {}).get("name", "") for r in roots})
            print(f"{t.id}: {len(roots)} top relations: {'; '.join(names[:12])}")
    # Registry order, so a diff shows which trail changed.
    order = [t.id for t in TRAILS]
    path.write_text(json.dumps({k: known[k] for k in order if k in known}, indent=1) + "\n")
    print(f"{len(known)} trails with relations, written to {path.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
