<!--
SPDX-FileCopyrightText: 2026 Hawk Fugagli
SPDX-License-Identifier: AGPL-3.0-or-later
-->

> Audit written 2026-11-28, for the planning map on the desktop (`/maps`). The phone gets the same pass next, where power matters as much as speed; §5 lists what carries over.

# Desktop map performance: audit and options

*How it was measured: a temporary page mounted the planning map's own hooks (`useMapInit`, `useLayerToggles`, `useRegionDownload`, `usePublicLandLabelRank`, `use3D`, wired as `MapView` wires them) and drove them through scripted pans and zooms. It ran in headless Chromium on this machine's GPU (AMD Radeon, Renoir) at 1600×1000, through a logging proxy in front of the development stack, with the two areas installed here: one around a mid-sized city, one around a small town. Each variant changed one thing in that page and left the shipped code alone otherwise. Times are medians of three runs, unless a table says otherwise. The page was deleted afterwards (§6 says how to rebuild it). The only other change was correcting the stale comments F5 names.*

---

## 0. Summary

### Why the city reloads

**The map throws its tile cache away after almost every zoom.**

`usePublicLandLabelRank` picks which public-land names to print, and applies its choice with `map.setFilter("publiclands_labels", …)` 250 ms after every move. That layer draws from the merged `tiles` source, the one nearly every layer draws from. In MapLibre a filter change re-lays out the layer's whole source: `Style._updateLayer` marks the source for reload, and `TileManager.reload()` empties the out-of-view cache and re-parses every tile on screen (`maplibre-gl/src/tile/tile_manager.ts:262`). The name list depends on the integer zoom and on the names granted so far, so it changes on nearly every zoom step and on pans into new land.

In the example — zoom into the city, pan away, zoom out, zoom back in — the city's tiles had been dropped from memory several times before the return. They come back from the browser's disk cache, so no request is made, and are parsed again on the single worker. Returning to the city at z15 takes 275 ms until the screen is complete, and 734 ms until the label filter's own re-parse is done. None of its 12 tiles come from memory. With the filter taken out, it takes 70 ms, with all 12 from memory.

### Findings

| # | Sev | Finding |
|---|---|---|
| F1 | **High** | The public-land label ranking (`setFilter`) re-parses the map and empties the tile cache after almost every zoom. This is the city example. |
| F2 | **High** | The 3D motion LOD hides and restores label layers with `setLayoutProperty("visibility")`. That is two re-parses of every source with labels per tilted pan, 6 reloads in all, and the labels return only when the second one finishes: 1.3–1.5 s per tilted pan. |
| F3 | **High** | One worker parses everything. One is MapLibre 6's default on Chrome and Firefox, and the merged tile carries every layer of the map. |
| F4 | **High** | Almost half of all tile requests (332 of 708) ask for terrain that cannot exist. The web `dem` source declares maxzoom 16 over a z8–12 archive. The 404s are never cached, repeat on every visit, and count against the same proxy request limits the merged tile was built for. |
| F5 | Medium | Installing, removing or rebuilding an area changes the one version every merged tile URL carries. The browser's cached copy of the whole world (the unchanged planet basemap included) is abandoned, and so is the server's cache of joined tiles. |
| F6 | Medium | Cold merged tiles are slow to make. 22–50 ms of each is pure-Python PMTiles directory parsing, repeated for every tile. A z13–15 tile outside an installed area takes 170–265 ms, cut down from the planet's z12 tile in Python. Production runs two uvicorn workers. |
| F7 | Medium | Every page load fetches its first screen twice. The first fetch is unversioned (`no-cache`, no ETag), so it can never be reused. |
| F8 | Low-Medium | The in-memory tile cache holds five zoom levels' worth, about 75 merged tiles at 1600×1000. A longer pan evicts where it started. |
| F9 | Low | The landcover overview (maxzoom 7) is cut again in the worker for every tile from z8 to z13. Once F4 is fixed, that cost is too small to measure here. |
| F10 | Low | Six GeoJSON sources add 72 tile jobs per new zoom level to the same worker, empty or not. |

Checked and fine: a tab switch and the 5-minute version poll reload nothing when nothing changed (`refreshTiles` compares URLs before `setTiles`). Versioned merged tiles are cached as immutable and come back from the browser's disk cache with no request.

### Options, by size

| Tier | Change | Measured or expected effect | Size |
|---|---|---|---|
| 1 | The F1–F3, F7–F8 client fixes (§4.1) | The scenario's tile work 24.5 → 7.6 s. A zoom-in complete in 373 ms instead of 734, with no re-parse after. The city back in 55 ms, all from memory. Tilted pans 1.4 → 0.4 s, and smooth (§3.4). Each page load about 0.9 MB lighter | A day or two, frontend only |
| 1 | DEM maxzoom 12, the dead Caddy block removed, a PMTiles directory cache, a cached `version()` (§4.1) | Requests 708 → 377, with no 404s. The scenario 7.6 → 6.7 s, the city back in 20 ms. Cold tiles at z8–12 made in 1–4 ms instead of 26–41 | Hours, frontend + Caddy + backend |
| 2 | Per-cell tile versions (§4.2) | An area install refetches only that area | Days |
| 2 | Join tiles when an area is published, serve them from go-pmtiles (§4.2) | Cold tiles in installed areas ~1 ms on the server, against 4–25 ms after Tier 1 and 20–80 ms today | Days |
| 2 | Idle prefetch, smaller tiles, label ranks baked at build (§4.2) | New ground without waiting for the network | Days each |
| 3 | Desktop offline areas from the phone's packs (§4.3) | Tiles are local reads; works with no server | Weeks |
| 3 | A Go tile server in place of the Python join (§4.3) | Every cold tile in milliseconds, on all cores | A week or two |

### Recommendation

Do all of Tier 1 first. It is where most of the measured time goes, it changes nothing that is served, and every later tier assumes it. Then per-cell versions, which matter most to "always up to date" because they stop each install from costing everyone their cache. After that, choose between joining at publish time (Tier 2) and the Go server (Tier 3) for cold tiles. Desktop offline areas are the overhaul worth planning for, because the phone already works that way.

### Decisions for the maintainer

1. **Which tiers to do now.**
2. **Labels during a tilted pan** (F2). Both options remove the re-parses (§4.1 item 2, frame times in §3.4):
   - keep shedding them, with the render-only gate (recommended). This is the smoothest option. Its cost is one private MapLibre field write, kept behind a helper with a test;
   - or stop shedding. This is the simplest, and costs 1–2 ms a frame on the first drag over new ground.
3. **Memory for the tile cache** (F8, §3.5):
   - 10 zoom levels, about 0.3 GB more than now;
   - 20 levels, about 0.6 GB more;
   - or 20 where the browser reports 8 GB or more and 10 elsewhere (recommended).
4. **Per-cell versions** (§4.2) need the POI archive to stop being rebuilt whole. Is that acceptable, or should POIs stay on a global version?
5. **Trails at z10–11** (§4.2 item 5): may those zooms show fewer short paths, for lighter tiles? This matters only if that item is chosen.

---

## 1. How a tile reaches the screen

