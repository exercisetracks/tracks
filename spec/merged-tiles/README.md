<!--
SPDX-FileCopyrightText: 2026 Hawk Fugagli
SPDX-License-Identifier: AGPL-3.0-or-later
-->

# `spec/merged-tiles/`: golden merged vector tiles

The web map's one vector tile per z/x/y (`/api/tiles/merged/…`) is joined by
the Go tile server in `go-pmtiles/merged/` (the `tiles-merged` service). It
replaced a join in the backend's Python (`app.services.merged_tiles`), which
has been removed. These are the answers the Go server must give. The rules
behind them are in [docs/merged-tiles-spec.md](../../docs/merged-tiles-spec.md).

They were first captured from that Python's route before it went. Since the
public-lands packs (spec §10) they come from the reference join that
`make_fixtures.py` carries: the Python as it stood at commit `12f5e8d`, the
last with it, plus the rules added since, each marked where it is made.
Carried over, it gives the captured goldens back byte for byte from the
archives and requests of that capture, so every case the old rules cover is
still the Python's answer; the new cases are answered by Python written
apart from the Go server, so a rule the Go gets wrong still shows as a
difference.

| File | What it is |
|---|---|
| `archives/*.pmtiles` | Seven tiny synthetic archives, with the real archives' names and zoom bands, at Null Island. Made up feature by feature in `make_fixtures.py`, **never** cut from `/map-data`, whose downloaded areas show where the maintainer lives. |
| `goldens.json` | What the join answered for each request in `make_fixtures.CASES`, decoded. |
| `make_fixtures.py` | Builds the archives, asks the reference join, writes both. |

## Regenerating

From the repository root, with the development stack up:

```bash
docker exec -i backend python3 - < spec/merged-tiles/make_fixtures.py \
    | tar -x -C spec/merged-tiles
```

It runs inside the backend container for its libraries (mapbox-vector-tile,
shapely and pmtiles, at the versions the spec names, which decide how the
reference join cuts a tile), not for the backend itself, which it no longer
imports. `/spec` is mounted read-only there, so it writes a tar to stdout
instead of writing files. The archives come out byte for byte the same every
time, and so do the goldens.

A change to the join's rules is a change to the Go server and to the
reference join together, with a case here for it. Read the diff of
`goldens.json` before committing it: a case that changes and was not meant
to is the reference join departing from the Python.

The check is the Go server's golden test (`go-pmtiles/merged/server`,
`golden_test.go`): `cd go-pmtiles/merged && go test ./...` serves every case
here over the committed archives and compares the answer with the golden.
The backend's own test of the Python against these goldens went with the
Python.

## `goldens.json`

```
{ "cases": [ {
    "name":    what the case exercises,
    "request": { "z", "x", "y", "v" (null: no v at all), "path",
                 "manifest": the tile-versions.json beside the archives for
                             this case; absent when there is none },
    "status":  200 or 204,
    "headers": response headers, lower-case, without content-length,
    "body_sha256": SHA-256 of the UNgzipped body (200 only),
    "layers": [ {                       (200 only, in wire order)
        "name", "version", "extent",
        "layer_sha256": SHA-256 of the layer's bytes on the wire,
        "how":     "passthrough" (a source layer, renamed) or "overzoom" (cut and re-encoded),
        "archive": the archive a passthrough layer came from, else null,
        "features": [ {
            "id":       integer, or null when the feature has no id field,
            "type":     "Point" | "LineString" | "Polygon",
            "geometry": tile coordinates, y down —
                        Point: [[x, y], …]  (one per MoveTo point)
                        LineString: [[[x, y], …], …]  (one list per line)
                        Polygon: [[[x, y], …], …]  (one list per ring, as stored:
                                  no repeated closing point; exterior/interior by winding)
            "properties":     { key: value },
            "property_types": { key: the protobuf Value field it was stored in }
        } ] } ] } ] }
```

`how` is found by looking for the layer's bytes in the archives' own z/x/y tile,
not from the join's rules, so it cannot repeat a mistake in them.

## Comparing

Compare feature by feature, not bytes: see "Comparing a Go server with the
goldens" at the end of the spec. Briefly: layer order, names, ids and
properties are exact. Passthrough layers must match `layer_sha256`. Overzoomed
geometry is compared up to ring start vertex and part order, with one unit of
slack on vertices the clip introduced. Overzoomed property types are compared
by kind (integer or float).
