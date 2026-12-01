<!--
SPDX-FileCopyrightText: 2026 Hawk Fugagli
SPDX-License-Identifier: AGPL-3.0-or-later
-->

> Written 2026-11-28 as step 2A of [map-performance-plan.md](map-performance-plan.md) (Phase 2), from the code as it stood at release 1.9.4. It describes what the Python did, not what it should have done. Suspected bugs are listed separately at the end, so a Go port could choose to match them or fix them on purpose. §10, the public lands, was added on 2026-11-30: the Python never had them, and that section is the Go server's rule.

# The merged vector tile: what the Python did

The web map reads every vector archive through one URL, `/api/tiles/merged/{z}/{x}/{y}.mvt`. That tile is now joined and served by the Go tile server in `go-pmtiles/merged/` (the `tiles-merged` service; "Go server deviations" below says where it departs from the Python on purpose, and how it is served). This spec was taken from the original it replaced: a join per request in the backend's Python, `backend/app/services/merged_tiles.py`, served by `backend/app/routes/tiles.py`. The audit's F6 and §3.6 show why that was slow when cold: pure-Python PMTiles directory parsing for every tile, and a decode, clip and encode for every overzoomed one. The Go server had to give the same answer, and this file is that answer, rule by rule. The golden tiles in [`spec/merged-tiles/`](../spec/merged-tiles/README.md) are the same answer as data, and the Go server's golden test (`go-pmtiles/merged/server`) holds it to them.

The Python has since been removed from the backend. Its last commit is `12f5e8d`, where the citations can still be read: they are to `merged_tiles.py` (written `mt:`), `routes/tiles.py` (`rt:`), and `backend/app/main.py` (`main:`), as they stood then. The one piece kept is the global version string (§8), now `map_store.merged_version()`. Where the behaviour comes from a library, the library is named: mapbox-vector-tile 2.2.0, shapely 2.1.2 (GEOS), pmtiles 3.8.1, Starlette 1.7.0 and FastAPI 0.142.2, as installed in the backend image.

---

## 1. Request routing

- The browser asks for `/api/tiles/merged/{z}/{x}/{y}.mvt[?v=…]`. Caddy strips `/api` and proxies to the backend (`caddy/Caddyfile`, `handle /api/tiles/merged/*`). The backend route is `GET /tiles/merged/{z}/{x}/{y}.mvt` (rt:28).
- `z`, `x` and `y` are parsed as integers by FastAPI (rt:29). A non-integer gives FastAPI's 422 JSON error. Any other extension gives 404. Negative values parse (see Suspected bugs, 2).
- Only `GET` is routed. `HEAD` gets 405.
- There is no sign-in, as for every `/api/tiles` path (rt:35-39).
- The web style requests zooms 0–15 (`frontend/src/pages/maps/style/index.js`, `mergeSources`: `minzoom: 0, maxzoom: 15`). MapLibre overzooms z15 tiles itself past that.

## 2. The archives

Every archive is `{map_data_dir}/{name}.pmtiles` (mt:84-85). `map_data_dir` is `/map-data` (`backend/app/config.py:20`). The Python had six, in this order (mt:60-67); the public-lands packs were added after it as a seventh, last (§10):

| # | Archive | Layer prefix | Read natively at | Overzoomed at |
|---|---|---|---|---|
| 1 | `planet_basemap` | none | z0–12 | z13–15, only where #2 has no tile (§4) |
| 2 | `master_basemap_detail` | none | z13–15 | never |
| 3 | `master_overlay` | `ov_` | z4–15 (z6–15 in the Python; §10) | never |
| 4 | `master_routes` | `rt_` | z3–12 | z13–15, from z12 |
| 5 | `master_contours` | `ct_` | z9–12 | z13–15, from z12 |
| 6 | `master_pois` | `po_` | z4–13 | z14–15, from z13 |
| 7 | `master_publiclands` | `pl_` | z4–12 | z13–15, from z12 (§10) |

The prefixes match the frontend's `MERGED_PREFIX` (`index.js`: overlay `ov_`, routes_osm `rt_`, contours `ct_`, pois `po_`, publiclands `pl_`, basemap none). The style refers to the joined layers by those names, and `promoteId: { rt_routes: "feat_key" }` keys route hover on `feat_key`.

