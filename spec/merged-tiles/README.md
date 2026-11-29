<!--
SPDX-FileCopyrightText: 2026 Hawk Fugagli
SPDX-License-Identifier: AGPL-3.0-or-later
-->

# `spec/merged-tiles/`: golden merged vector tiles

The web map's one vector tile per z/x/y (`/api/tiles/merged/…`) is joined by
the Go tile server in `go-pmtiles/merged/` (the `tiles-merged` service). It
replaced a join in the backend's Python (`app.services.merged_tiles`), which
has been removed. These are the answers the Go server must give, captured
from that Python before it went. The rules behind them are in
[docs/merged-tiles-spec.md](../../docs/merged-tiles-spec.md).

The files here are frozen: they record what the Python did, and nothing
running today can produce them again.

| File | What it is |
|---|---|
| `archives/*.pmtiles` | Six tiny synthetic archives, with the real archives' names and zoom bands, at Null Island. Made up feature by feature in `make_fixtures.py`, **never** cut from `/map-data`, whose downloaded areas show where the maintainer lives. |
| `goldens.json` | What the real route returned for each request in `make_fixtures.CASES`, decoded. |
| `make_fixtures.py` | Builds the archives, asks the route, writes both. |

## Regenerating

The generator asks the Python join's route, and that join is gone, so it no
longer runs against the current tree. Commit `12f5e8d` is the last with the
join in it. To run the generator again, put the two files it needs back from
there, from the repository root with the development stack up:

```bash
git checkout 12f5e8d -- backend/app/services/merged_tiles.py backend/app/routes/tiles.py
docker exec -i backend python3 - < spec/merged-tiles/make_fixtures.py \
    | tar -x -C spec/merged-tiles
git checkout HEAD -- backend/app/routes/tiles.py
git rm -qf backend/app/services/merged_tiles.py
```

It runs inside the backend container because it imports the backend.
`/spec` is mounted read-only there, so it writes a tar to stdout instead of
writing files. The archives come out byte for byte the same every time.

There is little reason to: a change to the join's rules is now a change to
the Go server, and goldens regenerated from the old Python would describe
the old rules, not the new ones.

The check is the Go server's golden test (`go-pmtiles/merged/server`,
`golden_test.go`): `cd go-pmtiles/merged && go test ./...` serves every case
here over the committed archives and compares the answer with the golden.
The backend's own test of the Python against these goldens went with the
Python.

## `goldens.json`

```
{ "cases": [ {
    "name":    what the case exercises,
    "request": { "z", "x", "y", "v" (null: no v at all), "path" },
    "status":  200 or 204,
    "headers": response headers, lower-case (content-length only on non-200s),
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
