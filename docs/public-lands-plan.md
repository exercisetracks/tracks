<!--
SPDX-FileCopyrightText: 2026 Hawk Fugagli
SPDX-License-Identifier: AGPL-3.0-or-later
-->

# Public lands

> Rewritten 2026-12-01. How national forests, wildernesses, parks, BLM, state land and nature reserves get onto the map. It was first written as the plan for a downloadable US-wide pack. That design was dropped before it shipped, because public land should come from the areas the user downloads, as everything else on the map does, and not from a second download covering a country the user never asked for.

## What the maintainer decided

- **Public lands are built by the area downloader.** None are built outside the downloaded areas.
- **A public land that an area's edge cuts through is shown whole.** For example, a small area downloaded inside a national forest still shows the national forest around it.
- **They fade in from z4**, together with the state labels (opacity 4 → 4.6). Large wildernesses and national forests are visible from low zoom.
- **Nature reserves show from about z7**, graded by size.
- **The centre name is larger**, and the outer border band has a little more contrast.

## How it works

1. **An area keeps whole parcels.** Its overlay build (`routes/regions/thematic.py`) keeps every public-land parcel that touches the area's owned ground. A parcel is kept whole and unclipped, before any dissolve. It is written with its OSM id (`w123`, `r456`; `landuse_builder.parcel_id`) to `regions/<id>/parcels.ndjson`, beside the area's `overlay.pmtiles`. The osmium extract uses the `smart` strategy, so a multipolygon reaching past the extract's box comes out complete.
   - Ground handed over from a removed neighbour is rebuilt into `overlay-from-<id>.pmtiles`, and brings `parcels-from-<id>.ndjson` with it (`map_store.parcels_path`).
   - The overlay part itself has no `landuse` layer any more.
2. **The server draws the union once.** `map_store.rebuild_publiclands` builds `master_publiclands.pmtiles` from every area's parcel files.
   - Two areas that reach the same parcel each keep a copy, and the copies are told apart by OSM id. The newest file's copy is drawn, since it comes from the freshest extract.
   - The union is classified, dissolved, graded and its names ranked in one pass (`landuse_builder.build_landuse_features`). Ranked area by area, two neighbours would each place the name of the forest they share.
   - The same archive carries the route shields inside the areas, in a `shields` layer (`shield_points`). Each is a point placed once, with the zoom it shows from, so it holds its place as the map zooms. They ride here because this archive already spans the areas from z4 and reaches the web and the phone's packs.
   - The output is layer `landuse`, z4–12, written through the tippecanoe writer to a temporary file and renamed into place. With no parcels, there is no master.
3. **When it is rebuilt.** It is rebuilt wherever the overlay master is, so after every area install, rebuild and removal (`map_store.rebuild_overlay`).
   - On every pass of the build queue, `map_store.ensure_publiclands` compares the parcel files with what the master was built from (`.publiclands-inputs`). It rebuilds when they differ, which covers a failed rebuild, a master removed by hand and an install from before parcel files.
   - Inputs that failed are not retried until they change.
   - A failed rebuild never fails the area, and the previous master keeps serving.
4. **Serving.**
   - The web map's merged tile joins the master under `pl_` (z4–12, cut down from z12 to z15). See [merged-tiles-spec.md](merged-tiles-spec.md) §10.
   - The phone gets the master as `publiclands-low` (z4–7, shared) and as per-cell packs from z8 to z12 (`map_packs`).
   - The master reaches past the areas, so its identity is in the version of every z8 cell its bounds cover, and not in `default` ([merged-tiles-versions.md](merged-tiles-versions.md)).

`OVERLAY_VERSION` 4 rebuilds every installed area's overlay, so each one writes its parcel file.

## Contracts

**Layer `landuse`:**
- **Polygons:** `cat`, `land_type`, `ownership`, `name` (when named), `min_zoom`.
- **Edge lines:** `cat` and `min_zoom`, where one category of land ends (`landuse_builder._boundary_lines`). Seams between areas of one category are not drawn.
- **Centre label points** (`label=1`): the polygon attributes plus `label_z`, the zoom from which the name shows, from 4 to 14. See "Where names are printed".
- **Edge points** (`edge_label=1`): `bearing`, `side` and the polygon attributes, from z12.

**A parcel file** is one GeoJSON Feature per line: `{"type": "Feature", "id": "<w|r><osm id>", "properties": <OSM tags>, "geometry": ...}`.

## Zooms

