<!--
SPDX-FileCopyrightText: 2026 Hawk Fugagli
SPDX-License-Identifier: AGPL-3.0-or-later
-->
# Security

Tracks is built for a household, not as a public service. It supports
several accounts, each with its own data sealed under its own key, but it is
meant to run on your network behind your own HTTPS reverse proxy
([how](install.md#put-it-behind-https)).

- **Finish setup before exposing the port.** Until an admin account exists,
  Tracks runs in *open mode*: it answers every request, because that is what
  lets you create the account in the first place.
- **Health data is sealed per user**, under a key derived from that user's
  password; the server holds only ciphertext while they're signed out. Files
  from the watch are sealed against the account's public key before they
  leave the phone or the USB container.
- Passwords are hashed with **bcrypt**. AI API keys and the music-server
  password are encrypted at rest with **Fernet**.
- Login and device unlock share brute-force rate limiting. Refresh tokens
  rotate on every use, and replaying one revokes the whole chain.
- The web container sets **CSP, `X-Content-Type-Options`,
  `X-Frame-Options`, `Referrer-Policy` and `Permissions-Policy`** on every
  response.
- **Only one port is published.** The database, session cache, tile servers
  and route planner listen on the container's loopback only. Every service
  except PostgreSQL runs as an unprivileged user, and nothing mounts the
  Docker socket. The opt-in USB bridge gets `/dev/bus/usb` only, not a
  privileged container.
- **The map needs a sign-in too.** Tiles, map labels, map icons and the map
  style are served only to a signed-in account. The tiles are public map
  data, but which areas a server holds tells anyone who can reach it roughly
  where its people live and train.
- **Only an admin changes the server's maps.** Turning maps on, adding a new
  area and the server-wide rebuilds (contours, place names, the street
  index) each download or build gigabytes for every account, so they are an
  admin's to start. Every account can use the maps, search them and save
  areas the server already has to a phone.
- **Nothing advertises the server.** The API's browsable docs and schema
  (`/api/docs`, `/api/redoc`, `/api/openapi.json`) are turned off, and
  `robots.txt` and an `X-Robots-Tag` header on every response ask search
  engines to keep every page out of their index.
- **The web server and tile server are built from source** with a current Go
  release, and a module they use is updated when a security advisory names
  it. The reasoning for each pin is in `caddy/server/go.mod` and
  `go-pmtiles/merged/go.mod`.
- **Secrets are generated per install** on first start, so no two installs
  share one, and none uses a value published here.
- **Run it behind HTTPS.** Tracks' own web server speaks plain HTTP and
  expects your proxy to terminate TLS.
- **Backups hold the keys.** A `tracks-backup` file contains the secrets that
  protect the database, so keep it as private as the install itself
  ([backups](install.md#backups)).

The trade-offs behind these are documented at the code that makes them.

To report a vulnerability, please use
[GitHub's private reporting](https://github.com/exercisetracks/tracks/security/advisories/new)
rather than a public issue (see [SECURITY.md](../.github/SECURITY.md)).
