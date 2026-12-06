# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""API endpoint for tile version info — used by the frontend for cache busting.

Returns the mtime (Unix timestamp) of each PMTiles archive so the frontend
can append ?v={mtime} to tile URLs.  When the underlying file changes
(after a region merge), the mtime changes → new URL → cache miss.

For the web map's merged tiles it also returns `cells`: the per-z8-cell
versions manifest map_store writes (docs/merged-tiles-versions.md), so an
install invalidates only the cells it touched. The per-archive fields version
the web map's sources that are not merged (the relief's), and the single
`merged` version stays for clients from before the manifest, and as the
fallback when `cells` is null. Only the web map reads any of this: the phone's
style carries no versions (map_style._serve says why).

Unlike the tiles, this needs a sign-in. `cells` lists every z8 cell this
server has map data in: to anyone who could reach the server, one request said
where its people had downloaded their areas, which is roughly where they live
and train. The web map asks with its sign-in. The tiles themselves stay open
(Caddy sends them to the tile servers without asking the backend), so this
takes away the list, not the areas: a crawl of low-zoom tiles still finds
them (docs/security.md tells installs so, and what to do about it).

The merged tiles are not served here: /api/tiles/merged/* is the Go tile
server's (go-pmtiles/merged, the tiles-merged service; Caddy routes it), which
reads the same manifest and reproduces `merged` as its fallback version.
"""

from pathlib import Path

from fastapi import APIRouter, Depends

from app.auth import require_auth
from app.config import settings

router = APIRouter(prefix="/tiles", tags=["tiles"])

# The basemap is intentionally NOT here: z0-12 is the static planet_basemap and
# z13-15 the small master_basemap_detail, served as one source split by zoom in
# Caddy. Neither is cache-busted on a region download — new z13-15 detail is
# fetched fresh on the next zoom-in, so the basemap never visibly reloads.
# planet_dem_z7 is listed so the browser's z0-7 relief URL carries a version
# too and is cached for good, instead of revalidated tile by tile.
# master_publiclands is the public lands around the areas (map_store), a
# source of its own on the phone.
TILESETS = ["master_dem", "master_contours", "master_overlay", "master_routes", "planet_dem_z7",
            "master_pois", "master_publiclands"]


@router.get("/version", dependencies=[Depends(require_auth)])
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
    return versions