- **Grading by area runs on each connected part, after the dissolve.** Small detached scraps therefore no longer inherit a whole forest's zoom.
- **The grades** (`landuse_builder._AREA_GRADES`) are:

  | Zoom | Smallest part, at 40° N |
  |---|---|
  | z4 | 1,400 km² |
  | z5 | 350 km² |
  | z6 | 100 km² |
  | z8 | 20 km² |
  | z9 | 4 km² |
  | z10 | 0.8 km² |
  | z11 | anything smaller |

  The z4 and z5 grades are each about a 10 px square at their zoom.
- **Category floors** keep a category from showing earlier than its grade:
  - z4 for the federal and state categories;
  - z7 for nature reserves, military land and tribal land.
- **Nature reserves have a z7 floor and not lower**, because `leisure=nature_reserve` tags everything from a pocket park to a ranch easement. The area grade still holds the small ones back: a reserve under 0.8 km² shows from z11.

## `label_z`

- **It is ranked at build time**, by `landuse_labels.rank_label_zooms`, ported from the runtime ranking it replaced. The ranking uses:
  - a 120 px grid;
  - a 3×3 neighbourhood;
  - as blockers, the towns the planet basemap draws at each zoom.
- **The towns come from the basemap's `places` layer, not the extract.** Adding place nodes to the extract filter would make every install download its extracts again.
- **The value** is the lowest zoom from which a label wins at every zoom above.
- **A label point's tile minzoom** is `min(label_z, archive maxzoom)`.
- **The style** fades a label in over the zoom before `label_z`, so it is whole at `label_z`. A point without `label_z` shows from z11.

The runtime rankers this replaced cost the map heavily: the web's emptied its tile cache about ten times a scenario, and the phone's reloaded the overlay source at every camera idle. See [map-performance-audit.md](map-performance-audit.md), F1.

## Where names are printed

- **The first name** of an area sits in its largest part, at the part's pole of inaccessibility: the point farthest from every edge, found in Web Mercator so it is the most room on screen. A ring-shaped forest is named on its ring, and a forest with a thin arm is named in its broad part. It is ranked as above.
- **More names** are added for a big area, so that zoomed in on it a name is still on screen once the first is not. They are baked into the master like the first and never move. Every install that has the area's parcels prints them at the same points: the candidates are a lattice aligned to the world, not to the area.
- **How they are picked** (`landuse_builder._more_label_points`): zoom by zoom from the first name's `label_z` up to 14, the candidate farthest from every name already placed is taken while it is at least `LABEL_SPACING_PX` (1600 px) from all of them.
  - The distance is measured halfway through the fade-in, half a zoom before `label_z`, so names drawn whole are about 2,260 px apart. A desktop never shows two names of one area at once. A phone may show none until it zooms further.
  - Zooming in only adds names between those already showing.
- **A name must fit inside.** A candidate counts only from the zoom at which it is `LABEL_CLEAR_PX` (60 px) inside its part, and never before its part's grade.
- **Only the first name is ranked** against towns and other areas' names. The added ones come at zooms where towns are sparse, a screen apart.
- **Edge labels are separate.** The names along boundaries from z12.5 are not counted against these.

## Classification fixes

- **Wilderness Study Areas** are no longer drawn as wilderness. The wilderness check in `classify_landuse` ran before the study-area clause.
- **BLM field-office districts** are administrative areas that hold private land too, so they keep only their ownership and are not drawn as BLM land.

## The look

From `frontend/src/pages/maps/style/layers/publiclands.js`. Every value moves linearly with zoom from z4, and nothing changes from z14 up.

- **Wash:** opacity 4→0, 4.6→.36, 7→.34, 9→.25, 11→.14, 13→.10, 14→.0925.
- **Edge colour:** darker at low zoom, where the edge has to carry the shape. It sits 10% of the way to the wash at z4, 22% at z9 and 40% at z14.
- **Edge width:** 1.1 → 3.4.
- **Edge opacity:** .95 at z4.6, .85 at z12.
- **Edge blur:** 0 at z4, rising to .55.
- **Fades:** every layer fades in (`frontend/src/pages/maps/style/fade.js`). It fades over 0.6 zoom from the layer's own minzoom, and over one zoom from a feature's own `min_zoom` or `label_z`.

The style draws public land from `pl_landuse` only. The overlay's public-land layers and the region filter are gone. Edge (boundary) labels are unchanged.

The before and after screenshots stay out of the repository, because they show where the maintainer lives.
