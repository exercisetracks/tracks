<!--
SPDX-FileCopyrightText: 2026 Hawk Fugagli
SPDX-License-Identifier: AGPL-3.0-or-later
-->

# Public lands: plan of record

> Written 2026-11-29. Public lands (national forests, wildernesses, parks, BLM and state land) get a new look, US-wide coverage from z4, and names ranked when the tiles are built instead of in the browser.

## What the maintainer asked for, and decided

**The look:**
- Public lands fade in from z4, together with the state labels (opacity 4 → 4.6).
- Large wildernesses and national forests are visible from low zoom.
- The main name label is larger.
- The outer border band has a little more contrast, "not by a lot".
- A rework is welcome if the look stays similar.

**Coverage:** a US-wide public-lands archive, for the US only now, but designed so packs for other regions plug in later.

**Outside downloaded areas, past z9:** keep showing public lands.

**Shipping:** the pack is a release asset, downloaded on demand like the planet basemap. It is not baked into the image.

**Classification bugs:**
- The two bugs:
  - Wilderness Study Areas are drawn as wilderness: the wilderness check in `classify_landuse` runs before the study-area clause.
  - BLM field-office districts are drawn as BLM land, although they are administrative areas that hold private land too.
- Both are fixed, and `OVERLAY_VERSION` is bumped so every installed area rebuilds.

**Performance:** faster at the same time.

## Why the design is what it is

Today, public lands come only from each downloaded area's overlay: a `landuse` layer of polygons, name points and edge points, clipped to the area's ground and built for z6 and up. Outside downloaded areas there is nothing. Names are ranked at runtime:
- the web uses `usePublicLandLabelRank.js`, which writes a GeoJSON source and empties its tile cache about ten times a scenario;
- the phone uses `PublicLandLabelRank.kt`, whose `setFilter` reloads the whole overlay source at every camera idle.

Three facts shaped the design:
1. **MapLibre's `within` is false for every polygon** (style-spec `within.ts`: only Point and LineString are tested). The browser cannot hide one source's fills where another covers.
2. **An area's ground is a polygon, not whole z8 cells.** Its bbox minus the other areas. A rule that picks a source per cell would leave gaps or doubles at every area edge.
3. **Overlay features carry no OSM id**, and `dissolve_groups` merges parcels. Deduplicating feature by feature is not possible.

So each feature is tagged with the region it belongs to, when it is built:

- **A region** is a named polygon in a table shipped with the code (`us` today). A parcel belongs to the first region, in table order, that contains its representative point.
- **A region's pack** is built from an extract that covers the whole region polygon. It holds every public-land parcel of that region, unclipped, z4–12.
- **Every public-land feature is tagged with its region**, in the overlay as well as in the pack. Features outside every region have no tag.
- **The style shows overlay public lands only where their region has no installed pack.** It shows pack public lands always.

Each feature is drawn once, from exactly one source:
- With the pack, a US area's public lands come from the pack, with no seams at the area's edge.
- Without the pack, everything works as today, except for the new look.
- Outside the US, the areas' own data keeps working, and a future region is one more table row and one more pack.

## Contracts (every task builds to these)

**Layer `landuse`**, the same schema in the overlay and in a pack:
- **Polygons:** `cat`, `land_type`, `ownership`, `name` (when named), `min_zoom`, `region` (when in a region).
- **Centre label points** (`label=1`): the polygon attributes plus `label_z`, an integer from 4 to 14, the zoom from which the name shows.
- **Edge points** (`edge_label=1`): `bearing`, `side` and the polygon attributes.

**Region codes** are lowercase ISO 3166-1 alpha-2. The table lives in `backend/app/services/publiclands_regions.py` with its data file, and is built from Natural Earth (public domain). The `us` polygon is the USA buffered 20 km out to sea, minus Canada and Mexico: the land border follows the border line, and coastal reserves stay in. **Changing the table means bumping `OVERLAY_VERSION`**, or old overlays show features that a pack also draws.

**Zooms:**
- Grading by area runs on each connected part *after* the dissolve, so small detached scraps no longer inherit a whole forest's zoom.
- Two new grades, 4 and 5, sit at about a 10 px square: roughly 1,400 km² and 350 km² at 40° N. They are tuned on real data in task P1.
- Category floors drop to 4 for the large federal and state categories.
- The overlay is built z4–15. Its z4–5 tiles hold only landuse.
- A pack is built z4–12 and overzoomed to z15.

**`label_z`:**
- It is ranked when the tiles are built, by `backend/app/services/landuse_labels.py`, ported from the runtime ranking: a 120 px grid, a 3×3 neighbourhood, and as blockers the towns the planet basemap draws at each zoom.
- `label_z` is the lowest zoom from which a label wins at every zoom above.
- A label point's tile minzoom is `min(label_z, archive maxzoom)`.
- The style shows a label once the zoom reaches `label_z`. A point without `label_z`, from an overlay not yet rebuilt, shows from z11.

**A pack file** is a PMTiles archive with:
- layer `landuse`, z4–12;
- metadata key `tracks_publiclands`, holding `{schema: 1, region, name, built, source, classify_version}`.

**The index** is JSON: `{schema: 1, packs: [{region, name, url, size, sha256, built, bbox}]}`.

