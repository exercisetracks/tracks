<!--
SPDX-FileCopyrightText: 2026 Hawk Fugagli
SPDX-License-Identifier: AGPL-3.0-or-later
-->

# Desktop map performance: plan of record

> Plan written 2026-11-28, to carry out [map-performance-audit.md](map-performance-audit.md). The finding numbers (F1–F10) and option numbers (§4.x item n) below refer to the audit. The phone gets its own pass after this one.

## Status, 2026-12-03

Phases 1–4 are built and committed. Phase 6 is partly done: the harness is in `frontend/perf/`. Phase 5 is not started; it begins with a design for the maintainer to review. Phase 7 (a weak laptop on a 4K screen) is built; see its section for the numbers.

## Status, 2026-11-29

Measured with `frontend/perf/`: the 31-step scenario, medians of 3, on the dev machine.

| | Tile work | Requests | MB | Back to the city at z15 | Tilted pan |
|---|---|---|---|---|---|
| Before (audit A) | 24.5 s | 710 | | 275–734 ms | 1.4 s |
| Now, warm, prefetch off | 10.5 s | 377 | 19.0 | 76 ms | 0.41 s |
| Now, cold, prefetch on | 10.4 s | 440 | 22.7 | 72 ms | 0.41 s |
| Now, cold, slow link (150 ms, 10 Mbit/s), prefetch off | 25.6 s | 378 | 19.0 | 80 ms | 0.67 s |
| Now, cold, slow link (150 ms, 10 Mbit/s), prefetch on | 21.9 s | 503 | 24.1 | 62 ms | 0.60 s |

Cold and warm runs now take the same time on a LAN, so the server is no longer what the map waits for. The first screen is requested and parsed once per tile, and no URL is fetched twice. Cold merged tiles take 1–6 ms from the Go server, against 30–93 ms from the Python join it replaced.

**What changed from the plan as written:**
- **Lossless slimming (4B):** six unused overlay attributes were dropped, for a 2.4% smaller archive. Coarser coordinates below z13 are built but switched off (`OVERLAY_COARSE_DETAIL = None`), because short trail stubs collapse and disappear: 4.4% of trail features at z10.
- **No forced rebuild:** `OVERLAY_VERSION` was not bumped, so existing installs get the slimmer overlay only when an area is rebuilt.
- **Archive identity, not times:** the manifest records each archive's identity (inode, size, mtime_ns), and the Go server compares those, not file times. The first version compared ctimes, and `chown -R /map-data` in `backend/entrypoint.sh` moves every ctime, so it made every tile `no-cache` after each backend restart.
- **Two more start-up reloads removed:** saved layer visibility and the installed-area trail mask are now in the first style, so neither reloads `tiles` once the map has loaded.

**Still open:**
- ~~The public-land label source still empties its own out-of-view cache on each new grant~~ (about 10 times per scenario, most of the remaining gap to variant F). Resolved by the [public-lands rework](public-lands-plan.md): names are ranked when the tiles are built (`label_z`), and the runtime ranking and its source are gone.
- **For the release notes:**
  - Each phone refetches its POI packs once, because the version string changed format.
  - The all-in-one image gains the `tiles-merged` program, which adds 34 MB to the image.
  - `/api/tiles/merged` is now served by Go, with 409 for a stale version and 400 for a tile off the grid.

## Choices already made

| Question | Choice |
|---|---|
| Cold tiles | **A Go tile server** replaces the Python join (audit §4.3 item 2). The publish-time join and the shared disk cache (§4.2 items 2–3) are dropped, and so is the Python directory cache (§4.1 item 7): the Python join goes away. |
| Labels during a tilted pan (F2) | The render-only gate. |
| Cache depth (F8) | 20 zoom levels where `navigator.deviceMemory` ≥ 8, 10 elsewhere. |
| POIs under per-cell versions | The POI build writes a digest per z8 cell. |
| Lighter tiles | Lossless only: coarser coordinates below z13, and attributes no layer reads dropped. No change to which trails show. |
| Label ranks baked at build (§4.2 item 6) | Dropped. Phase 1 already removes their performance cost, and baking needs every install's overlay rebuilt. |
| Landcover tint (F9, §4.2 item 7) | Dropped on the desktop: it measured no gain once F4 was fixed. It is looked at again on the phone. |

## How the work is run

- One orchestrator hands each change to a fresh subagent with a narrow brief: the files it owns, what to change, which tests to add, and which suite to run. The subagent reports back in a few lines.
- Subagents running at the same time never own the same file.
- The orchestrator runs the backend suite itself, one run at a time, because every run shares the `tracks_test` database.
- **Each phase ends with a measurement.** The audit's harness is re-run against the real code, now without knobs, and compared with variant F of audit §3.2.
- Nothing is committed or released unless the maintainer asks.

## Phase 1: Tier 1 in the browser, and the Caddy block

