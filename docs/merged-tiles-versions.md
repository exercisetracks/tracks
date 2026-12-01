<!--
SPDX-FileCopyrightText: 2026 Hawk Fugagli
SPDX-License-Identifier: AGPL-3.0-or-later
-->

# Merged tile versions

The web map's merged tiles (`/api/tiles/merged/{z}/{x}/{y}.mvt`) are cached
forever under a version in their URL. That version used to be one string for
the whole world, so any area install changed every tile URL and every browser
refetched the whole map, the unchanged planet included (map performance audit,
F5). This file is the format of the per-cell versions that replace it. Three
readers implement it: the backend (`app.services.map_store`), the Go tile
server, and the browser. They must agree exactly, or a tile is requested under
a version the server refuses, or cached under the wrong one.

## The file

`/map-data/tile-versions.json`: `tile-versions.json` in the map data directory
(`settings.map_data_dir`), beside the master archives.

```json
{
  "schema": 1,
  "cell_zoom": 8,
  "low": "3f9c0a1b2d4e5f60",
  "default": "a1b2c3d4e5f60718",
  "cells": {
    "44/90": "0c1d2e3f40516273",
    "45/90": "8495a6b7c8d9eaf0"
  },
  "archives": {
    "planet_basemap.pmtiles": {"ino": 1835011, "size": 18204517712, "mtime_ns": 1763912345123456789},
    "master_overlay.pmtiles": {"ino": 1835342, "size": 412559104, "mtime_ns": 1764400000987654321}
  },
  "publiclands": {"regions": ["us"]}
}
```