The zoom bands are **hard-coded**. The archive's own header `min_zoom`/`max_zoom` are never consulted (mt:263-276):

- Below the band's first zoom, the archive gives nothing, even if it has a tile there (mt:264-265).
- Inside the band, the tile at exactly z/x/y is read (mt:266-268).
- Above the band's last zoom, the tile at the last zoom is read and cut down (mt:269-276). A tile the archive has at the requested zoom is **ignored**. The fixtures put a z13 tile in `master_routes` and one in `master_publiclands`, and neither must appear.

A missing archive file contributes nothing (mt:100-101, mt:119-121). It is not an error. A corrupt one raises, and the request fails with a 500.

### Reading a tile

- The tile id is the standard PMTiles Hilbert id (`pmtiles.tile.zxy_to_tileid`). The reader follows the root directory and up to three levels of leaf directories, and honours run-length entries (`pmtiles.reader.Reader.get`).
- Tile data that starts with the gzip magic `1f 8b` is gunzipped. Anything else is used as it is (mt:125-126). The header's `tile_compression` is **not** consulted, so sniff, don't trust the header. The fixtures' `master_contours` stores its tiles uncompressed.
- An absent tile, or a zero-length one, is "no tile" (mt:122-124). A tile that is present but **gunzips to zero bytes** comes back as `b""`, which every caller also treats as no tile (mt:268 `if raw`, mt:272 `if not parent`, mt:296 `if detail`). This matters for the planet/detail rule (§4). The fixtures have one at detail 13/4097/4097.

## 3. Native tiles: renaming at the protobuf level

A tile read inside its band is **not decoded as MVT**. Only its layer names are rewritten (mt:159-197):

- With an empty prefix (both basemaps) the bytes are returned untouched (mt:161-162).
- Otherwise the `Tile` message is walked field by field. Every top-level field must be length-delimited (wire type 2), or it raises and the request is a 500 (mt:168-169). Fields other than `layers` (3) are re-emitted as they are (mt:173-175).
- Inside each `Layer`, every field is copied in its original order. Only field 1 (`name`) is replaced, by `prefix + name` (UTF-8) (mt:184-185). Varint and fixed32/64 fields are copied as raw bytes (mt:188-195). Length-delimited fields are re-emitted with a freshly encoded key and length (mt:186). That is byte-identical to the source whenever the source used minimal varints, which every real encoder does.
- So a native layer keeps its features, keys, values, value types, ids, extent and version exactly. The goldens record a `layer_sha256` of each output layer's bytes. A Go rename at the protobuf level must reproduce it for every layer marked `"how": "passthrough"`.
- Empty layers (no features) are kept as they are. The fixtures' `rt_route_labels` at z12 is one.

## 4. The basemap at z13–15

At z13–15 the planet has no tiles, and the detail archive only covers downloaded areas. The rule is "detail if there is any, else the planet's z12 cut down, never both" (mt:291-297):

1. Read `master_basemap_detail` at z/x/y.
2. If it gives a non-empty tile, the planet contributes nothing, and the detail tile is used natively (§3, no prefix).
3. Otherwise the planet's z12 ancestor is overzoomed (§5) with no prefix, and the detail archive contributes nothing.

"Non-empty" means non-empty bytes **after gunzip**. A detail tile with layers but no features still counts as detail and hides the planet.

## 5. Overzoom: decode, scale, clip, re-encode

Used for the planet at z13–15 (from z12), routes and contours at z13–15 (from z12), and POIs at z14–15 (from z13); and since the Python, public lands at z13–15 (from z12, §10). So `dz = z − last zoom` is 1, 2 or 3 (mt:270).