| Task | Finding | Files owned | Done when |
|---|---|---|---|
| 1A. Public-land names on a GeoJSON source of their own, with a static zoom filter. Web style only; the phone follows in its own pass. | F1 | `usePublicLandLabelRank.js`, the publiclands layer builder, `style/index.js` | No `setFilter` on any layer that draws from `tiles`. A test proves it. The labels look as they do now. |
| 1B. 3D LOD through the render-only gate (`minzoom` written on the main-thread layer, with the saved value put back on settle). | F2 | `use3D.js`, a new gate helper and its test | A test fails if a MapLibre upgrade changes the behaviour. No reload during a tilted pan. |
| 1C. `setWorkerCount` (4, or half the cores if fewer); `maxTileCacheZoomLevels` set by device memory; the first style versioned; `dem` maxzoom 12. | F3, F7, F8, F4 | `lib/maplibre.js`, `useMapInit.js`, `style/sources.js` (+ golden fixtures if the shared style changes) | One request per first-screen tile. No DEM request above z12. |
| 1D. Delete the dead `master_dem` block in the Caddyfile, then `docker compose restart caddy`. | F4 | `caddy/Caddyfile` | DEM responses unchanged (verified with curl). |

1A and 1B run in parallel. 1C follows 1A, because both touch how the style is built. The orchestrator does 1D.

## Phase 2: the Go tile server (cold tiles)

- **2A. Spec from the Python.** Write down exactly what `merged_tiles.py` does:
  - its archives and zoom bands, and its layer prefixes;
  - the z13–15 overzoom and its clipping, and when the planet's tile is overzoomed;
  - gzip, the 204 when empty, the headers, `MAX_ZOOM`.

  Capture golden tiles from the Python join for a fixed set of tiles (every archive, one archive, empty, z0–15) into `spec/merged-tiles/`. Build them from small synthetic archives, never from `/map-data`: the areas downloaded there show where the maintainer lives.
- **2B. The server**, in Go, under `go-pmtiles/merged/`:
  - cached and bounded PMTiles directories;
  - layer renaming at the protobuf level, without a full decode;
  - overzoom through decode, clip and encode;
  - gzip, strong ETags and 304s;
  - every core in use;
  - a test that compares its output with the golden tiles, feature by feature.
- **2C. Wiring.**
  - Build the binary into the tiles image, and run it under `reload-wrapper.sh`, so it reopens archives when `region_merger` triggers a reload.
  - Route `/api/tiles/merged/*` to it in the Caddyfile.
  - In the all-in-one image (`deploy/`), add it as a supervisor program.
  - Remove the Python join and its route once the golden test passes; keep `/api/tiles/version`.
  - Update the audit's F6 and the module docs.
- **Measure:** cold-tile times inside and outside the areas (audit §3.6). Target: a few ms a tile.

## Phase 3: per-cell versions

- **3A. The versions manifest.** `map_store` writes `/map-data/tile-versions.json` under its existing lock whenever it rewrites a master. It holds:
  - one version for every z8 cell that has areas: `map_packs.cell_version` plus the per-cell POI digest;
  - one version for everything else, and one for z<8.

  `/api/tiles/version` serves the manifest. Making it in one place means the backend and the Go server cannot disagree about a version.
- **3B. The POI build** writes a digest per z8 cell.
- **3C. The Go server** reads the manifest and reloads it when it changes. A request whose `v` is not the tile's current version gets 409, so no tile is ever cached under a version it does not belong to.
- **3D. The client.**
  - `transformRequest` puts each tile's own version on its URL.
  - After a change, the watcher calls `map.refreshTiles("tiles")` in place of `setTiles`.
  - Correct the comments that describe the old behaviour.
- **Measure:** install a small test area, under its own compose project so the developer's data is not touched. Count the merged requests that follow. Only that area's cells should be refetched.

## Phase 4: Tier 2 in the browser, and lighter tiles

- **4A. Idle prefetch.** On settle, fetch at low priority the next zoom in, the next zoom out and one ring around the view. Cap it by bytes per minute, skip it while the tab is hidden, and fetch only tiles that are not already cached.
- **4B. Lossless slimming.**
  - Use tippecanoe `--low-detail` below z13, after checking the change on one area's build.
  - Drop overlay attributes that no style layer reads, after a script lists them by checking the style against the tiles.
  - Measure bytes per tile on that build before and after.

## Phase 5: desktop offline areas (Tier 3)

- **5A. Design spike.** One short doc decides how local packs are used:
  - either the `pmt://` handler answers from OPFS packs with a JavaScript join;
  - or offline uses unmerged sources served from the packs, which `vectorRef` already supports.

  The spike also covers the storage budget, eviction, the download queue and the UI. The maintainer reviews it before any building starts.
- **5B. The build**, in tasks the spike defines.

