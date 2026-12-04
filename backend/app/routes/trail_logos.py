# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Serve long-trail emblem images.

The emblems ship with the image, in backend/trail_logo_defaults/<trail id>.png
(96 px squares), keyed by the trail's id in the registry (trail_registry.py).
Any trail without one is drawn as a coloured badge by the clients
(frontend trailBadge.js), so a missing logo never breaks the map.

Licensing, decided by the maintainer: most of these are the trail
organisations' own marks, not freely licensed. Tracks is non-commercial and
uses each mark only to say which trail a line on the map is (nominative use),
and REUSE.toml names each organisation as the holder rather than claiming
them under this repository's licence. If a holder asks for its mark to be
removed, delete the file; the badge takes its place.

These used to be downloaded from Wikimedia Commons at every start. That made
each server call out to a third party on boot, covered only the seven trails
Commons has, and the copy into map-data happened only when the folder was
empty, so an existing install never received a logo added later. Serving
the bundled set in place fixes all three.

An admin can still drop map-data/trail_logos/<id>.png to override or add one;
that folder wins over the bundled set.
"""

from __future__ import annotations

import re
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from app.config import settings

router = APIRouter(prefix="/maps", tags=["maps"])

_BUNDLED = Path(__file__).resolve().parents[2] / "trail_logo_defaults"

# A trail id becomes a path, so it is held to the registry's slug shape: no
# dot or slash can reach the filesystem.
_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,40}")


def _override_dir() -> Path:
    return Path(settings.map_data_dir) / "trail_logos"


def _dirs() -> list[Path]:
    return [d for d in (_override_dir(), _BUNDLED) if d.is_dir()]


def logo_path(logo_id: str) -> Path | None:
    """The emblem for a trail id, the admin's copy first, or None."""
    if not _ID.fullmatch(logo_id):
        return None
    for d in _dirs():
        p = d / f"{logo_id}.png"
        if p.is_file() and p.stat().st_size > 0:
            return p
    return None


@router.get("/trail-logos")
def list_trail_logos():
    """Which trails have an emblem, so clients ask only for those."""
    ids = {p.stem for d in _dirs() for p in d.glob("*.png") if _ID.fullmatch(p.stem)}
    return {"ids": sorted(ids)}


@router.get("/trail-logos/{logo_id}.png")
def get_trail_logo(logo_id: str):
    p = logo_path(logo_id)
    if p is None:
        raise HTTPException(404, "no logo for this trail")
    # Logos change only with a release; a day's cache keeps the map from
    # asking again on every load without pinning a replaced one for long.
    return FileResponse(str(p), media_type="image/png",
                        headers={"Cache-Control": "public, max-age=86400"})
