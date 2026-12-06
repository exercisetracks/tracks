<!--
SPDX-FileCopyrightText: 2026 Hawk Fugagli
SPDX-License-Identifier: AGPL-3.0-or-later
-->

# Server memory

Tracks has to run on a 4 GB server: a single-board computer, a small VPS, a
NAS. Its web workers, Celery, PostgreSQL, BRouter and the tile servers take
about 1–1.5 GB between them at rest. The map builds are what can push past
the rest. This file records what each build step was measured to need, and
what keeps it within a small machine.

## Where map work runs

Area builds and removals, the contour retrace at startup, and the long-trail
overview each run in a **process of their own**
(`machine.run_in_child`). Before, they ran on threads of a uvicorn worker, and:

- uvicorn kills a worker that does not answer its ping within five seconds. A
  build that held the GIL in C, or was pushed into swap by its tools, could not
  answer. The worker died, along with the requests it was serving, and the
  build counted a failed attempt.
- a build's peak memory stayed in the long-lived worker after it finished.
- when memory ran out, the kernel could kill the web server or PostgreSQL
  instead of the build.

The child leads its own process group, so its tools (osmium, tippecanoe,
pmtiles) end with it. It dies with the worker that started it. It also sets
`oom_score_adj` to 800, so the kernel kills it first when memory runs out.
Running out of memory now costs one build attempt (`MAX_ATTEMPTS`), and the
area's error says the server ran out of memory. A shutdown ends the child
without counting an attempt.

## What the steps need

Measured on osmium 1.18 for a large area (about 12° × 5°, ten source extracts)
with a harness that sampled the build's process tree. Figures are anonymous
memory, the part the kernel cannot reclaim. Memory-mapped files and page
cache are not counted.

| Step | Before | Now |
|---|---|---|
| `osmium extract -s smart` (cut the box out) | 3.4–4.0 GB, whatever the input size | same, but run only when it fits (below) |
| `osmium merge` of the sources | 1.3 GB | 0.4 GB (read-ahead queues of 2) |
| `osmium export` | 1.2 GB | 0.26–0.45 GB (node index on file) |
| Python feature pass, incl. route relations | 1.3 GB | 0.3 GB |
| tippecanoe (overlay part) | 0.45 GB | same |
| Publishing into a master, per million tiles | ~0.14 GB | same |
| Contour tracing, per worker | ~0.1 GB | same; workers capped by free memory |
| Address ranges (US areas), from the Census Bureau's county files | — | 0.03 GB above the process's own |

The whole overlay phase for that area peaked at 4.35 GB before. In a container
capped at 4 GB it now peaks at **0.77 GB** and draws the same tiles (same
tile count and features per layer, same parcels), in about 1.4× the time.

The address ranges were measured on their own, on the largest county's file
(24 MB, 261,000 blocks, 11 s): each file is read a record at a time, out of
its zip, into a CSV on disk that PostgreSQL then copies in. The files of a
state are read one after another the same way, so a state needs no more.

## The extract floor

`osmium extract` keeps the object IDs it has seen in bitmaps that span every ID
OSM has issued. OSM IDs are assigned in time order, not by place, so even a
36 MB regional file touches all of the bitmap. No option or environment
variable shrinks this. So the box is cut out only when three quarters of the
free memory covers `EXTRACT_BYTES` (4 GB), as read by `machine.fits`. On a
smaller server, the build instead merges the whole source extracts and exports
them. The feature pass then drops everything that does not reach the box.
Geofabrik's extracts already hold their relations whole, so national forests
stay whole on either route.

This route reads more data, so it needs more scratch disk: the export was
6.9 GB against 2.6 GB for the large area above. An export comes out 4.5–6×
the size of its source PBF, so before merging, the route checks for 7× the
sources' size free (`WHOLE_SCRATCH`) and fails the area with a disk-space
error if it is short. The build's first check (`preflight_disk`) cannot do
this: it runs before the sources are downloaded, and sizes the area from its
box.

## Reading free memory

`machine.available_bytes()` takes the smaller of the container's headroom and
the host's `MemAvailable`. The container's `memory.current` counts page cache,
and after a build has read a few GB of map files most of that is cache the
kernel can reclaim. So the inactive file pages are subtracted, as the kernel
does before it reclaims them. Counting the cache as used made a 4 GB container
look full.

## Measuring again

Run one step in a scratch copy of the map data, never the live one: btrfs
copies it instantly with `cp --reflink`. Point `MAP_DATA_DIR` at the copy.
Sample the step's process tree from `/proc` (`RssAnon` + `RssShmem` per
process), and stub out the database writes. To see the small-server
behaviour, run it with the same image in `docker run --memory=4g
--memory-swap=4g`, with throwaway secrets. The code reads the limit itself.
