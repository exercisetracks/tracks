# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The public-lands packs, for an admin (services.publiclands_packs).

Admin only, all three. The packs are the instance's, shared by every account
on it, and a refresh starts downloads of up to gigabytes. Mounted under the
maps router's /maps prefix.
"""

from fastapi import APIRouter, Depends, HTTPException

from app.auth import require_auth
from app.services import publiclands_packs

router = APIRouter(tags=["maps"])


def _admin_only(user) -> None:
    if not getattr(user, "is_admin", False):
        raise HTTPException(403, "Only an admin can manage the public-lands packs")


@router.get("/publiclands")
def publiclands_status(user=Depends(require_auth)):
    """The installed packs, what the index offered at its last check, the
    regions the map serves from packs, and the download, if one runs."""
    _admin_only(user)
    return publiclands_packs.status()


@router.post("/publiclands/refresh", status_code=202)
def publiclands_refresh(user=Depends(require_auth)):
    """Check for packs now: import any dropped in, read the index, fetch what
    the areas want. Runs in the background; progress shows as the "publiclands"
    global download. Fetches again any region an admin removed."""
    _admin_only(user)
    publiclands_packs.request_refresh(explicit=True)
    return {"status": "started"}


@router.delete("/publiclands/{region}")
def publiclands_remove(region: str, user=Depends(require_auth)):
    """Remove a region's pack and rebuild the map without it. The region is
    not fetched again by automatic checks; a refresh brings it back."""
    _admin_only(user)
    try:
        return publiclands_packs.remove_pack(region)
    except publiclands_packs.NotInstalled as e:
        raise HTTPException(404, str(e)) from e
    except publiclands_packs.Busy as e:
        raise HTTPException(409, str(e)) from e