1. **Page load.** `useMapInit` waits for `spriteVersion()`, then creates the map with `webStyle()`, whose merged URL has no `?v=`. MapLibre fetches the first screen with `Cache-Control: no-cache` and no validator, so it is a full download every time. On `load`, `refreshTiles` reads `/api/tiles/version` and points the source at the versioned URL, which reloads the source and fetches the same screen again, this time cacheable for good.
2. **The request.** The `pmt://` protocol handler fetches the tile from a worker. The request goes to Caddy on port 80, which is HTTP/1.1 to a browser, so six connections per host (an HTTPS proxy in front usually adds HTTP/2). From there it goes to uvicorn: two workers in production, four in development.
3. **The join** (`app.services.merged_tiles`). Six `stat()` calls make the version, and an LRU of 2048 joined tiles is kept per process, keyed by version. On a miss, for each of six archives:
   - `Reader.get()` parses the header, root directory and leaf directory in pure Python, every call;
   - gunzip;
   - rename the layers.
   For z13–15, routes, contours and POIs are cut down from their highest zoom in Python (decode, clip, encode), and outside an installed area the planet's z12 tile is too. The pieces are concatenated and gzipped at level 6. The response is immutable when versioned, has no ETag, and is a 204 when empty.
4. **The browser.** Versioned tiles stay in the HTTP cache for good. One worker parses each tile: every source-layer the style uses, a bucket for every visible layer, glyph and icon layout. Also on that worker:
   - the `basemap_overview` split jobs (F9);
   - the GeoJSON sources' tile jobs (F10).
5. **Memory.** A tile that leaves the screen goes into the out-of-view cache: about the tiles in view × 5 zoom levels. That cache is emptied whenever its source reloads (F1, F2, F5).

The steps cost, for one new screen at z12–14 in an installed area:

| Step | Cost |
|---|---|
| Server, cold | 12–15 tiles × 20–80 ms, two at a time in production |
| Server, warm | ~3 ms a tile (go-pmtiles answers its own tiles in ~1 ms) |
| Network | 60–160 KB a tile at z8–12 near the city (§3.8), plus 12–20 DEM requests at z≥13 |
| Parse | ≈600 ms for a new zoom level's screen on one worker, ≈370 ms on four (§3.3) |
| Reloads | each re-parses the screen and empties the cache |

## 2. Findings in detail

#### F1: High. The label ranking re-parses the map after almost every zoom

`usePublicLandLabelRank` grants each public-land name a grid cell, then writes the granted names into the layer's filter (`usePublicLandLabelRank.js:91`). It runs 250 ms after `moveend` and `zoomend`, and whenever the merged source reports itself loaded.

In MapLibre, `setFilter` goes through `Style._updateLayer` (`style.ts:1554`), which marks the layer's *source* for reload. `TileManager.reload()` (`tile_manager.ts:262`) then empties the out-of-view cache and re-parses every tile on screen. `publiclands_labels` draws from `tiles`, so the whole map is re-parsed, not one layer.

`setFilter` returns early when the filter is unchanged (`style.ts:1342`), but this filter rarely is:

- the allowed list is "granted at or below the current integer zoom", so it changes with every zoom step;
- every pan into new land grants new names;
- the reload ends in a `sourcedata` event that schedules the ranking again. New tiles bring new candidates, so one move can cost two reloads.

Measured over the example and the zooms that lead into it (the first 15 steps of §3.1): 16 reloads. 407 merged tiles were parsed where 120 were needed, and none came back from memory. Without the ranking, 42 did.

**Resolved** by the [public-lands rework](public-lands-plan.md): names are ranked when the tiles are built (`label_z`), and `usePublicLandLabelRank` is gone, on the phone as well as the web.

#### F2: High. 3D sheds labels by re-parsing the map, twice per pan

On the first move frame of a tilted pan, `use3D` hides every symbol layer except a short keep-list with `setLayoutProperty(id, "visibility", "none")` (`use3D.js:130`). It restores them 240 ms after the camera settles (`use3D.js:142`). Each of those writes is `_updateLayer`, as in F1:

- the first re-parses each source with a hidden layer, so the worker drops those layers' buckets;
- the second re-parses again to rebuild them.

The labels reappear only when the second re-parse finishes. Measured (§3.2):

- 6 reloads per tilted pan, two for each of three sources;
- 1.3–1.5 s from the start of a 300 ms pan to a finished screen, against 0.4 s without the gate;
- tilting into 3D cost 8 reloads and dropped 196 cached tiles (430 with a 40-level cache).

MapLibre can skip a layer without the worker. Placement checks only a layer's minzoom and maxzoom (`style/pauseable_placement.ts:108`), and drawing checks `isHidden()` (`render/painter.ts:376`). §4.1 uses that.

#### F3: High. One worker parses everything

MapLibre 6 starts one worker on Chrome and Firefox (`util/worker_pool.ts:61`; Safari gets half the cores, up to three). That default came from MapLibre's benchmarks with ordinary tiles. A merged tile is not ordinary: at z10–12 near the city it is 100–160 KB gzipped (§3.8) and carries the basemap, the overlay, the routes, the contours and the POIs. The overview cuts (F9) and every GeoJSON source's tile jobs (F10) queue on the same thread.

Measured with F1, F2 and F8 fixed (§3.3), one worker against four:

- zoom-ins 599 → 373 ms;
- zoom-outs 643 → 309 ms;
- the whole scenario 11.2 → 7.6 s.

Two workers get most of the way there. Six or eight add nothing measurable.

#### F4: High. Terrain requests for tiles that cannot exist

The web `dem` source is declared z8–16 (`pages/maps/style/sources.js:66`), and `master_dem` holds z8–12. Above z12 every DEM tile is a 404:

- 12–20 of them per screen;
- never cached. go-pmtiles answers 404 above an archive's maxzoom, Caddy adds `Cache-Control` to successful tiles only (`@other_tiles`, `Caddyfile:221`), and MapLibre keeps no errored tile (`tile_manager.ts:830`);
- so they are requested again on every visit.

In the scenario that came to 332 of 708 requests. Declaring maxzoom 12 removed every one of them (§3.2, F against E). New ground at z14 was then complete in 100 ms instead of 149, because its tiles no longer queued behind terrain requests. The returns, already drawn from memory, finished in 18–20 ms instead of 47–55. On a plain-HTTP install they take half of the six connections the real tiles queue for. Behind a proxy with request limits — the reason the merged tile exists (`merged_tiles.py` docstring) — they count as much as real tiles do.

Outside installed areas, a z8–12 DEM tile is an empty 204, and those are fine. They are cached under the version like any tile, and MapLibre 6 treats an empty terrain tile as loaded with no data (`raster_dem_tile_source.ts:72`).

**The Caddyfile's `master_dem` block never runs.** It was written to turn those 204s into 404s and to mark DEM tiles immutable (`Caddyfile:152`). Caddy reads a wildcard in the middle of a path (`/api/tiles/master_dem/*.webp`) as a glob within one path segment, so `/api/tiles/master_dem/11/354/712.webp` never matches and falls through to `@other_tiles`. The responses show it. A DEM tile outside the areas comes back as a 204, not the block's 404, and without `?v=` it is marked `no-cache`, as `@other_tiles` marks it, not immutable. That is lucky, because a 404 is never cached and a 204 is. The block and its comment describe behaviour that does not happen, so delete it rather than fix it (§4.1 item 6).

