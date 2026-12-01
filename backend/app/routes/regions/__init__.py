# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Map-region download/management REST API.

Split out of a single ~600-line module into focused, loosely-coupled pieces:
  bbox.py      request validation (parse_bbox) + MAX_NAME_LEN
  crud.py      the REST endpoints (suggest-name / estimate / download / list /
               get / delete / progress / global-downloads) — owns `router`
  thematic.py  build_overlay_part: streaming + legacy overlay (trails/water/
               areas/infra/landuse + POIs) builders
  publiclands.py  the public-lands packs' admin endpoints, included in
               crud's router (so under its /maps prefix)

Builds and removals themselves run in the queue (services.map_builds); the
routes only add to it.

`main.py` mounts `app.routes.regions.router`; the route definitions live in
crud.py and are re-exported here. Route ordering (static `/regions/*` before
dynamic `/regions/{region_id}`) is handled inside crud.py.
"""

from . import publiclands
from .crud import router

router.include_router(publiclands.router)

__all__ = ["router"]