| Field | Meaning |
|---|---|
| `schema` | Format version, an integer. This document describes `1`. A reader that finds any other value treats the file as missing. |
| `cell_zoom` | Always `8`. Written so a reader can check it rather than assume it. |
| `low` | The version of every tile with z < 8. |
| `default` | The version of every tile with z ≥ 8 whose cell is not in `cells`. |
| `cells` | One version per z8 cell that has map areas near it, keyed `"x/y"` (the z8 tile's x and y, decimal, no zoom). |
| `archives` | Which files the versions were computed from: for each of the merged tile's seven archives that existed then, keyed by file name, its inode (`ino`), `size` in bytes and mtime in nanoseconds (`mtime_ns`), all integers. A missing archive is left out. Added within schema 1: a file without it is from an older backend (The Go server, below, says what that means). |
| `publiclands` | Optional. `{"regions": [...]}`: the regions whose public-lands pack is installed, as lowercase ISO 3166-1 alpha-2 codes, read from the public-lands master itself (`publiclands_packs.master_regions`), so it can only name what is served. Left out when there is none, and absent means none. Added within schema 1. It changes bytes, not versions: what it does to a tile is in [merged-tiles-spec.md](merged-tiles-spec.md) §10. |

Every version is 16 lowercase hex characters: an opaque string. Readers
compare versions for equality and put them in URLs; they never parse them or
order them. The file is compact JSON with sorted keys, but readers must not
depend on either.

## A tile's version

For a merged tile `z/x/y`:

- **z ≥ 8:** its key is its z8 ancestor, `(x >> (z - 8)) + "/" + (y >> (z - 8))`.
  The version is `cells[key]`, or `default` when the key is not there.
- **z < 8:** the version is `low`. A tile below z8 spans many cells, so it has
  one version that moves whenever any cell's does.

Examples: `7/22/45` → `low`; `8/44/90` → `cells["44/90"]`;
`15/5637/11647` → `cells["44/90"]` (5637 >> 7 = 44, 11647 >> 7 = 90);
`12/0/0` with no `"0/0"` entry → `default`.

## How the versions are made

Each is a hash prefix of what the tiles in its scope are made from, never a
file time. That is what makes the rest of the map stay cached: when an input
does not change, its version does not either, however many archives were
rewritten around it.

- **A cell** (`cells`) hashes, for each of the merged tile's cell layers
  (basemap, overlay, contours, places), `map_packs.cell_version`: the areas
  within `map_packs._NEAR_DEG` (0.1°) of the cell, by id and last change; the
  planet basemap's identity for the basemap; the POI build's digest of the
  cell's places for places (below). It adds the long-routes archive's
  identity, the one global input the merged tile has at z ≥ 8. Every area
  that is not deleted counts, not only installed ones, because a build
  publishes into the masters phase by phase before it is marked installed.
- **`default`** hashes the planet basemap's identity, the routes archive's
  identity, and the place digests of every cell not in `cells` (or the places
  archive's identity when there are no digests).
- **`low`** hashes `default` and every entry of `cells`.
- **The public-lands packs** (`master_publiclands.pmtiles`), when the file
  exists, add its identity to every cell's version and to `default`, and so
  to `low`. A pack covers a whole region, inside the areas and out, so
  installing, updating or removing one moves every version. The regions are
  read from the same file, so a change of `publiclands.regions` always comes
  with new versions, and a browser never keeps a tile joined under the old
  list. Without the file nothing is added: an install with no pack keeps the
  versions it had before packs existed.

The cells listed are exactly those with an area within 0.1° of them. When an
area is removed, the cells only it was near leave the list and go back to
`default`.

### Place digests

The places archive (`master_pois.pmtiles`) is rebuilt whole whenever the place
index changes anywhere, which is every install. Each build also writes
`master_pois.cells.json` beside it:

```json
{"schema": 1, "cell_zoom": 8, "archive": "<size>:<mtime_ns>", "cells": {"44/90": "<16 hex>"}}
```

A cell's digest is a hash of the lines given to tippecanoe for every place
that lands in that cell's tiles: its own cell, and a neighbour when it is
within tippecanoe's buffer (5/256 of a z8 tile) of the edge. Places are
written in a fixed order, so the same places give the same digests. A cell
with no places has no entry. `archive` names the archive the digests describe;
a sidecar whose `archive` does not match the served file is ignored, and the
archive's own identity is used instead, which moves on every rebuild. Only
the backend reads this sidecar; the other readers see its effect through
`tile-versions.json`.

## When it is rewritten

The backend rewrites the file:

- after each master archive rewrite in `map_store` (`publish`, `drop_area`,
  `rebuild_overlay`), inside the build queue's writer lock;
- on every reload trigger (`map_store.write_reload_trigger`), which is where
  an area's build or removal ends, and where the places build, the routes
  build and the planet downloads report their changes;
- once at every start, by the primary worker (`main._write_tile_versions_at_start`),
  so a file from an older backend gains `archives`, and one that came back
  with a restore of `/map-data` is recomputed for the files now there;
- by `GET /api/tiles/version` when the file does not exist (an install from
  before it).

Writes are serialised by an exclusive `flock` on `.tile-versions.lock` beside
the file, and each writer computes the manifest while holding it, so the last
file written always reflects the newest state. The new contents go to a temp
file in the same directory (`.tile-versions-*.json`), which is then renamed
over the old file: a reader sees either the whole old file or the whole new
one. When the contents would be identical, the file is not renamed, but its
mtime is still set to now (for a tile server from before `archives`, which
compares times). The contents change whenever a version does or an archive
is replaced. A reader that watches for changes can watch the file's inode.

`archives` is read first, before anything is hashed, under the same lock.
The record can then never name a file newer than the versions describe: an
archive renamed in while the versions are computed is recorded as the file
it replaced.

## When the file is missing

The backend deletes the file when it cannot compute it (the database is
unreachable, say), rather than leave versions that may no longer describe the
tiles. A missing file, an unreadable one or a `schema` other than `1` all
mean the same thing to a reader: fall back to the single version the backend
has always served.

- **The browser** uses `merged` from `GET /api/tiles/version` for every
  merged tile, as before. The endpoint returns `"cells": null` in that case.
- **The Go server** accepts the `merged` version (the archives' mtimes) for
  every tile, and refuses a per-cell one with a 409, as for any stale `v`.
  It does not keep serving from a manifest it read earlier, because the file
  was removed precisely because those versions may be stale. An unreadable
  file, or one with a malformed field, counts as missing (`publiclands` is
  the one exception, below). It then knows of no packs, and keeps the
  overlay's landuse in every tile: bytes the style hides, never a gap.

## The Go server

`go-pmtiles/merged/server/versions.go` (`CellManifest`). The details are in
[merged-tiles-spec.md](merged-tiles-spec.md), "Go server deviations", item 9.

- **Reading.** The manifest is stat'ed with the archives, at most once a
  second, *before* them, and reread when its inode, mtime or size changes. A
  `v` that does not match forces that re-stat at once, so a client that read
  a new manifest from the backend first is not refused.
- **Checking.** A tile's `v` must equal its version above. Anything else is a
  409 with `no-store`, and the browser rechecks `/api/tiles/version` when it
  gets one (`useRegionDownload`).
- **The two renames.** Unless every archive a tile reads is the file
  `archives` records (inode, size and `mtime_ns` from the stat the server
  opened it with), the manifest has not caught up yet. A matching `v` is then
  served with `no-cache`, not immutable, so new bytes are never cached for
  good under the version the manifest still names. A rename is always a new
  inode, so a renamed-in archive never matches the record of the file it
  replaced. An archive the record does not list, or one it lists that is
  gone, is a mismatch too; missing on both sides matches. That closes the
  race in Limits below, on this server's side.
- **The regions.** `publiclands.regions` is read with the rest of the file.
  Inside its band, the overlay's `landuse` is left out of a tile when every
  feature in it is in a listed region (spec §10), so the list changes a
  tile's bytes with no archive changing. It is therefore part of the key the
  server caches joined tiles under: a tile built under one list is never
  served under another. A `publiclands` of any other shape means no packs,
  and the rest of the file is still used. The strictness above protects the
  versions, and the regions are not versions: read as none, they cost the
  bytes of a layer the style hides, where refusing the file would refuse
  every per-cell `v` the backend hands out.
- **Why not times.** The obvious rule, "the archive changed before the
  manifest was written", has to use the archive's ctime, since its mtime can
  be long before its rename. But ctime also moves on `chown` and `chmod`.
  The backend's entrypoint runs `chown -R /map-data` on every start, and a
  restore, a backup tool or an admin's `chmod` do the same: under that rule
  each sent every merged tile to `no-cache` until the manifest was next
  rewritten. None of `archives`' three fields moves on either.
- **An older manifest.** Without `archives`, the server falls back to that
  time rule: while an archive the tile reads changed (later of ctime and
  mtime) at or after the manifest's mtime, `no-cache`. Only a backend from
  before the record writes such a file, and the current one replaces it at
  its first start.

## `GET /api/tiles/version`

It keeps every field it returned before (each archive's mtime under its name,
and `merged`), for the phone and for older web clients. It adds `cells`: the
contents of `tile-versions.json` as written, or `null` when there is none.
The endpoint reads the same file the Go server reads, so the two cannot
disagree. It also adds `publiclands`, in the same shape as the file's: the
file's own copy when there is one, so the regions the browser filters by
and the tiles' versions describe the same master; read from the master when
there is no file; left out when there are no packs.

## Limits

- **An area's last change is a time.** A cell's version includes the area's
  `updated_at`, which moves with every status, progress update and heartbeat.
  A rebuild of an area with unchanged data (an overlay upgrade, say) therefore
  moves its cells' versions although their tiles may not have changed, and a
  removal moves the cells of the neighbour that inherits its ground. These
  cost one refetch of those cells, never a stale tile.
- **Content moves before the version.** A master is renamed into place, and
  then the manifest is rewritten. A tile fetched in that moment is new
  content under the old version. That version is not handed out again, with
  one exception: when a cell's inputs return exactly to an earlier state —
  an area removed, so its cells return to `default`. A copy fetched under
  `default` in the moment a build first published into that cell would hold
  the build's tiles under a version that is later reused. The window is
  milliseconds wide and only at the start of a build. The Go server closes
  it by serving `no-cache` until the manifest records the archives it is
  serving (see The Go server, above).
- **Contour rings outlive their area.** A build traces contours 0.05° past its
  box, and a removal drops only tiles inside the box, so ring tiles can stay
  in `master_contours` in a cell that has gone back to `default`. That is an
  existing quirk of removal; the version follows the inputs and does not see
  it.
- **Places outside areas move `default`.** Only cells with areas are listed,
  so a changed place in any other cell (a GNIS import) moves `default`, and
  with it every unlisted cell, rather than only its own cell. Listing every
  cell with places would list most of the country.
- **The planet and routes archives are identified by size and mtime.** They
  are downloaded or built rarely, and hashing 18 GB on every write is not an
  option. Replacing either with identical bytes moves every version once.