**On the server:**
- Packs are stored at `/map-data/publiclands/<region>.pmtiles`.
- The master is `/map-data/master_publiclands.pmtiles`: the pack itself when there is one, a `tile-join` of them when there are several.
- The master is listed in `MERGED_ARCHIVES`, so its identity moves every tile version.
- The manifest and `/api/tiles/version` gain `"publiclands": {"regions": ["us"]}`, which lists the regions whose pack is installed. The field is optional, and absent means none.

**The Go join:**
- source `master_publiclands`, prefix `pl_`, band 4–12, overzoomed to 15;
- the overlay band becomes 4–15;
- a tile leaves out the overlay's `landuse` layer when every feature in it has a `region` that is listed. A mixed layer is kept, and the style filter handles it.

**The web:** public-land layers draw from `pl_landuse` and from `ov_landuse`. The `ov_` ones are filtered with `!(region in regions)`. `regions` comes with the first style from the version response, and is reapplied when it changes. That change is a single reload, made when a pack is first installed.

**The phone:**
- the same layers in `map_style.json`, from a `master_publiclands` source and from the overlay;
- `regions` written into `style.json` when it is served;
- packs: a shared `publiclands-low` at z4–7, plus cell packs at z8–12.

## The look

| Layer | Now | New |
|---|---|---|
| Fill | from z6; opacity 6→0, 6.6→.22, 8.5→.22, 11→.10, 15→.09 | from z4; 4→0, 4.6→.22, then unchanged |
| Border band | `mixByCat(0.5)`; width 6→1, 11→2.4, 14→3.4; opacity 6→0, 6.6→.55, 12→.75 | `mixByCat(0.4)`; width 4→0.6, 6→1, 11→2.4, 14→3.4; opacity 4→0, 4.6→.65, 12→.85 |
| Centre name | runtime-ranked; size 7→11, 11→13, 14→15.5 | `label_z`; size 4→11, 7→12.5, 11→14.5, 14→17; fades in 4→4.6 |

Edge (boundary) labels are unchanged. The numbers are tuned against before and after screenshots, which stay out of the repository because they show where the maintainer lives.

## Tasks

The work is run as in the [map performance plan](map-performance-plan.md): an orchestrator gives each task to a fresh subagent with a narrow brief, and no two running agents own the same file.

| Wave | Task | Owns |
|---|---|---|
| 1 | **B1 Builder:**<ul><li>the classification fixes;</li><li>the region table and tagging;</li><li>grading per part, with grades 4–5;</li><li>the overlay built z4–15;</li><li>the writer's attribute list;</li><li>the `OVERLAY_VERSION` bump.</li></ul> | `landuse_builder.py`, `tippecanoe_writer.py`, `map_builds.py` (version only), `publiclands_regions.py` + data + its script |
| 1 | **B2 Ranking:** `rank_label_zooms` as a pure function, with tests. It is wired in after B1. | `landuse_labels.py` |
| 1 | **G1 Go join:**<ul><li>the `pl_` band;</li><li>the overlay from z4;</li><li>the overlay `landuse` drop rule;</li><li>the manifest field;</li><li>goldens.</li></ul> | `go-pmtiles/merged/`, `spec/merged-tiles/`, `docs/merged-tiles-spec.md` |
| 1 | **W1 Web style:**<ul><li>layers from both sources;</li><li>the region filter;</li><li>the new look;</li><li>`usePublicLandLabelRank.js` and its source deleted;</li><li>point info.</li></ul> | `frontend/src/pages/maps/` |
| 1 | **S1 Server packs:**<ul><li>index, download and verification;</li><li>import from a local directory;</li><li>merge, manifest field, triggers;</li><li>progress through the global download tracker.</li></ul> | new `publiclands_packs.py`, `map_store.py`, `main.py`, the maps routes |
| 2 | **B2 wiring:** towns from the planet basemap's `places` layer, present at each zoom, are passed to `rank_label_zooms`. They come from the basemap rather than the extract, because adding place nodes to the extract filter would make every install download its extracts again. | `landuse_builder.py`, `landuse_labels.py` |
| 2 | **P1 Pack build:** `backend/scripts/build_publiclands_pack.py`, run on a regional extract already on disk. It measures size and tile bytes for each zoom, and the grade thresholds are tuned from that. | the script |
| 3 | **M1 Phone:**<ul><li>`map_style.json` and its regions;</li><li>pack keys and `PackStore`;</li><li>`PublicLandLabelRank.kt` deleted;</li><li>the legend colours made to match.</li></ul> | `mobile/`, `map_packs.py`, `static/map_style.json` |
| 4 | **Verify:**<ul><li>a test area built under its own compose project;</li><li>screenshots, before and after;</li><li>the `frontend/perf` scenario;</li><li>every suite touched.</li></ul> | — |

**The maintainer's steps** (not done by agents):
- downloading the full-US extract (about 10 GB);
- building the real US pack;
- publishing it and the index as a release asset.

GitHub release assets are the default host. A release with no APK must not confuse Obtainium, which watches this repository's releases: the pack goes up as a pre-release, or in a repository of its own.

## Security

The pack is data the server fetches and serves, so its download carries the checks the planet download lacks:
- https only, from GitHub release hosts;
- a size cap, checked against the size in the index;
- sha256 verification;
- a PMTiles header and metadata check;
- an atomic install.

Each decision is written down where it is made in `publiclands_packs.py`.