## Phase 6: wrap-up

- Add the harness to the repository as a development tool (`frontend/perf/`), with a README of how to run it.
- Update the audit with the numbers after the work. Re-measure the whole scenario.
- Hand over to the phone pass: audit §5.

## Phase 7: a weak laptop on a 4K screen

Added 2026-12-03, from a user's report: a low-power laptop driving a 4K screen. The server is not the limit there; the laptop is.

**What was measured** (`frontend/perf/`, with `TRACKS_PERF_VP=3840x2160` and `TRACKS_PERF_CPU=4`, the CPU slowed fourfold through DevTools; the harness's README has the knobs):
- The 31-step scenario's tile work grows from 10.7 s at 1600×1000 to 28.0 s at 4K, and to 86.6 s at 4K with the slow CPU. Tile jobs grow from 2217 to 4882, because a 4K view holds about 2.5 times the tiles.
- The main thread, not the workers, is the bottleneck: about 2 s of main-thread work for every 1 s of worker work (`trace.cjs`). Most of it is taking parsed tiles from the workers (`receive` and the deserializer), and it scales with the number of tile jobs.
- Of the 360 tile jobs in a z10→z11 zoom at 4K, 160 were for the empty GeoJSON overlays (your tracks, saved places, activities, the hover preview). Each was answered with an empty tile, but each still sat in a worker's queue ahead of the map tiles (`jobs.cjs`).
- The dev machine's GPU fills 4K easily, so the harness cannot show fill-rate costs. A weak integrated GPU can't, which is what dynamic resolution is for.

**The user's choices:**
- Zoom-ahead goes one level ahead, for the whole view.
- On big screens, only the resolution changes. A coarser tile zoom (less detail) was offered and turned down.

**What was built:**
- **7A. Zoom-ahead** (`useZoomAhead.js`). While the map rests at z8–11, the next zoom in is parsed for the whole view, nearest the centre first, for every vector, GeoJSON and relief source in use.
  - Each tile is loaded with the source's own `loadTile()` and put in its tile manager's out-of-view cache. MapLibre's `_addTile` takes it from there on the zoom in.
  - It stops the moment the map moves. It fills at most half of a source's cache. It is off under 4 GB of device memory, with Save-Data, and in a hidden tab.
  - Relief tiles loaded ahead are stitched to each other, as MapLibre does for tiles loaded into view.
  - In the same band the idle prefetch no longer fetches the zoom in, which zoom-ahead now fetches itself.
- **7B. Dynamic resolution** (`useDynamicResolution.js`). While the map moves and frames average over 22 ms (under 45 a second), the canvas is drawn at 0.75 of the screen's pixel ratio, then 0.5 (never below a ratio of 0.5). It goes back to full 200 ms after the map stops.
  - Each step down is a trial. If frames are not at least 15% faster, the step is undone and the map stays sharp for a minute. That is the case on a machine limited by its main thread, or on a screen held to 30 Hz.
  - It uses MapLibre's internal `_resizeInternal`, because the public `setPixelRatio` fires camera events on every change.
- **7C. Empty overlays cost nothing** (`useEmptyOverlays.js`). A GeoJSON source with no features has its layers hidden through the render gate. The source is then unused and loads no tiles. Its layers come back when data starts loading. The layer toggles' `visibility` is not touched.

**Results:** z10→z11 at 4K (`jobs.cjs to=11`; "screen" is the time until every tile in view is drawn):

| | Before | After | Zoom-ahead's fill, at rest |
|---|---|---|---|
| 4K, CPU ×4 | 7.7 s, 360 tile jobs | 1.3 s, 0 jobs | 10.5 s |
| 4K | 2.6 s, 360 jobs | 0.45 s, 0 jobs | 4.8 s |
| 1600×1000 | 0.68 s, 108 jobs | 0.12 s, 0 jobs | 0.5 s |

Zooming in before the fill is done still gains: the tiles nearest the centre are parsed first. A jump of two levels gains nothing, but a scroll or a double-click zoom passes through the next level, and that level draws from the cache.

The whole 31-step scenario at 4K (`run.cjs shipped before7`, medians of 2) is unchanged: 20.5 s against 20.4 s. It jumps z10→z12, which zoom-ahead does not cover, so this shows its work at rest does not slow the steps after it. GeoJSON tile jobs fell from 240 to 80 a zoom. Requests rose 14% (1157 against 1015): tiles fetched ahead that the scenario never used, which is what zoom-ahead costs on a metered link.

In the harness the governor stepped down during a 4K pan running at 11 fps, saw no gain (the pan is limited by loading tiles) and went back to full resolution within the gesture, as it should. Frames more than 250 ms apart are treated as a pause in the drag and not judged.

**Not verified here:** the governor on a real weak GPU, where it should keep its steps. The dev machine never has slow frames from fill. A laptop on a 4K screen is the test.