The phone's style does not have this problem: `map_style._fit_to_available_tiles` clamps each source to its archive. The web builds its own style and is not clamped.

#### F5: Medium. One version for the whole world

`merged_tiles.version()` joins the mtimes of six archives, and every merged URL carries it. Installing or removing an area rewrites four of them (`map_store`: basemap detail, DEM, contours, overlay). Every merged URL then changes:

- the planet basemap's z0–12 tiles, which never change;
- every other area;
- the server's cache of joined tiles, which is keyed by the version.

All of that has to be fetched and made again. This is the right *correctness* rule applied at the coarsest grain. The phone's packs already have the fine grain: `map_packs.cell_version` hashes only the areas near one z8 cell, "so a rebuild somewhere else does not invalidate a phone's packs for the rest of the country" (`map_packs.py` docstring).

Comments in `useRegionDownload.js`, in `refreshTiles` and on `TILESET_NAMES` said that only the changed sources refresh and that the basemap never reloads. That stopped being true when the basemap moved into the merged source, and they were corrected with this audit.

#### F6: Medium. Cold merged tiles are slow to make

Measured inside the backend container, per cold tile:

| | z4–12 | z13–15 in an area | z13–15 outside areas |
|---|---|---|---|
| The city's area | 19–37 ms | 52–78 ms (overzoom 18–42) | |
| The town's area | | 47–52 ms | |
| Denver | | | 170–265 ms (overzoom 120–164) |
| Warm (LRU hit, through Caddy) | ~3 ms | ~3 ms | ~3 ms |

22–50 ms of every cold tile is `pmtiles.reader.Reader.get()` re-reading and re-parsing directories in pure Python (measured with the fix, §4.1 item 7). It does this on every call: planet root 2.4 ms + leaf 5.6, detail leaf 4.3, overlay 5.4, routes 3.8, POIs 3.6, contours ~1. That is most of a z≤12 tile.

Production runs two uvicorn workers. With the GIL, that is about two tiles made at a time, so a cold z14 screen outside an area is ~12 × 200 ms / 2 ≈ 1.2 s of server time before the browser has anything to parse. Each process keeps its own 2048-tile LRU, and the LRU is lost on every restart and on every version change (F5).

**Resolved** by the Go tile server (`go-pmtiles/merged`, the `tiles-merged` service), which replaced the Python join; see [merged-tiles-spec.md](merged-tiles-spec.md).

#### F7: Medium. The first screen is fetched twice

`useMapInit` creates the map from `webStyle()`, whose merged URL has no version (`useMapInit.js:96-100`). Unversioned merged tiles are `no-cache` with no ETag (`routes/tiles.py:44`), so they are downloaded in full every time. After `load`, `refreshTiles` switches to the versioned URL: a source reload, and the same screen fetched again.

In the test page: 12 unversioned and 12 versioned z4 tiles, 1.87 MB, on every load. In a returning browser the versioned set comes from disk and the unversioned set is downloaded again. At z4 that is ~0.9 MB per page load. A deep link at z12 costs a whole z12 screen.

#### F8: Low-Medium. The tile cache is five zoom levels deep

`maxTileCacheZoomLevels` defaults to 5, so the cache holds the tiles in view × 5: 75 merged tiles at 1600×1000. The comment at `useMapInit.js:120` is right to avoid a fixed `maxTileCacheSize`, which thrashed in 3D. `maxTileCacheZoomLevels` grows the dynamic size instead.

Measured with every other browser fix in (variant F at four depths, §3.5): wander eight steps east at z14, then jump back to the start.

| Zoom levels kept | Merged tiles held | Start tiles from memory | Time to show the start again |
|---|---|---|---|
| 5 (default) | 75 | 0 of 12 | 78 ms |
| 10 | 150 | 12 of 12 | 17 ms |
| 20 | 300 | 12 of 12 | 17 ms |
| 40 | 600 | 12 of 12 | 18 ms |

Nothing else in the scenario changed with depth beyond noise. The cost is memory, also in §3.5.

#### F9: Low. The landcover tint is cut again for every tile

`basemap_overview` (maxzoom 7, `sources.js:152`) exists so `landcover_overview` can stretch the z7 landcover to z15. MapLibre 6 covers a vector source up to max(its maxzoom, map maxZoom − zoomLevelsToOverscale) = 13 (`tile_manager.ts:557`). Each of those tiles is cut from the z7 parent in the worker (`vector_tile_source.ts:267`).

That is 12 extra worker jobs per screen at z8–13, and 4 at z14–15. With F4 still in place, removing the source took the zoom steps about 10% faster and the scenario from 7.5 s to 6.9 s. Once F4 was fixed, it made no measurable difference (§3.2, G against F). It is not worth changing on the desktop for its own sake. It may matter on slower machines, and on the phone, where its style overzooms the same tint (§5).

#### F10: Low. GeoJSON sources queue on the same worker

`activity_preview`, `custom_tracks`, `saved_places`, `activity_tracks`, `regions` and `regions-union` each make a tile job per covering tile: 72 jobs per new zoom level at this size. They were empty in the test page. In the app they hold the user's activities and tracks, and a large `setData` occupies the worker while map tiles wait behind it. They were not measured separately. More workers (F3) take most of the sting out, and the small user sources could share one source.

#### Notes

- **HTTP/1.1.** Caddy serves plain HTTP on port 80, and browsers speak HTTP/2 only over TLS. Installs behind the README's HTTPS proxies get HTTP/2 to the browser. A plain-HTTP LAN install gets six connections per host, and F4 fills about half of them.
- **Trail masks.** `maskedTrailFilters` (`useRegionDownload.js:164`) is a `setFilter` on merged layers too. It runs only when the installed areas change, which is rare enough not to matter, but it is the same mechanism as F1.

## 3. Measurements

### 3.1 Method

**The page.** A temporary page under `frontend/src/__perf__/` mounted the planning map's hooks as `MapView` wires them. It wrapped four MapLibre internals to count what each move cost:

- source reloads (`TileManager.reload`);
- cache resets, and how many tiles each one dropped;
- tiles taken back from the out-of-view cache;
- tile jobs (`_loadTile`), with their durations.

Each variant set one knob in the page's query string, standing in for one fix:

| Knob | Stands in for |
|---|---|
| `labels=0` | F1. The ranking hook is not mounted, so the public-land names never draw. The fix in §4.1 keeps them on a source of their own, so this is the most that fix can gain. |
| `cacheLevels=N` | F8: `maxTileCacheZoomLevels` N; 40 unless a table says otherwise. |
| `workers=N` | F3: `setWorkerCount(N)` before the map is made. |
| `gate=0` | F2, with no LOD. Once the initial toggles are applied, `use3D`'s visibility writes are dropped. |
| `gate=render` | F2, with the render-only gate of §4.1 item 2. |
| `demMax=12` | F4: the `dem` source declared with maxzoom 12. |
| `overview=0` | F9: `basemap_overview` and its layer removed. |