- **Parent and offset** (mt:271-275): the parent is (`x >> dz`, `y >> dz`) at the band's last zoom, and the child's offset among its parent's children is `cx = x − ((x >> dz) << dz)`, likewise `cy`. If the parent is absent or empty, the part is empty (mt:272-273).
- **Decode** with mapbox-vector-tile, y down (mt:209): coordinates are taken as stored, in the layer's own extent. Layers come out in the tile's order. Features without an id decode as id **0** (the decoder reads `feature.id`, a proto2 field whose default is 0).
- **Transform** each geometry by `x' = k·x − cx·4096`, `y' = k·y − cy·4096`, with `k = (4096 / layer.extent) · 2^dz` (mt:214-215, mt:222). The output extent is always 4096, whatever the source's. The fixtures' contours layer has extent 1024.
- **Clip box**: `[−256, −256] … [4352, 4352]`, that is 4096 plus a 256-unit margin on every side, inclusive (mt:73-76, mt:211).
- **Per feature** (mt:217-231):
  - A geometry the decoder cannot turn into a shape is skipped (mt:218-221).
  - It is dropped if it does not intersect the box. The test is GEOS `intersects`, so touching the boundary counts as intersecting (mt:223-224).
  - A **`Point`** is kept unclipped (mt:225). It is inside the box or on its edge.
  - Anything else is intersected with the box (GEOS overlay). If the result is a `GeometryCollection`, only the parts of the original's dimension are kept, flattened into one geometry or its Multi- form, and the feature is dropped if none remain (mt:241-260). This is the "polygon along the clip edge leaves a stray line" case, which once 500'd the whole tile. A result that is **not** a collection is kept whatever its type (see Suspected bugs, 4).
  - A `MultiPoint` is intersected too, and comes out as a `Point` when one point survives. The fixtures show this at 13/4097/4096 and 14/8192/8192.
  - Empty results are dropped (mt:226-227).
  - Properties are kept as decoded. The id is kept whenever it is not `None`, so it is **always** kept, as 0 for features that had none (mt:229-230).
- **Layers**: a layer is emitted only if at least one feature survived the clip, so empty source layers disappear (mt:232-233). It is named `prefix + name`, keeps the source's layer order, and is written with version 2 and extent 4096. If no layer survives, the part is empty (mt:234-235).
- **Re-encode** (mt:236-238), with mapbox-vector-tile's `encode` and `y_coord_down: True`, `extents: 4096`, otherwise its defaults:
  - **Rounding**: polygon coordinates go through Python `round()` (`enforce_polygon_winding_order`), and line and point coordinates through `int(round())` (`GeometryEncoder.coords_on_grid`). Python's `round` is **round-half-to-even**. In Go that is `math.RoundToEven`, not `math.Round`. Only vertices the clip introduces can be fractional, since scaling integer coordinates by 2–8 (or 4096/extent) gives integers.
  - **Winding**: polygons are re-oriented with `shapely.orient(sign=1.0)`: exterior rings positive area in tile coordinates, so clockwise on screen with y down, as the MVT spec wants, and interiors the opposite. An invalid polygon after rounding is still encoded (`on_invalid_geometry` is unset).
  - **Degenerate parts**: consecutive duplicate points (after rounding) are dropped. A line or ring left with no `LineTo` is dropped. If a polygon's exterior goes, its holes go with it. A feature whose whole geometry goes is not written, but its layer still is, possibly with zero features.
  - **Rings** are written without the closing point (MVT `ClosePath`).
  - **Feature type**: Point or MultiPoint is `POINT`, (Multi)LineString is `LINESTRING`, (Multi)Polygon is `POLYGON`.
  - **Ids**: written whenever the id is a non-negative number, so always (as 0 when the source had none).
  - **Properties**: keys in first-seen order per layer. Values are deduplicated per layer, booleans separately from the rest. Types are re-chosen: `str` is `string_value`, `bool` is `bool_value`, any `int` is `int_value` (negative ones too), and any `float` is `double_value`. So a source `float_value`, `sint_value` or `uint_value` comes out as `double_value` / `int_value`. The goldens record each value's field as `property_types`.
- The geometry operations are GEOS's. A ring's start vertex, and the order of the parts of a Multi- result, are whatever GEOS gives, not a rule. The goldens show it, e.g. the `earth` square starts at a different corner in each child.

## 6. Joining and the empty tile

