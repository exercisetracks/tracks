# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""API endpoint for tile version info — used by the frontend for cache busting.

Returns the mtime (Unix timestamp) of each PMTiles archive so the frontend
can append ?v={mtime} to tile URLs.  When the underlying file changes
(after a region merge), the mtime changes → new URL → cache miss.

For the web map's merged tiles it also returns `cells`: the per-z8-cell
versions manifest map_store writes (docs/merged-tiles-versions.md), so an
install invalidates only the cells it touched. The per-archive fields and the
single `merged` version stay, for the phone and for clients from before the
manifest, and as the fallback when `cells` is null.

It also says, as `publiclands.regions`, which regions' public land comes
from a pack (services.publiclands_packs), so the map can leave those regions
out of the overlay's own public land.

The merged tiles are not served here: /api/tiles/merged/* is the Go tile
server's (go-pmtiles/merged, the tiles-merged service; Caddy routes it), which
reads the same manifest and reproduces `merged` as its fallback version.
"""

from pathlib import Path

from fastapi import APIRouter

from app.config import settings

router = APIRouter(prefix="/tiles", tags=["tiles"])

# The basemap is intentionally NOT here: z0-12 is the static planet_basemap and
# z13-15 the small master_basemap_detail, served as one source split by zoom in
# Caddy. Neither is cache-busted on a region download — new z13-15 detail is
# fetched fresh on the next zoom-in, so the basemap never visibly reloads.
# planet_dem_z7 is listed so the browser's z0-7 relief URL carries a version
# too and is cached for good, instead of revalidated tile by tile.
# master_publiclands is the public-lands packs (services.publiclands_packs),
# a source of its own on the phone.
TILESETS = ["master_dem", "master_contours", "master_overlay", "master_routes", "planet_dem_z7",
            "master_pois", "master_publiclands"]


@router.get("/version")
def tiles_version():
    data_dir = Path(settings.map_data_dir)
    versions = {}
    for name in TILESETS:
        p = data_dir / f"{name}.pmtiles"
        if p.is_file():
            versions[name] = int(p.stat().st_mtime)
        else:
            versions[name] = 0
    # The web map's merged source (map_store.merged_version): all its archives'
    # mtimes. The tiles themselves come from the Go server (tiles-merged).
    from app.services import map_store
    versions["merged"] = map_store.merged_version()
    # Per-cell versions, read from the file the tile server reads too, so the
    # two cannot disagree. An install from before the manifest has none until
    # its first map change; it is written here once rather than waiting.
    manifest = map_store.read_tile_versions()
    if manifest is None and not map_store.tile_versions_path().exists() and data_dir.is_dir():
        map_store.write_tile_versions()
        manifest = map_store.read_tile_versions()
    versions["cells"] = manifest
    # The regions whose public land comes from a pack: the map leaves those
    # regions out of the overlay's own public land, which the pack draws
    # instead (docs/public-lands-plan.md). The manifest's copy when there is
    # one, so this and the tiles' versions describe the same master; absent,
    # like the manifest's, when there are none.
    if manifest is not None:
        regions = (manifest.get("publiclands") or {}).get("regions") or []
    else:
        from app.services import publiclands_packs
        regions = publiclands_packs.master_regions()
    if regions:
        versions["publiclands"] = {"regions": regions}
    return versions