**The browser.** Playwright's Chromium, at 1600×1000. It ran headless but on the real GPU (`--use-gl=angle --use-angle=gl-egl --ignore-gpu-blocklist --enable-gpu`, AMD Renoir), with a new profile and an empty HTTP cache for every run.

**The network.** A small proxy on port 4090, in front of the development stack, logged every request.

- After one warm-up run it answered repeated tile requests from memory. The variants therefore compare what the browser does, not how warm the server was.
- With `delay=40` it added 40 ms to every request (§3.7).
- For cold tiles it passed every request through (§3.6).
- It speaks HTTP/1.1, like Caddy on port 80, so the browser kept six connections to it.

**The scenario.** 31 steps. Each is a jump unless marked otherwise.

1. Load at z4 over the US. The city's area at z10, then zoom in to z12, z13, z14 and z15 (the city).
2. Pan three screens away at z15. Zoom out to z13, z11 and z9.
3. Back to the city at z15. Out to z9, and back again.
4. Tilt to 60° at z13, north of the city. Three eased pans of half a screen each (300 ms). Untilt.
5. Wander: a z14 start south of the city, then eight steps east of 1¼ screens each. Back to the wander start.
6. A tab switch (`visibilitychange`).

**Two times per step**, both measured from the camera move:

- *screen*: until every tile in view is loaded and drawn (`areTilesLoaded() && loaded()`);
- *done*: until the last tile job the move started has finished, re-parses included.

Where they differ by more than 15 ms, the tables show both as *screen / done*. A re-parse leaves the old tiles drawn while it runs, so *done* is the cost to the CPU and the moment late changes land, rather than a blank screen.

**Repeats.** Each variant ran three times unless a table says otherwise, interleaved: every variant once, then every variant again. The tables give medians. Between runs, the same step typically differed by a factor of 1.4 between fastest and slowest. Gaps under about 25% between two variants on one step are noise, and no claim rests on one.

### 3.2 The fixes one at a time

Each variant adds one change to the one above it:

| | Variant |
|---|---|
| A | As shipped |
| B | A, without the label ranking (F1) |
| C | B, with a 40-level tile cache (F8) |
| D | C, with four workers (F3) |
| E | D, without the 3D label gate (F2) |
| F | E, with DEM maxzoom 12 (F4): every Tier 1 change that runs in the browser, except F7 |
| G | F, without `basemap_overview` (F9) |
| A4 | A, with four workers and nothing else |

Times in ms, medians of three runs. Steps of a kind are averaged: five zoom-ins, three pans, three zoom-outs, three tilted pans and eight wander steps.

| Variant | Zoom in | Pan at z15 | Zoom out | Back to the city | Tilt to 60° | Tilted pan | Wander at z14 | Back to wander start | All 31 steps |
|---|---|---|---|---|---|---|---|---|---|
| A | 734 / 1307 | 179 | 782 / 1702 | 275 / 734 | 1361 / 2682 | 1364 / 1472 | 177 | 147 | 24.5 s |
| B | 589 | 195 | 535 | 70 | 1668 / 2048 | 1512 / 1743 | 168 | 171 | 15.1 s |
| C | 567 | 202 | 545 | 64 | 1379 / 1760 | 1338 / 1537 | 164 | 48 | 13.8 s |
| D | 502 | 166 | 427 | 81 | 1684 | 1306 | 180 | 47 | 12.3 s |
| E | 373 | 156 | 309 | 55 | 1066 | 400 | 149 | 47 | 7.6 s |
| F | 361 | 116 | 286 | 20 | 1099 | 403 | 100 | 18 | 6.7 s |
| G | 361 | 138 | 289 | 23 | 1112 | 372 | 115 | 21 | 6.9 s |
| A4 | 479 / 880 | 138 | 630 / 1061 | 157 / 535 | 1339 / 1971 | 1198 | 139 | 111 | 17.6 s |

Work done over the whole scenario:

| Variant | Reloads | Tiles dropped (3D / all) | Merged tiles parsed | City return from memory | Wander return from memory | Requests | 404s |
|---|---|---|---|---|---|---|---|
| A | 43 | 227 / 364 | 837 | 0 of 12 | 0 of 12 | 710 | 333 |
| B | 25 | 304 / 304 | 518 | 12 of 12 | 0 of 12 | 709 | 333 |
| C | 27 | 469 / 469 | 503 | 12 of 12 | 12 of 12 | 709 | 333 |
| D | 25 | 457 / 457 | 502 | 12 of 12 | 12 of 12 | 710 | 333 |
| E | 1 | 46 / 46 | 277 | 12 of 12 | 12 of 12 | 708 | 332 |
| F | 1 | 46 / 46 | 277 | 12 of 12 | 12 of 12 | 377 | 0 |
| G | 1 | 46 / 46 | 277 | 12 of 12 | 12 of 12 | 374 | 0 |
| A4 | 42 | 223 / 383 | 799 | 0 of 12 | 0 of 12 | 708 | 332 |

What the table shows:

- **F1, A to B.** The city returns in 70 ms instead of 275 ms, with a re-parse running on to 734 ms. All 12 of its tiles come from memory, against none. Reloads fall from 43 to 25, and all 25 that remain are 3D's. The worker parses 518 merged tiles instead of 837. Every zoom stops at its first complete screen: the zoom-ins and zoom-outs finished 1.3 and 1.7 s after the move in A.
- **F8, B to C.** After eight screens of wandering, the start comes back in 48 ms instead of 171 ms, all of it from memory.
- **F3, C to D.** Zoom-outs are 545 → 427 ms. Most other steps are within noise, because the 3D re-parses still dominate. §3.3 measures workers with those gone.
- **F2, D to E.** A tilted pan is finished in 400 ms instead of 1.3 s. Tilting in takes 1.1 s instead of 1.7 s. Reloads fall from 25 to 1, and the one left is MapLibre's own: `setTerrain` reloads the DEM source when terrain is first attached (`ui/map.ts:2975`).
- **F4, E to F.**
  - Requests fall from 708 to 377, and the 404s from 332 to none.
  - New ground at z14 is complete in 100 ms instead of 149, and pans at z15 in 116 ms instead of 156: the tiles no longer queue behind terrain requests.
  - The returns, already drawn from memory, finish in 18–20 ms instead of 47–55.
- **F9, F to G.** No difference beyond noise. Before F4 was fixed, the same change took E's zoom-ins from 364 to 329 ms, its zoom-outs from 308 to 277 ms and the scenario from 7.5 to 6.9 s (three runs each).
- **A4.** Four workers alone, with every reload left in, take the scenario from 24.5 s to 17.6 s. The re-parses spread across the workers, but each one still empties the cache.

From A to F, which is every Tier 1 change that runs in the browser:

- the scenario takes 6.7 s of tile work instead of 24.5 s;
- the city comes back in 20 ms. As shipped, it took 275 ms, followed by a re-parse that ran to 734 ms;
- a zoom-in is complete in 361 ms, with nothing after it. As shipped, it took 734 ms and then re-parsed until 1307 ms;
- a tilted pan is finished in 403 ms instead of 1.4 s;
- new ground at z14 takes 100 ms instead of 177 ms;
- 377 requests are made instead of 710.

### 3.3 How many workers

