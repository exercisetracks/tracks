<!--
SPDX-FileCopyrightText: 2026 Hawk Fugagli
SPDX-License-Identifier: AGPL-3.0-or-later
-->
# Configuration

Nothing needs setting. With Docker Compose, settings go in `.env`
([`.env.example`](https://raw.githubusercontent.com/exercisetracks/tracks/main/deploy/.env.example)
lists them): the port (`TRACKS_PORT`), where data and maps are kept
(`TRACKS_DATA`, `TRACKS_MAPS`) and the ones below. With `docker run`, pass
them as `-e NAME=value`.

| Variable | Description |
|---|---|
| `HOST_UID` / `HOST_GID` | Owner of the files Tracks writes, if you bind-mount folders (default `1000`). |
| `BEHIND_PROXY` | `true` when your own reverse proxy sits in front of Tracks (default `false`). See [HTTPS](install.md#put-it-behind-https). |
| `UPDATE_CHECK` | `false` stops the server asking GitHub for the newest release (default `true`). See [Updating](install.md#updating). |
| `PMTILES_SOURCE_URL` / `DEM_SOURCE_URL` | Where the basemap and terrain are downloaded from, to use a mirror. |
| `TRUSTED_PROXY_HOPS` | For more than one proxy in front: how many, counting Tracks' own web server. Overrides `BEHIND_PROXY`. |
| `UVICORN_WORKERS` / `CELERY_CONCURRENCY` | API worker processes and background task workers (default `2` each). Raise on bigger hardware. |
| `BROUTER_HEAP` | Memory for the routing engine (default `256M`). |
| `TRACKS_USB_SYNC=off` | Don't start the USB bridge even when `/dev/bus/usb` is passed in. |
| `JWT_SECRET`, `ENCRYPTION_KEY`, `SESSION_CACHE_KEY`, `POSTGRES_PASSWORD` | Generated on first start into `/data/secrets.env`. Set them yourself only if you manage secrets elsewhere; a value you pass always wins. |

`docker logs tracks` shows the output of every service. If you want to look
around inside, `docker exec tracks supervisorctl -c /etc/tracks/supervisord.conf status`
lists them.

## What runs inside

The released `exercisetracks/tracks` image
([deploy/Dockerfile](../deploy/Dockerfile)) runs these side by side under a
supervisor. Only the web server's port is published.

| Service | Role |
|---|---|
| `web` (Caddy) | The one entry point: serves the app, routes `/api/*` and map tiles. |
| `backend` | FastAPI: REST API, FIT parsing, plans, map data pipeline. |
| `worker` | Celery: background imports. |
| `db` | PostgreSQL 16. |
| `redis` | Session key cache (in memory only, by design). |
| `go-pmtiles` | Serves map tiles from PMTiles archives. |
| `tiles-merged` | Joins the web map's one vector tile per z/x/y from those archives (Go, `go-pmtiles/merged/`). |
| `brouter` | Trail-aware routing (BRouter, the same version the phone uses). |
| `garmin-sync` | USB bridge to a Garmin watch (opt-in). |

Map builds and the memory they need on a small server are described in
[server-memory.md](server-memory.md).