- Parts are joined in the archive order of §2: planet (or nothing), detail, overlay, routes, contours, POIs (mt:290-299), and public lands last (§10). The body is the **concatenation** of the parts' bytes (mt:299), which is a valid MVT whose layers are each part's layers in turn. Layer order in the output is therefore archive order, then each tile's own layer order.
- Nothing checks for layer-name collisions across parts. The prefixes prevent them, and the planet/detail rule keeps the two unprefixed archives apart.
- If the concatenation is empty, the tile is "none", and the route answers **204** (mt:300, mt:305, rt:45-46). In the Python this included a z5 request where only an out-of-band overlay tile existed; now it includes a tile whose only layer §10 left out (the goldens' z5 case with both regions listed).
- Otherwise the body is `gzip.compress(body, compresslevel=6)` (mt:300). Its bytes are not a contract (gzip headers and levels differ between implementations), but the goldens' `body_sha256` is the SHA-256 of the **ungzipped** body. A Go server reproduces it when every layer is passthrough and it frames each top-level layer field minimally.

## 7. Zoom bounds

`MAX_ZOOM = 15` (mt:71). A request with `z < 0` or `z > 15` returns "none" before any archive is read (mt:281-282), so it is a 204 like any empty tile, with the same Cache-Control rule. There is no check of `x` or `y` against `2^z` (see Suspected bugs, 1 and 2).

## 8. The response

| | 200 | 204 |
|---|---|---|
| Body | gzipped MVT (§6) | none |
| `Content-Type` | `application/vnd.mapbox-vector-tile` (rt:49) | none |
| `Content-Encoding` | `gzip`, always (rt:50) | none |
| `Cache-Control` | `public, max-age=31536000, immutable` if `v` is non-empty, else `no-cache` (rt:44) | the same rule (rt:46) |
| `Vary` | `Origin` (from CORSMiddleware, main:481-487) | `Origin` |
| `ETag`, `Last-Modified` | none, and no 304s | none |

- **`v`** is only looked at for the header. Any non-empty value, current, stale or made up, gets the immutable header on the **current** bytes (rt:44). Missing or `v=` (empty) gets `no-cache`. `v` plays no part in which bytes are served or in the server's cache key.
- **`Accept-Encoding` is ignored**: the body is gzipped even for a client that sent `identity`. Starlette's GZipMiddleware (main:480) leaves the response alone because it already has a `Content-Encoding`, and so does Caddy's `encode zstd gzip`.
- `Content-Length` is set by Starlette for 200s, and absent on 204s.
- What the browser sends as `v` comes from `/api/tiles/version`'s `merged` field, which was `merged_tiles.version()` and is now `map_store.merged_version()`, unchanged. That is the archives' mtimes in §2's order, as integer seconds, `-`-joined, with `0` for a missing file (mt:88-94, rt:64-66), e.g. `1732752000-0-1732752100-…`: six parts in the Python, seven since the public-lands packs, which were appended last (`map_store.MERGED_ARCHIVES`) so the six parts before them kept their places. Phase 2 keeps that endpoint in Python, so the Go server need not hand it out (it rebuilds it only as its fallback version), but anything that changes the bytes it serves must change some archive's mtime, or browsers keep the old tile for a year.

## 9. Picking up a rewritten archive, and the cache

- Archives are rewritten by atomic replace: built beside the master, then `os.replace`d over it (`backend/app/services/tile_archives.py`, `merge`), so a rewrite is a new inode with a new mtime.
- On **every** tile request, each archive it reads is `stat`ed. If the float `st_mtime` differs from the one its open reader was made at, the old file is closed and the archive is reopened and mmapped (mt:97-115). There is no reload trigger: `/map-data/.reload-trigger` is for go-pmtiles' `reload-wrapper.sh`, and the Python never looks at it.
- Joined tiles, including "none" results, are kept in a per-process LRU of 2048 entries, keyed by (`version()`, z, x, y) (mt:78-79, mt:283-288, mt:301-304). Because `version()` changes with any archive's mtime, a rewrite makes every key new. The old entries simply age out.
- Readers are per process, and so is the cache: production runs two uvicorn workers, each with its own.

For the Go server this means it may cache whatever it likes, but must never serve bytes from an archive that has since been replaced. Reopening on an mtime or inode change, or on the reload trigger, both meet that. Since §10 the same holds for the regions the manifest lists: a tile joined under one list is never served under another.

## 10. Public lands: the packs, and the overlay's landuse

Added after the Python, which never had it ([public-lands-plan.md](public-lands-plan.md), "The Go join" under "Contracts"). The golden cases for it come from the reference join that `spec/merged-tiles/make_fixtures.py` carries, and they name their manifest (`request.manifest`).

- **The archive.** `master_publiclands`, prefix `pl_`, read natively at z4–12 and cut down from z12 at z13–15 (§5), joined last (§6). It holds the installed public-lands packs, one per region, each with every public-land parcel of its region, unclipped, in a layer `landuse`, so it reaches the map as `pl_landuse`. Most installs have no pack, and then it is missing like any other archive (§2): no layer, `0` in the archives' version (§8).
- **The overlay from z4.** The overlay is built from z4 now, its z4–5 tiles holding only landuse, so its band is z4–15 where the Python's was z6–15.
- **The regions.** The versions manifest's `publiclands.regions` lists the regions whose pack is installed ([merged-tiles-versions.md](merged-tiles-versions.md)). A manifest without it, no manifest, and a field of any other shape all mean none.
- **The rule.** Inside its band, the overlay's tile leaves out its layer `landuse` when the manifest lists at least one region, the layer has at least one feature, and every feature's `region` is a string the manifest lists. Otherwise the layer is kept whole, byte for byte (§3). In detail:
  - Only a layer named exactly `landuse`, only the overlay's, and only on the native path. The overlay is never cut down: its band ends at `MAX_ZOOM`.
  - A feature's last `region` tag is the one that counts, since every reader builds a feature's properties as a map. The value must hold `string_value` and no other field.
  - A feature outside every region has no `region`, and keeps the layer; so does one whose region has no pack.
  - Only the layer's keys, values and each feature's tags are read. The geometry is never decoded.
  - Anything unexpected keeps the layer: tags that are not packed (which MapLibre's vector-tile-js cannot read), an index past the keys or values, a malformed layer.
- **Why.** An area's overlay holds its public lands clipped to the area's ground; a region's pack holds all of them. Where a region's pack is installed, the pack is the only source of that region's public lands: the style hides every overlay feature whose `region` the manifest lists (`!(region in regions)`), and shows every pack feature. Nothing in the browser can choose between the two another way: MapLibre's `within` is false for every polygon, an area's ground is a polygon rather than whole cells, and overlay features carry no id to deduplicate by (public-lands-plan.md, "Why the design is what it is"). So a layer whose every feature is in a listed region is bytes nobody draws, and is left out. A layer with any other feature is kept whole: the style's filter already hides its packed features, and cutting those out here would mean decoding and re-encoding the layer, which the native path exists not to do. The rule therefore never changes what is drawn. It only saves the bytes.
- **Caching.** The regions change tiles' bytes without any archive changing, so they are in the key of the server's joined-tile cache (Caching and reloading, below). Browsers cache under the versions, and every version moves with the pack master's identity (public-lands-plan.md: the master is in `MERGED_ARCHIVES`), from which the backend also reads the regions.

---

## Suspected bugs (left as they are)

These are behaviours of the Python that look unintended. The goldens avoid them, except where noted, so a Go server is free to fix them, but each fix should be a decision rather than an accident.

1. **x/y out of range is a 500.** Nothing bounds x or y. For `x ≥ 2^z` or `y ≥ 2^z`, `pmtiles.zxy_to_tileid` raises `ValueError`, and the route answers `500 Internal Server Error`, e.g. `/tiles/merged/0/1/0.mvt`. (A 204 or 400 is the obvious fix.)
2. **Negative x/y alias other tiles.** FastAPI accepts `-1`, and `zxy_to_tileid` only checks the upper bound. With negative numbers its bit arithmetic lands on some valid id: `0/-1/0` serves the z0 tile, and `(1, −1, 0)` is the id of 1/1/0. So a garbage URL returns a real tile, cached immutably if it carries a `v`.
3. **A stale `v` is cached for a year on the current bytes** (§8). A browser holding an old version string, for instance a page loaded just before a region merge, fetches the new tile under the old URL. From then on that URL means the new bytes in its cache, and a later client with the same stale URL can get either. Phase 3 of the plan (409 for a `v` that is not the tile's) is the fix.
4. **Touching the clip box changes a feature's type.** `_same_kind` only filters `GeometryCollection`s (mt:249-250). A line that only touches the box at a point intersects it, and its intersection is a bare `Point`, which is then written as a `POINT` feature in a line layer. A polygon that only touches the box along an edge becomes a `LINESTRING` in a polygon layer. Both were confirmed by calling `_overzoom` directly. The goldens contain neither case, and a Go port should drop such features.
5. **Every overzoomed feature gets an id**, 0 for those that had none (§5), because the decoder's absent id is 0, not `None`. MapLibre treats 0 as a real id, so feature-state keyed by id would treat every id-less overzoomed feature as the same feature. Nothing in the web style uses feature-state by id on these layers today (routes hover through `promoteId`), so it is harmless now. The goldens record `0`.
6. **The version only moves by the second.** `version()` uses `int(st_mtime)` (mt:93), but readers reopen on the float mtime (mt:105). Two rewrites of one archive within the same second keep the same version, so the in-memory cache, and every browser holding the immutable URL, keep the first rewrite's tile.
7. **Value types are not preserved through an overzoom** (§5): `float_value` becomes `double_value`, `sint_value`/`uint_value` become `int_value`. And because the encoder deduplicates values in a Python dict, `1` and `1.0` share an entry in a layer, so whichever comes first decides the type of both. Invisible to MapLibre, which reads all numbers alike, but a difference a byte-level comparison would see.
8. **Duplicate layer names inside one source tile are merged by an overzoom.** The decoder returns a dict, so only the last layer of a given name survives the cut, while the native path keeps both. No archive is known to do this.

---

## Comparing a Go server with the goldens

The format of `spec/merged-tiles/goldens.json` is in [its README](../spec/merged-tiles/README.md). In short:

- **Exact**: status; `Cache-Control`, `Content-Type` and `Content-Encoding`; the layer names, their order and their `version`/`extent`; the feature order within each layer; ids (with `null` meaning no id field); property keys and values.
- **Exact bytes**: `layer_sha256` for every `"how": "passthrough"` layer (§3).
- **Up to GEOS's arbitrary choices**, for `"how": "overzoom"` layers: a ring may start at any vertex, and the parts of a Multi- geometry may come in any order. A vertex the clip introduced may differ by one unit where a Go clipper rounds or interpolates differently. Ring orientation is not a free choice: it is fixed by §5.
- **By kind**: `property_types` for overzoomed layers. `int_value`/`sint_value`/`uint_value` are one kind, `float_value`/`double_value` another.
- `Vary: Origin` comes from the Python app's CORS middleware rather than from the join. Whether the Go server sends it is a choice to make when it is wired in behind Caddy.
- The plan's additions (strong ETags and 304s) are new behaviour. They do not conflict with any golden.

---

## Go server deviations

The Go server (`go-pmtiles/merged/`) gives the Python's answer everywhere above except where this section says otherwise, and §10's answer to the public lands. Each departure is on purpose and has a test of its own (named in brackets); `TestEveryGoldenTileIsAnsweredAsThePythonAnsweredIt` holds the rest to the goldens. All 36 golden cases match, 4 of them after the expected 409 of item 3.

1. **x or y outside `[0, 2^z)` is a 400**, with `Cache-Control: no-store`, before any archive is read. The Python's 500 (Suspected bugs, 1) and its aliasing of negative numbers onto other tiles (2) are both gone: no URL off the grid serves a tile. [`TestATileOffTheGridIsRefusedNotWrapped`]
2. **Strong ETags and 304s.** Every 200 carries `ETag`, the first 16 bytes of the SHA-256 of the gzipped body, hex, quoted. The gzip stream has no name or mtime, so the same archives always give the same bytes and two servers agree on the tag. `If-None-Match` is compared weakly (RFC 9110 §13.1.2): a listed tag with or without `W/`, or `*`, gets a 304 with the `ETag` and `Cache-Control` and no body. That matters for unversioned (`no-cache`) tiles, which the Python sends again in full on every revalidation. [`TestAnUnchangedTileIsAnsweredWithNotModified`]
3. **A non-empty `v` that is not the tile's current version is a 409** with `Cache-Control: no-store`, where the Python serves the current bytes cached for a year (Suspected bugs, 3). A missing or empty `v` is served with `no-cache`, as in the Python. A mismatched `v` first forces a re-stat of the archives, because the backend may have seen a replaced file before this server's once-a-second check: a client that learned the new version is never refused for being early. [`TestAStaleVersionIsRefusedRatherThanCached`, `TestANewVersionIsServedTheMomentTheBackendAnnouncesIt`]
   - The 409 is safe because nothing stores it, and MapLibre treats it as a failed tile, not an empty one. The web map takes a merged-tile 409 as a cue to re-read `/api/tiles/version` at once (at most one such check every few seconds), move the changed cells to their new URLs and retry the tiles that failed. A stale page shows a blank tile for about one round trip, never a wrong one kept for a year.
   - The current version comes from a `Versions` interface (`server/versions.go`), so the handler does not know where it comes from. [`TestTheVersionATileIsCheckedAgainstComesFromItsVersions`] The server runs `CellManifest`: the per-cell versions of [merged-tiles-versions.md](merged-tiles-versions.md), read from `tile-versions.json` (item 9). Without a usable manifest it is `ArchiveMtimes`, which is `version()` exactly, including CPython's rounding of `sec + nsec·1e-9` to a double. [`TestAnMtimeJustBelowASecondIsVersionedAsPythonRoundsIt`] The goldens' `v` is that version. Only the public-lands cases carry a manifest (§10), for its regions, and none of them a `v`, so every versioned case runs through this fallback.
4. **A line or polygon that only touches the clip box is dropped.** In the Python, GEOS turns it into a bare `Point` or `LineString`, which is then written into a line or polygon layer (Suspected bugs, 4). Here, a line with no length inside the box, or a polygon with no area there, is not in the child. That includes a line ending on the box's edge, and a polygon sharing only an edge or a vertex with it. No golden case depends on this. [`TestALineThatOnlyTouchesTheClipBoxIsDropped`, `TestAPolygonThatOnlyTouchesTheClipBoxIsDropped`]
5. **Lines are not noded.** GEOS splits a clipped line where it crosses itself and at every point where it touches the box boundary. The Go clipper (Liang–Barsky per segment) splits only where the line leaves the box, so a self-crossing line stays one part. The pixels drawn are the same. Only the number of parts of a `MultiLineString` differs, and no golden case has a self-crossing or boundary-grazing line.
6. **Polygons are clipped by a rectangle walk, not a GEOS overlay.** For valid input the result is the same ring set, up to start vertex and part order, as the goldens allow. Invalid input (self-intersecting rings), which GEOS can reject with a `TopologyException` and a 500, is clipped anyway, ring by ring.
7. **No `Vary: Origin`.** It came from the Python app's CORS middleware, not the join. Tiles are same-origin behind Caddy, and the wiring adds none: nothing varies by origin.
8. **Error bodies are plain text**: a non-integer z/x/y is a 422 as in FastAPI, but with a one-line text body rather than FastAPI's JSON. A corrupt or truncated archive, a malformed tile, or a bug in the cut gives a 500 for that tile alone (logged), as the Python's exception does. Directory reads are bounded (64 MB decompressed, entry count against size), so a hostile archive cannot exhaust memory.

9. **Per-cell versions, and no-cache while the manifest catches up.** The Python has one version for every tile. This server reads `tile-versions.json` and checks each tile against its z8 cell's entry, `default` for an unlisted cell, and `low` below z8. [`TestATileKeysOnItsZ8CellAndOneBelowZ8OnLow`, `TestACellTheManifestDoesNotListHasTheDefaultVersion`, `TestAStalePerCellVersionIsRefused`, `TestTheCurrentPerCellVersionIsServedImmutable`]
   - The manifest is part of the archive snapshot: stat'ed in the same once-a-second round, **before** the archives, and reread when its device, inode, mtime or size changes. It is read through one open descriptor, and the backend renames a whole file into place, so a read sees the old file or the new one, never part of either. Reading it first matters because the backend renames an archive and then rewrites the manifest. A manifest seen in a round was therefore written after any archive rename it describes, and the archive stats that follow see that rename. The other order could pair an old archive with the new manifest and serve old bytes under a new version. A stale `v` forces this round at once, as in item 3. [`TestTheManifestIsReadAgainAfterARename`]
   - A missing manifest, one that does not parse, one whose `schema` is not 1, or one with a malformed field (a bad cell key, no `default`) means `ArchiveMtimes`, the version the backend hands out then. A manifest read earlier is not kept once the file has gone, since the backend removes it when its versions may be stale. [`TestWithoutAUsableManifestTheArchiveMtimesAreTheVersion`]
   - The one exception is `publiclands` (§10): of any other shape, it means no packs, and the rest of the file is used. The strictness protects the versions, and the regions are not versions: read as none, they cost the bytes of a layer the style hides, while rejecting the file would refuse every per-cell `v` the backend hands out. [`TestAPackListOfAnotherShapeCountsAsNoPacks`]
   - **The window between the two renames.** Unless every archive the tile reads is the file the manifest's `archives` record names (inode, size and mtime in nanoseconds, from the stat the snapshot opened it with), the tile's current `v` is served with `Cache-Control: no-cache` rather than immutable, ETag and 304 included. In that window the manifest still names the old versions while the bytes are new. Cached for good, they would sit under a version that can be handed out again, for example a cell that returns to `default` when its only area is removed. A rename is always a new inode, so a renamed-in archive never matches. An archive the record does not list, or one it lists that is gone, is a mismatch; missing on both sides matches. The backend reads the record before it hashes anything, under the manifest lock, so the record never names a file newer than the versions describe. Only archives whose band starts at or below the tile's zoom count. Once the manifest records the new file, the same `v` is immutable again. Times are not compared because the archive time that would close the window is its ctime (its mtime can be well before its rename), and ctime also moves on `chown` and `chmod`: the backend's entrypoint chowns `/map-data` on every start, as a restore, a backup tool or an admin's `chmod` can, and under a time rule each sent every tile to no-cache until the manifest was next rewritten. A manifest without `archives`, from a backend older than the record, still gets that time rule (no-cache while an archive's later of ctime and mtime is at or after the manifest's mtime; a tie counts); the backend replaces such a file at its first start. [`TestAnArchiveRenamedInIsNoCacheUntilTheManifestRecordsIt`, `TestAChmodOrChownOfAnArchiveKeepsItsTilesImmutable`, `TestAnArchiveTheRecordDoesNotListIsNotSettled`, `TestAManifestWithoutAnArchiveRecordFallsBackToComparingTimes`]

### Caching and reloading

- Each archive is opened once. Its header and directories are cached in a shared LRU bounded in bytes (`-dir-cache-mb`, default 64).
- The archives are re-stat'ed at most once a second. One whose device, inode, mtime or size changed is reopened. Requests in flight keep the files they started with until they finish, so a replace never mixes two builds in one tile, and never reads a closed file. [`TestAnArchiveRewrittenUnderTheServerIsPickedUp`, `TestARequestKeepsTheArchivesItStartedWith`]
- Built tiles, and "none" results, are kept in an LRU bounded in bytes (`-tile-cache-mb`, default 256; 0 for none), keyed on z/x/y plus every archive's identity, plus the manifest's public-lands regions when it lists any (§10). A replace therefore makes every key new, as `version()` does for the Python's cache, and so does a change of the regions, which changes bytes. A manifest that only moves versions does not. [`TestAChangeOfTheListedRegionsIsNeverAnsweredFromTheOldTiles`]
- There is no global lock: tile builds run on every core. [`TestManyRequestsDuringReplacesNeitherRaceNorFail`, run with `-race`]

### How it is served

- **Image.** The binary, `tracks-merged`, is built in `go-pmtiles/Dockerfile` (a pinned `golang` stage, static, `-trimpath -ldflags="-s -w"`) and carried in the tiles image beside go-pmtiles, whose default command it does not change. It adds about 34 MB to that image and to the all-in-one.
- **Development** (`docker-compose.yml`): its own service, `tiles-merged`, from the same Dockerfile with the entrypoint replaced, on port 8081 (`127.0.0.1:8078` on the host), `/map-data` mounted read-only, health on `/healthz`. Not a second process in the go-pmtiles container, whose `reload-wrapper.sh` restarts everything under it on every region merge and would empty this server's caches for nothing: it re-stats the archives itself.
- **All-in-one** (`deploy/`): supervisor program `tiles-merged`, as `HOST_UID`, on `127.0.0.1:8081` (`tracks-run tiles-merged`).
- **Caddy** sends `/api/tiles/merged/*` to `{$TRACKS_MERGED:tiles-merged:8081}` with `/api/` replaced by `/`, so the server sees the path the backend served. Caddy sets no `Cache-Control` there: the server's own (immutable, `no-cache`, and `no-store` on 409s and errors) pass through untouched. `/api/tiles/version` still goes to the backend, which is what hands out the versions.
- The backend's Python route (`routes/tiles.py`, `merged_tiles.py`) has been removed. `map_store.merged_version()` keeps the version string `/api/tiles/version` serves as `merged`.