Variant E (F1, F2 and F8 fixed, F4 not) with one to eight workers, three runs each. The times are *done* times, which here equal the *screen* times.

| Workers | Zoom in | Zoom out | Wander at z14 | Tilted pan | Tilt to 60° | All 31 steps | Runs |
|---|---|---|---|---|---|---|---|
| 1 | 599 | 643 | 192 | 439 | 1290 | 11.2 s | 3 |
| 2 | 440 | 405 | 138 | 454 | 1184 | 8.4 s | 3 |
| 4 | 373 | 309 | 149 | 400 | 1066 | 7.6 s | 3 |
| 6 | 458 | 313 | 140 | 401 | 1105 | 8.1 s | 3 |
| 8 | 381 | 302 | 138 | 409 | 1032 | 7.5 s | 3 |

- Two workers take most of the gain, and four take the rest. Six and eight add nothing measurable.
- The zoom steps gain most, because each brings a whole screen of new tiles to parse at once.
- Wander steps parse fewer tiles each (12 at z14), so they gain less.

This machine has 16 logical cores, so the plateau at four is not a hardware limit. On a machine with four logical cores, half of them (two) leaves room for the page itself.

### 3.4 Tilted pans, frame by frame

At z13 and 60° of tilt, north of the city: three drags of 1.5 s each, east, east again, then back west across both. F1, F3 and F8 were fixed, and the 3D gate ran in each of its three modes. There were three runs of each mode, so nine drags per mode.

- *Frame times* are the gaps between `requestAnimationFrame` callbacks during the drag.
- *Settle* runs from the end of the drag until the last tile job it caused has finished.

The display refreshes at 60 Hz, so a 1.5 s drag has 90 frames to draw.

| 3D gate | Frames drawn | Mean frame | p95 | Worst frame | Frames over 50 ms | Settle | Reloads | Tiles dropped |
|---|---|---|---|---|---|---|---|---|
| As shipped | 68–73 | 21.9 ms | 50.0 ms | 66.7 ms (50–83) | 3 (1–5) | 856 ms | 6 | 22 |
| None | 81–92 | 17.4 ms | 16.8 ms | 33.4 ms (17–67) | 0 (0–1) | 24 ms | 0 | 0 |
| Render-only (§4.1 item 2) | 89–92 | 16.9 ms | 16.7 ms | 33.3 ms (17–50) | 0 | 26 ms | 0 | 0 |

The figures are per drag: medians of the nine, with the range in brackets.

- **As shipped**, a drag draws about 70 of its 90 frames, and one to five frames take 50–83 ms. After the drag ends, the map spends another 0.86 s re-parsing tiles it already had. That is six reloads, each re-parsing every tile in view.
- **In both other modes** nearly every frame is on time, and the map has settled 25 ms after the drag. On new ground it settles within 80 ms.
- **No gate against the render-only gate.** They differ only on the first drag of each run. With no gate it averages 18.0–18.9 ms a frame; with the render-only gate, 16.8–17.2 ms. That is the cost the gate exists to avoid: with no gate, the layers it would hide are placed and drawn for every new tile. From the second drag on, the two are within 0.5 ms of each other.

### 3.5 Cache depth: what it buys and what it costs

**What it buys.** The scenario with every browser fix in (variant F) at four depths of the tile cache. Two runs each, and three at 40 levels.

| Zoom levels kept | Merged tiles held at 1600×1000 | Back to the wander start | Its tiles from memory | All 31 steps |
|---|---|---|---|---|
| 5 (default) | 75 | 78 ms | 0 of 12 | 6.5 s |
| 10 | 150 | 17 ms | 12 of 12 | 6.1 s |
| 20 | 300 | 17 ms | 12 of 12 | 6.1 s |
| 40 | 600 | 18 ms | 12 of 12 | 6.7 s |

- **Ten levels are enough for this scenario.** The wander is its longest trip away, about 100 new tiles at z14 before the jump back. A longer trip needs more depth. Each new z14 screen adds about 12 tiles, so 20 levels hold roughly the last 25 screens.
- **An evicted tile is still in the browser's HTTP cache**, because versioned tiles are immutable there. Coming back to it costs a parse, not a download: 78 ms for a screen on four workers, against 17 ms from memory.
- The totals differ by less than the noise.

**What it costs.** This is the memory of the whole browser after 34 jumps: ten each at z10, z12 and z14 across the city's area, then the city at z15, z13, z11 and z9. It was read 1.5 s after the last jump settled.

Two sets of runs are combined. Variant E ran once at each of four depths, and F twice at each of two. The DEM fix made no difference to memory, because MapLibre never kept the failed terrain tiles.

| Zoom levels kept | Merged tiles held | Terrain tiles held | Browser memory (PSS) | GPU memory | Main-thread JS heap | Runs |
|---|---|---|---|---|---|---|
| 5 (default) | 75 | 75 | 1.43–1.46 GB | 406–407 MB | 196–234 MB | 3 |
| 10 | 150 | 150 | 1.62 GB | 520 MB | 324 MB | 1 |
| 20 | 300 | 171 | 1.72–1.78 GB | 703–710 MB | 370–402 MB | 3 |
| 40 | 330 | 171 | 1.80 GB | 734 MB | 396 MB | 1 |

Before the jumps, at z4, the browser used about 0.7 GB of process memory and 149 MB of GPU memory.

- **Memory follows the tiles visited, up to the limit.** The 40-level cache was not full: the jumps had loaded only 330 merged tiles.
- **Going from 5 to 20 levels cost about 0.6 GB**: 0.25–0.34 GB of process memory and 0.3 GB of GPU memory.
  - For that, the cache held 225 more merged tiles, 96 more terrain tiles and 154 more overview tiles. That is about 2.7 MB per extra merged tile, with its share of terrain and overview.
  - Terrain was not full at 20 levels (171 of 300), so a long session at z12 and below would add to it.
- **Ten levels cost about half as much**, 0.27 GB, in one run.
- The GPU here is integrated, so its memory comes out of system memory too.
- `performance.memory` saw only the main thread's heap, about a third of the growth. It is not a useful measure of a map's memory.

### 3.6 Cold tiles, end to end

This run zoomed from z11 to z15 over ground no earlier run had visited. The proxy passed every request through, so the server's cache was cold for these tiles too. It compares the code as shipped (A) with every browser-side Tier 1 change (F). Each was run once in each kind of place, and the two variants used neighbouring towns so neither warmed the other's tiles:

- inside the city's area: two neighbouring towns, one for A and one for F;
- outside every area: Denver for A, Colorado Springs for F.

The development stack runs four uvicorn workers; production runs two.

Time until the screen is complete (ms), as *screen / done* where the two differ:

| Zoom | In the area, A | In the area, F | Outside, A | Outside, F |
|---|---|---|---|---|
| z11 | 734 / 1499 | 431 | 455 | 457 |
| z12 | 1014 / 1404 | 511 | 530 | 513 |
| z13 | 760 / 1451 | 479 | 1230 | 946 |
| z14 | 528 | 530 | 1130 | 1129 |
| z15 | 529 | 496 | 964 | 962 |

The server's time for one merged tile at that step (ms), median / slowest:

