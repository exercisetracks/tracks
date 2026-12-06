<!--
SPDX-FileCopyrightText: 2026 Hawk Fugagli
SPDX-License-Identifier: AGPL-3.0-or-later
-->

# Map harness

A development tool for measuring the web planning map in a real browser: how
long each camera move takes to draw, how much tile work it causes, and what it
asks of the network. It is how the numbers in
[docs/map-performance-audit.md](../../docs/map-performance-audit.md) (section 3)
were made, and it is here so they can be made again after a map change or a
MapLibre upgrade.

It is not part of the app. The production build bundles `index.html` only,
vitest collects `*.test.*` files only (there are none here), and both
`.dockerignore` files leave this directory out of every image.

## What it measures

- **`perf.html` / `perf.jsx`**, the page. It mounts the planning map's hooks
  (`useMapInit`, `useLayerToggles` with `applyInitial`, `useRegionDownload`,
  `use3D`, `useTilePrefetch`, `useZoomAhead`, `useDynamicResolution`,
  `useEmptyOverlays`) the way `MapView` wires them, imported
  from `src/`, so it measures the map as shipped. It wraps four MapLibre
  internals on every tile manager to count source reloads, out-of-view cache
  resets (and the tiles each one drops), tiles taken back from that cache, and
  tile jobs with their durations; and `Style._updateLayer`, to name the layer
  behind a reload. These are internals of MapLibre (6.20 at the last check):
  after an upgrade, check that the counters still move before trusting a zero.
  Zoom-ahead loads its tiles outside the tile manager, so its work is not in
  these counters; `jobs.cjs` waits for it separately.
- **`proxy.cjs`**, a logging proxy on port 4090 in front of the dev stack. Every
  request the browser does not answer from its own cache is logged with its
  status, time and size. After a warm-up it answers repeated tile URLs from
  memory, so runs compare the browser rather than the server's caches.
- **`run.cjs`**, the 31-step scenario of the audit's section 3.1: zoom in from
  z10 to z15, pan three screens, zoom out, return to the start, tilt to 60°
  and pan three times, wander eight screens at z14 and come back, then a tab
  switch. Each step is timed twice from the camera move: *screen* (every tile
  in view drawn) and *done* (the last tile job it started has finished,
  re-parses included). The first row, the initial load, also records whether
  any tile was requested twice and how often the first screen was parsed.
- **`frames.cjs`**: frame times during three tilted drags (section 3.4), and
  whole-browser memory by tile-cache depth (section 3.5).
- **`jobs.cjs`**: one zoom in from z10 (to z12, or `to=11`), with the tile
  jobs it ran and their latency per source, the time until the screen was
  complete, and how long zoom-ahead took to fill beforehand. Where the tile
  work of a zoom goes, and what zoom-ahead saves it (plan, phase 7).
- **`trace.cjs`**: busy time by thread for a z10→z12 zoom, from a Chrome
  trace, and the main thread's top functions by self time. Whether a change
  should aim at drawing (the main thread, the GPU) or at parsing (the
  workers).
- **`cold.cjs`**: zooming in on ground nothing has fetched, with the proxy
  passing everything through, so the server's time per merged tile shows
  (section 3.6).
- **`report.cjs`**, **`report-frames.cjs`**: medians over runs, as plain tables
  or as the audit's markdown tables.

## Before you run it

1. **The dev stack is up** (`docker compose up -d`, see AGENTS.md) and serving
   at `http://localhost:4080`, with at least one map area installed. Vite
   serves this page from the bind-mounted source at `/perf/perf.html`.
2. **Playwright's Chromium**, once: `cd frontend && npx playwright install chromium`.
3. **A GPU the browser can use headless.** The drivers pass
   `--use-gl=angle --use-angle=gl-egl --ignore-gpu-blocklist --enable-gpu`.
   Without them headless Chromium draws in software and every frame time is
   meaningless. On a new machine, check `chrome://gpu` in a headed run, or
   compare a frame-time run against the audit's: software rendering shows as
   frames of 50 ms and more on a flat map. Memory figures (`frames.cjs mem`)
   read `/proc`, and GPU memory reads amdgpu's DRM fdinfo; elsewhere VRAM and
   GTT come out as 0.
4. **Nothing else on port 4090**, and nothing else heavy on the machine: the
   numbers are only comparable between quiet runs.

## Where the scenario runs

The scenario is offsets from a centre. The harness looks the centre up when it
starts, first match wins:

1. `TRACKS_PERF_CENTER=lon,lat` in the environment;
2. `frontend/perf/local.json`, which is gitignored:

   ```json
   { "center": [lon, lat], "regions": [{ "id": 1, "name": "…", "status": "installed", "bbox": [w, s, e, n] }] }
   ```

   Either key may be left out. `regions` is what the page draws as installed
   areas; without it they are read from the server;
