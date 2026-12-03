<!--
SPDX-FileCopyrightText: 2026 Hawk Fugagli
SPDX-License-Identifier: AGPL-3.0-or-later
-->
# Building from source

```bash
git clone https://github.com/exercisetracks/tracks.git
cd tracks
cp .env.example .env      # then fill in the secrets, as its comments say
docker compose up -d --build
```

The root `docker-compose.yml` runs in **developer mode**: source is
bind-mounted live, Vite serves the frontend with hot reload, and debug ports
are published on `127.0.0.1` only. It is for working on Tracks, not for
running it: to run your own build, build the images the way
[scripts/release.sh](../scripts/release.sh) does, with `REGISTRY` set to a name
of your own, and point [deploy/compose.yaml](../deploy/compose.yaml) at the
result.

**[AGENTS.md](../AGENTS.md) is the guide to working on Tracks**: how the five
codebases fit together, running the test suites, conventions, and releasing.
The Android app builds with Gradle; [mobile/README.md](../mobile/README.md)
has the details.

Development runs each service in its own container. The released
`exercisetracks/tracks` image ([deploy/Dockerfile](../deploy/Dockerfile)) is
assembled from those same images, with a supervisor running them side by
side ([the services](configuration.md#what-runs-inside)).

```
backend/        FastAPI app
frontend/       React + Vite web app (MapLibre)
mobile/         Android app; core/ is Kotlin Multiplatform, ready for iOS
watchapp/       Tracks Music, the Connect IQ watch app
garmin-sync/    USB/MTP bridge
caddy/          Entry point config, and the tracks-web image
deploy/         The all-in-one image and compose.yaml that installs run
spec/           Fixtures shared by the backend and frontend test suites
docs/           Design notes and reverse-engineered protocol references
```