| Zoom | In the area, A | In the area, F | Outside, A | Outside, F |
|---|---|---|---|---|
| z11 | 61 / 130 | 74 / 129 | 97 / 120 | 109 / 206 |
| z12 | 75 / 235 | 122 / 277 | 110 / 244 | 105 / 282 |
| z13 | 202 / 441 | 150 / 401 | 380 / 993 | 274 / 781 |
| z14 | 201 / 405 | 119 / 455 | 367 / 922 | 373 / 687 |
| z15 | 121 / 285 | 185 / 404 | 414 / 762 | 351 / 562 |

- **In an installed area**, the client changes take each new zoom level from 0.5–1.0 s to about 0.5 s. As shipped, re-parses ran on to 1.5 s; with F nothing runs after the screen. The rest is the server: twelve cold tiles at 60–200 ms each.
- **Outside every area**, z13–15 take about a second with either client. Each merged tile takes 270–410 ms at the server, up to a second. That is F6's overzoom: the planet's z12 tile cut down in Python, twelve at once on four processes. Production has two.
- **Under load, a cold tile costs one and a half to three times what it costs alone** (F6's table). Twelve requests arrive together, and the processes queue them.

So on cold ground, once the client is fixed, what remains is the server's time to make a tile. That is the work in §4.1 item 7, §4.2 items 2–3 and §4.3 item 2.

### 3.7 A slower network

The scenario again, with 40 ms added to every request, on six HTTP/1.1 connections. Two runs each. This stands in for a server that is further away or slower to answer.

| Variant | Zoom in | Pan at z15 | Zoom out | Back to the city | Tilt to 60° | Tilted pan | Wander at z14 | Back to wander start | All 31 steps |
|---|---|---|---|---|---|---|---|---|---|
| A | 782 / 1409 | 302 | 788 / 1698 | 246 / 701 | 1115 / 2136 | 1178 / 1294 | 313 | 163 | 25.1 s |
| E | 460 | 302 | 372 | 213 | 845 | 402 | 304 | 164 | 10.2 s |
| F | 393 | 175 | 356 | 20 | 961 | 392 | 178 | 18 | 7.9 s |

- **E gains nothing on new ground over A** (304 against 313 ms a wander step). Each z14 screen makes 12 map-tile requests and 16–17 terrain requests, and six connections need about five round trips to get through them.
- **E's returns wait 213 ms** on the city's 20 terrain 404s, although every map tile is already in memory.
- **With F4 fixed, in F:**
  - new ground takes 178 ms;
  - pans at z15 take 175 ms;
  - the returns take 18–20 ms;
  - the scenario takes 7.9 s instead of 25.1 s.

Over HTTP/2, behind an HTTPS proxy, the requests go out together and most of the queueing disappears. The 404s still double the request count, though, and the request count is what the proxy's limits apply to.

### 3.8 What a merged tile carries

Three neighbouring merged tiles per zoom over the city, decoded on the server. Sizes are per tile.

| Zoom | Gzipped | Raw | Largest parts of the raw bytes |
|---|---|---|---|
| z8 | 64 KB | 98 KB | basemap landuse 78%, overlay 10% |
| z10 | 161 KB | 453 KB | overlay trails 65% (6,794 features), basemap landuse 21% (1,073), contours 8% |
| z12 | 100 KB | 227 KB | overlay trails 50% (2,623), basemap landuse 23%, contours 10%, roads 7% |
| z13 | 81 KB | 148 KB | overlay trails 29%, basemap landuse 19%, roads 16%, POIs 12% |
| z14 | 52 KB | 91 KB | overlay 30%, roads 22%, buildings 14%, POIs 13%, landuse 12% |
| z15 | 35 KB | 67 KB | basemap POIs 29%, buildings 20%, overlay 18%, roads 12% |

- **The heaviest tile is z10**, and most of it is trails. From z10 the overlay carries every path of 600 m or more (`trail_classify.py:110`). The overlay is built with no limit on tile size or feature count (`tippecanoe_writer.py:116`), so each tile keeps everything the features' `min_zoom` allows. A z10 screen of 12–15 such tiles near the city is up to 2 MB to download and 6 MB of protobuf to decode.
- **Basemap landuse** is most of z8 and a fifth of z10–13. It comes from the planet basemap, so it changes only when that is rebuilt.
- From z14 the tile is mostly the basemap: roads, buildings and POIs.

## 4. Options in detail

Every option keeps the rule the tile URLs exist for: **a client never draws a tile older than the server's current one.** Versioned URLs stay the mechanism. The options change how finely a version is drawn, how often tiles are thrown away, and how much work a tile costs.

### 4.1 Tier 1: small changes

1. **Public-land names get a source of their own (F1).**
   - Draw `publiclands_labels` from a small GeoJSON source, not from the merged tiles.
   - The hook ranks exactly as it does now. It reads candidates from the merged tiles with `querySourceFeatures`, and it already keeps one point per granted name (`granted`: name → zoom granted, lng, lat). It also keeps the properties the layer reads (`name`, `land_type`, `min_zoom`), and calls `setData` with the granted points only when a grant is added.
   - The layer's filter becomes static: `[">=", ["zoom"], ["get", "gz"]]`.
     - Filters may read `zoom` (`@maplibre/maplibre-gl-style-spec/src/feature_filter/index.ts:229`).
     - The worker evaluates it at the tile's integer zoom, which is the rule the hook applies today (`gz <= floor(zoom)`).
   - `setData` re-tiles a few hundred points and reloads only that source. The merged tiles are never touched, so their cache survives.
   - Measured, as the most this can gain (variant B, §3.2): the city returns in 70 ms from memory, and moving the map causes no reloads apart from F2's.
   - The style is shared with the phone, which ranks the same way and draws the layer from tiles. Two ways to handle that:
     - change the layer only in the web's `webStyle()`;
     - or make the same change on the phone (§5).
   - Rejected:
     - Per-feature state with zero opacity. Stable symbols still reserve their space (`withStablePlacement`), so a hidden name would push line labels aside, and the overlay has no feature ids to key the state on.
     - A second vector source on the merged URL, which is how `basemap_overview` is done. Its reloads would be cheap, but MapLibre keeps two copies of each tile's raw data per source (the worker's, and the main thread's for queries; `vector_tile_worker_source.ts:141`). A second source would keep two more, up to 0.9 MB a tile at z10 (§3.8).
2. **3D sheds labels without a re-parse, or not at all (F2).**
   - To keep the LOD: during a tilted pan, raise each shed layer's `minzoom` on the main-thread style layer only (`map.style.getLayer(id).minzoom = 99`), put the saved value back on settle, then `triggerRepaint()`.
   - Placement and drawing both skip the layer. The worker never hears of it, so tiles keep their buckets and the labels are back on the first settled frame.
   - It is a field write rather than a public setter, so keep it in one helper with a test that fails if a MapLibre upgrade changes what it does.
   - Measured (§3.4), per 1.5 s tilted drag:
     - with the render-only gate, the drag draws 89–92 of its 90 frames at a p95 of 16.7 ms, and has settled 26 ms after it ends;
     - as shipped, it draws about 70, one to five frames take 50–83 ms, and re-parsing runs on for 0.86 s;
     - not shedding at all is as smooth from the second drag on. On the first drag over new ground it averages 18–19 ms a frame against 17, because the layers the gate would hide are placed and drawn.
   - So the choice is between keeping the LOD at the cost of one private field write, and deleting it (decision 2). Either way the re-parses go.
3. **Four workers (F3).**
   - Call `maplibregl.setWorkerCount()` once, before the first map is made: in `lib/maplibre.js`, so the route, heatmap and race maps share it.
   - Use 4, or half the logical cores where that is fewer, so a small laptop keeps a core for the page.
   - Measured (§3.3): the scenario takes 11.2 s with one worker, 8.4 s with two and 7.6 s with four. Six and eight add nothing.
   - Each worker holds its own copy of the style and of the GeoJSON sources it indexes.
4. **A deeper tile cache (F8).**
   - Add `maxTileCacheZoomLevels` to the Map options. This keeps the dynamic sizing `useMapInit.js:120` asks for and makes it deeper.
   - Recommended: 20 where the browser reports 8 GB of memory or more (`navigator.deviceMemory`, which only Chromium has), and 10 elsewhere (decision 3).
   - Measured (§3.5):
     - 10 levels already bring the start of the wander back from memory, in 17 ms instead of 78;
     - 20 levels hold about the last 25 screens of new ground at z14, and cost about 0.6 GB more than the default once full;
     - 10 levels cost about 0.3 GB more.
   - Whatever the depth, an evicted tile is still in the HTTP cache, so it costs a parse, not a download.
5. **The first style already versioned (F7).**
   - `useMapInit` fetches `/api/tiles/version` alongside `spriteVersion()` and builds the style with versioned URLs, the DEM included when it exists.
   - `refreshTiles` stays, for changes after load.
   - The first screen is then fetched and parsed once, and the web never makes an unversioned merged request.
6. **DEM: declare what exists (F4).**
   - `dem` maxzoom 12 in `buildDemSources`, as the phone's style already has. MapLibre stretches the z12 tile above that, which is what the screen shows today after each 404.
   - Delete the Caddyfile's `master_dem` block. It never matches (F4). Made to match as written, it would turn the cacheable 204s outside the areas into 404s that nothing caches.
   - With both done, the web makes no terrain request that can fail: z8–12 inside an area is a tile, outside one a cached 204.
   - Measured (§3.2, F against E):
     - requests fall from 708 to 377, and the 404s from 332 to none;
     - new ground at z14 is complete in 100 ms instead of 149, and the returns finish in 18–20 ms instead of 47–55;
     - with 40 ms added to every request (§3.7), new ground takes 178 ms instead of 304.
7. **The server reads each directory once (F6).**
   - `contour_generator/dem.py` already has `CachedReader`, written for exactly this after profiling showed directory parsing was 55% of contour generation. `merged_tiles` still uses the plain `Reader`.
   - Move `CachedReader` somewhere shared, bound its directory cache (a planet archive has thousands of leaves, and a long-lived server must not keep them all), and use it in `_reader()`.
   - Cache `version()`'s six `stat()` calls for a second.
   - Measured inside the backend container, in one process, with the archives already in the page cache. Each place was 72 cold tiles, the 3×3 around its centre at each zoom from z8 to z15; the times are medians per tile:

     | | `Reader` (as shipped) | `CachedReader` |
     |---|---|---|
     | In the town's area, z8–12 | 26.5 ms | 4.2 ms |
     | In an area, z13–15 | 52.1 ms | 24.5 ms |
     | Outside every area (Boise), z8–12 | 41.0 ms | 1.2 ms |
     | Outside every area, z13–15 | 202 ms | 152 ms |

   - The two readers joined byte-identical tiles (48 compared, none empty).
   - Outside the areas at z13–15, what remains is the overzoom itself, which this does not touch (§4.2 items 2–3, §4.3 item 2).

Taken together, items 1–4 and 6 are variant F in §3.2, against the shipped code (A):

- the scenario's tile work takes 6.7 s instead of 24.5 s, with 377 requests instead of 710;
- the city comes back in 20 ms, all from memory;
- a zoom-in is complete in 361 ms with nothing after it, where it took 734 ms and then re-parsed until 1.3 s;
- a tilted pan is finished in 0.4 s instead of 1.4 s;
- with 40 ms added to every request, the scenario takes 7.9 s instead of 25.1 s (§3.7).

Items 5 and 7 come on top of that. Item 5 fetches one first screen per page load instead of two. Item 7 makes cold tiles at z8–12 in 1–4 ms instead of 26–41 ms.

### 4.2 Tier 2: delivery and cache keys

1. **Per-cell versions (F5).**
   - **The key.** A merged tile at z≥8 lies in one z8 cell. Version it by that cell, using what the phone's packs already use:
     - `map_packs.cell_version` for the area-built layers. It hashes the areas within `_NEAR_DEG` of the cell, so tile buffers are covered.
     - The file identity of each global archive the tile joins: the planet, routes, POIs.
   - **Low zooms.** A z<8 tile spans many cells, so it keeps one version, drawn from the inputs that reach z0–7: the planet, the routes, the POIs, and the overlay's z6–7. The overlay changes with any area, so these tiles still refetch after every install. There are few of them.
   - **The client.** `/api/tiles/version` returns the versions of the cells that have areas, and one version for every other cell.
     - `transformRequest` puts the right version on each tile request. MapLibre calls it on the main thread for every tile, and it already rewrites each merged URL to `pmt://`.
     - After a change, `map.refreshTiles("tiles")` refetches what is on screen. Tiles in unchanged cells come back from the HTTP cache under their unchanged URLs; only the changed cells reach the server.
   - **The server.** It checks the requested version against the current one, as the pack route does (409 when stale). A tile is never cached under a version it does not belong to. The server's own cache takes the same key.
   - **Effect.** Installing an area refetches that area. The rest of the world stays cached in every browser, and on the server.
   - **Catch.** `master_pois` is rebuilt whole whenever the POI index changes anywhere (`cell_version` notes it), and today that is every install. As long as that is so, the POI layer still invalidates everything. Two ways out:
     - the POI build writes a digest per cell (a hash of that cell's POI tiles), which the version uses instead of the file's identity;
     - or POI rebuilds stay global and refetch everything (decision 4).
2. **Join tiles when an area is published.**
   - `map_store` already rewrites the masters under one cross-process lock. In the same step, write the joined tiles for the published cells, z13–15 overzoom included, into a `master_merged` archive, and serve it from go-pmtiles: about 1 ms a tile, with ETags.
   - The Python join then runs only outside installed areas, and that can be cached on disk (next item).
   - Effect: cold tiles in installed areas cost what warm ones do.
   - Cost: a second copy of the joined area, plus join time in each build (both measurable before committing).
3. **A shared on-disk cache for runtime joins**, keyed like item 1, so the two uvicorn workers share it and it survives restarts. It mostly serves z13–15 outside installed areas, which cost 170–265 ms each to make.
4. **Idle prefetch into the HTTP cache.**
   - When the map settles, fetch at low priority (`fetch(url, {priority: "low"})`) the tiles a likely next move needs: the center's next zoom in, the next zoom out, and one ring around the view.
   - They land in the immutable HTTP cache. The next move then waits only for the parse, never the server or network.
   - Cap it by bytes per minute, and skip it while the tab is hidden. On the phone the same idea needs Wi-Fi or charging.
5. **Smaller tiles.**
   - Near the city, the overlay's trails are 65% of a z10 tile and half of a z12 one (§3.8). A z10 tile there is 161 KB gzipped and 453 KB raw, with 6,794 trail features.
   - Every byte is paid for three times: in the download, in the parse, and in the cache's memory (§3.5).
   - Candidates, each measurable on one area's build before committing to it:
     - grade fewer short paths into z10–11. `trail_classify.py:110` lets in every path of 600 m or more from z10;
     - coarser coordinates below z13, with tippecanoe's `--low-detail`;
     - drop attributes no layer reads at the zooms that carry them.
   - The first changes what z10–11 show, so it is a design decision, not tuning.
6. **Label ranks baked at build time.**
   - Rank the public-land names once, when the overlay is built, into a `label_z` property, and the client ranking goes away: a static filter, no `querySourceFeatures` after each move.
   - The difference to the user: names are chosen the same way everywhere, every time, rather than per session (both are stable while panning).
7. **The landcover tint without per-tile cuts (F9).** Either:
   - join the z7 landcover into the merged tile at z8–15 at publish time (item 2), and drop `basemap_overview`;
   - or render it as a small z0–7 raster that the GPU stretches for free.

### 4.3 Tier 3: overhauls

1. **Desktop offline areas, from the phone's packs.**
   - The browser keeps cell packs in its private file system (OPFS), for areas the user saves on the desktop and for cells visited often.
   - The `pmt://` handler answers tile requests from them: directory in memory, tile bytes from the file, layers joined in JavaScript the way `rename_layers` does.
   - Anything not held falls through to the network as today. Freshness comes from the same manifest and per-cell versions the phone uses, so a pack is used only at the version the manifest names.
   - Almost all of it exists: `/api/maps/packs/manifest` and `/api/maps/packs/<key>?v=` already serve versioned, resumable, signed-in files.
   - Effect: in a saved area every tile is a local read; only the parse remains. The desktop works with no server, the server makes no tiles for it, and a whole area is a few large downloads rather than thousands of small requests.
   - Desktop and phone delivery become one design, which the phone pass can then share.
   - Cost: storage budgeting and eviction (`navigator.storage.persist()`), the join and z13–15 overzoom in JavaScript, and a download queue.
2. **A Go tile server instead of the Python join.**
   - A small Go service, or an extension of go-pmtiles, joins the archives per request with cached directories, renames layers and overzooms z13–15 in Go, with ETags and all cores.
   - Expected: every cold tile in a few milliseconds, inside or outside areas, with no build-time copy.
   - It is the alternative to Tier 2 item 2 for cold tiles, and it removes F6 wholesale.
   - Cost: a new service in the all-in-one image, and the overzoom clipping reimplemented.

## 5. For the phone pass

Carry over:

- **Reload triggers.** The phone used to rank public-land names the same way, and applied them with `layer.setFilter` at every camera idle (`PublicLandLabelRank.kt`). The [public-lands rework](public-lands-plan.md) moved that ranking into the tile build (`label_z`), and the runtime filter is gone. MapLibre Native also re-lays out a source's tiles when one of its layers' filters changes. So the first thing to measure on the phone is any runtime filter or visibility write left in its map code, and whether it empties the tile cache the way GL JS does. On the phone each re-layout costs CPU and battery as well as time.
- **Cache depth and prefetch.** On the phone, each fetch and parse costs battery and radio. Prefetch belongs on Wi-Fi or charging, and a deeper in-memory cache saves both.
- **The landcover tint (F9).** The phone's style keeps `basemap_overview` at maxzoom 7 too (`routes/map_style.py`, `_fit_to_available_tiles`), so every tile from z8 up is drawn from the z7 tile. GL JS cuts the parent down for each child. Whether MapLibre Native cuts it the same way, or lays out the whole parent again for each child, decides whether this is cheap there; measure it.
- **Parse threads.** More threads finish sooner, and finishing sooner usually costs less energy (race to idle). That is worth measuring on the phone rather than assuming.
- **Tile weight.** The phone's packs carry the same overlay, so the z10 trails (§3.8) cost it radio, parse time and memory as well.
- **Cache memory.** §3.5 measures what each cached tile costs the desktop. The phone has less memory and a GPU that shares it, so its cache depth needs measuring there.

Already different:

- The phone uses separate go-pmtiles sources and offline packs, not the merged tile, so F5–F7 apply differently.
- Its style is already clamped to the archives, so F4 does not apply.

## 6. Re-running the measurements

The harness is now in the repository, under `frontend/perf/`, and [its README](../frontend/perf/README.md) says how to run it. Below is how the original page was built, kept as the record of what the numbers above measured:

1. **A page.** An HTML file and a JSX entry under `frontend/src/`, which the development stack's Vite serves at `http://localhost:4080/src/…`.
   - It renders one full-size `div` and mounts `useMapInit`, `useLayerToggles` (calling `applyInitial` once the map is ready), `useRegionDownload`, `usePublicLandLabelRank` and `use3D`, as `MapView` does.
   - The page runs signed out, so `api.getRegions` is replaced by a list passed in the query string.
   - It exposes the map as `window.__map`.
2. **Counters**, on every tile manager in `map.style.tileManagers`:
   - wrap `reload`;
   - wrap `_outOfViewCache.reset`, reading `order.length` first to count the tiles it drops;
   - wrap `_outOfViewCache.getAndRemove`, counting a hit whenever it returns a tile;
   - wrap `_loadTile`, recording the count, the time, and whether `tile.state` ends as `"errored"`.

   Wrap `Style.prototype._updateLayer` too, to see which layer caused a reload. Re-wrap on `styledata` and `sourcedata`, because sources such as `dem` are added after load.
3. **Knobs**, each applied at the point MapLibre reads it:
   - `setWorkerCount` before `new Map`;
   - `_maxTileCacheZoomLevels` on each tile manager;
   - the DEM's maxzoom by wrapping `map.addSource`. Setting it on the source afterwards does not stick, because the source's own `load()` puts 16 back.
4. **A proxy** that logs each request (URL, status, time, bytes), and can answer repeats from memory and add a fixed delay.
5. **A driver.** Playwright's Chromium with `--use-gl=angle --use-angle=gl-egl --ignore-gpu-blocklist --enable-gpu`. Without these flags headless Chromium draws in software, and frame times mean nothing.
   - It runs the steps of §3.1.
   - After each step it waits for `areTilesLoaded() && loaded()`, then until no tile job or reload has started for a dwell period.
   - It interleaves repeats, so a slow minute on the machine does not land on one variant.
6. **Memory.** Take whole-browser PSS from `/proc/<pid>/smaps_rollup` across the browser's process tree. With amdgpu, GPU memory comes from the DRM `fdinfo` of the same processes (`drm-total-vram`, `drm-total-gtt`). `performance.memory` sees only the main thread's JavaScript heap, which leaves out the workers, the raw tile buffers and the GPU.