3. the server's installed areas (`GET /api/maps/regions`): the centre of the
   first one's bbox. Once setup is done this needs a sign-in:
   `TRACKS_PERF_TOKEN` (a bearer token), or `TRACKS_PERF_USER` and
   `TRACKS_PERF_PASSWORD`. The token stays in the driver; the page runs signed
   out and is handed the list.

The same sign-in is needed for the map itself: the server serves tiles,
glyphs and the sprite only to a signed-in request, so the proxy adds the
harness's token to what the page asks of `/api/`. Without one, every tile is
refused and the numbers measure nothing.

Pick somewhere with roads, towns and public land, and keep it: numbers from two
centres are not comparable. **A centre is usually where someone lives.** Keep it
in `local.json` or the environment, never in a tracked file, a commit message
or a pasted result. The files in `results/` (gitignored too) carry no
coordinates, but step names and timings can still be shared; the centre
cannot.

`TRACKS_PERF_APP` points the harness at another stack than
`http://localhost:4080`, and `TRACKS_PERF_PORT` moves the proxy off 4090.

## Another machine than this one

Three knobs, for every script, stand in for a weaker or bigger machine:

- `TRACKS_PERF_VP=3840x2160`: the browser window (1600x1000 by default). A
  4K window holds about 2.5 times the tiles.
- `TRACKS_PERF_DPR=2`: the device pixel ratio (1 by default).
- `TRACKS_PERF_CPU=4`: the CPU slowed this many times, through DevTools'
  throttling. A low-power laptop is somewhere around 4.

None of them slows the GPU, which on the development machine fills 4K with
ease: what a weak GPU does to frame times, and so what dynamic resolution buys
it, has to be seen on such a machine.

## Running it

From `frontend/perf/`:

```bash
node run.cjs shipped reps=3        # warm-up, then three runs  (~5 min)
node report.cjs shipped            # per-step medians and the summary
node report.cjs --md shipped=Now   # the audit's section 3.2 tables
```

`run.cjs` takes several variants and interleaves their repeats (each once,
then each again), so a slow minute does not land on one of them. Options:
`reps=N`, `delay=MS` (add MS to every tile response, section 3.7), `rate=KB`
(tile responses share one link of KB kB/s; with `delay=150 rate=1250`, about
150 ms RTT and 10 Mbit/s down), `tag=…`
(kept apart in `results/`, compared with `report.cjs shipped<tag>`), `nowarm`
(skip the warm-up: the first run then meets a cold server), `nomemo` (the
proxy passes every request through instead of answering repeats from memory;
with `nowarm`, a fully cold run: empty browser cache, nothing warmed), `print` (each
run's full table as it finishes), `log` (keep every step's raw request log in
the result: URL, status, whether it carried `If-None-Match`, whether the proxy
answered it from memory; the logs carry tile URLs, hence places, so keep
those files to yourself).

Variants, all off by default; `shipped` is the map exactly as built:

| Variant | What changes |
|---|---|
| `shipped` | Nothing. |
| `noov` | `basemap_overview` and its layer removed (audit F9, not acted on). |
| `noprefetch` | `useTilePrefetch` not mounted: no idle fetches around the view, to see whether they contend with the next step's own tiles. |
| `noahead` | `useZoomAhead` not mounted, and the prefetch fetches the zoom in again. |
| `nodynres` | `useDynamicResolution` not mounted: full resolution while moving. |
| `noempty` | `useEmptyOverlays` not mounted: empty GeoJSON overlays draw tiles. |
| `before7` | All three left out: the map as it was before plan phase 7. |
| `w1` … `w8` | `setWorkerCount(N)` in place of `lib/maplibre.js`'s choice, for the worker sweep of section 3.3. |
| `c5` … `c40` | `maxTileCacheZoomLevels` N in place of `useMapInit`'s choice by `deviceMemory`, for section 3.5. |

The fixes the audit once simulated this way (labels on their own source, the
render-only 3D gate, the worker count, the cache depth, the versioned first
style, DEM maxzoom 12) are the real code now and have no knob. The public-land
names have moved on again since: they are ranked into the tiles when the tiles
are built (docs/public-lands-plan.md), so `nolabels`, which left the page's own
ranking out, went with it. To measure the
map before a change, check out the commit before it and run `shipped` there.

```bash
node frames.cjs frames reps=3      # tilted drags, then: node report-frames.cjs
node frames.cjs mem                # memory at cache depths 5, 10, 20, 40 and as shipped
node cold.cjs                      # cold tiles; a re-run needs slot=1, 2, … (each point is cold once)
```

## Reading the numbers

- Between runs the same step typically differs by a factor of 1.4. Gaps under
  about 25% between two variants on one step are noise.
- *Reloads* that wipe the `tiles` source are the expensive ones: each re-parses
  the whole screen. Reloads of small GeoJSON sources (`regions` after the areas
  list arrives, for instance) are expected and cheap.
- The first row's `startup.loads.tiles` above the number of tiles on screen
  means the first screen was parsed twice. The proxy cannot see that: the
  second parse is answered from the browser's own cache.
