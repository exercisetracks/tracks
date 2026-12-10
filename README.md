<!--
SPDX-FileCopyrightText: 2026 Hawk Fugagli
SPDX-License-Identifier: AGPL-3.0-or-later
-->
# Tracks

**Your training, health and maps, private, on your own server.**

Tracks takes your activities, sleep and health data straight off your Garmin
watch. It analyses your training, builds a plan that adapts as you go, and
shows everything on maps you host yourself. Nothing goes to Garmin or anyone
else. It is for you or your household, on a home server, a NAS or any Linux
box.

**The Android app needs no server at all.** On its own it does everything
except maps: it syncs your watch, analyses your training, builds your plan
and race plans, and sends workouts and courses to the watch. Add a server
whenever you like for maps, the web app and a second copy of your data.

[![Release](https://img.shields.io/github/v/release/exercisetracks/tracks)](https://github.com/exercisetracks/tracks/releases/latest)
[![Docker pulls](https://img.shields.io/docker/pulls/exercisetracks/tracks)](https://hub.docker.com/r/exercisetracks/tracks)
[![License: AGPL v3](https://img.shields.io/badge/license-AGPL--3.0--or--later-blue)](LICENSE.md)

<p>
  <img src="docs/images/dashboard.webp" width="72%" alt="The dashboard on the web: totals, upcoming workouts, readiness and VO2max, and training load">
  <img src="docs/images/dashboard-phone.webp" width="24%" alt="The same dashboard on the phone">
</p>

## Get started

**1. Run the server.** You need [Docker](https://docs.docker.com/engine/install/).

```bash
docker run -d --name tracks --restart unless-stopped \
  -p 4080:80 -v tracks-data:/data -v tracks-maps:/map-data \
  exercisetracks/tracks:latest
```

Open **http://localhost:4080** and create your admin account. Do this before
anyone else can reach the port: until an account exists, whoever opens the
page first can claim it. Docker Compose users can save
[`compose.yaml`](https://raw.githubusercontent.com/exercisetracks/tracks/main/deploy/compose.yaml)
in a folder and run `docker compose up -d`. Settings are optional, in
[`.env.example`](https://raw.githubusercontent.com/exercisetracks/tracks/main/deploy/.env.example).

**2. Install the Android app.** Download `tracks-<version>.apk` from the
[latest release](https://github.com/exercisetracks/tracks/releases/latest) and
open it on your phone (Android 8.0 or newer). Add
`https://github.com/exercisetracks/tracks` to
[Obtainium](https://obtainium.imranr.dev) to get each update automatically.
Sign in to your server, or choose *Use on this phone* and run without one:
everything but maps works, your data stays on the phone (back it up to an
encrypted file from Settings), and a server added later merges with it.

**3. Pair your watch** in the app's Settings. The app takes over from Garmin
Connect: activities, sleep and health come off the watch; workouts, your
training calendar and courses go onto it.

[docs/install.md](docs/install.md) covers the rest: storage, HTTPS, connecting
a watch by USB, updating, and backups.

## A look around

**Fitness, fatigue and form.** Every activity gets a training load: the
watch's own where it records one, otherwise worked out from power or heart
rate against your thresholds, or from sport, distance and climb when there
is neither. Fitness is your load averaged over six weeks, fatigue over one,
and form is the difference: whether you are fresh, building well or
overdoing it. See it for all your sports at once or one at a time. Your
training plan sizes each week from the same numbers.

<img src="docs/images/fitness.webp" width="72%" alt="The fitness chart: fitness and fatigue over four months above a form line coloured by zone">

**A heat map of everywhere you train**, coloured by how often you go there,
your pace, your heart rate or the gradient, for any sport and any period.

<img src="docs/images/heatmap.webp" width="72%" alt="The training heat map: every route glowing over the map, brighter where it is used most">

**Every activity**, with heart rate, pace, power and the route on your own
maps.

<p>
  <img src="docs/images/activity.webp" width="72%" alt="An activity on the web: summary, heart rate, pace and cadence charts, and the route coloured by heart rate">
  <img src="docs/images/activity-phone.webp" width="24%" alt="The same activity on the phone">
</p>

**A training plan built from your own history.** Pick a goal, a race or just
getting fitter, and Tracks lays out a periodized plan for running, cycling,
triathlon, skiing, hiking, swimming and more. It rebuilds itself as you train
and sends each workout to the watch.

<p>
  <img src="docs/images/training.webp" width="72%" alt="The training page: the active goal, intensity, training phase and the plan's calendar">
  <img src="docs/images/training-phone.webp" width="24%" alt="The training plan on the phone">
</p>

**Race plans**: a predicted finish from your fitness, a pacing strategy for
the course's hills, race-day weather, and fuelling.

<p>
  <img src="docs/images/race-plan.webp" width="72%" alt="A half-marathon race plan with predicted finish, split strategy and the course map">
  <img src="docs/images/race-plan-phone.webp" width="24%" alt="The race plan on the phone">
</p>

**Maps you host yourself**, with terrain, contours, trails and public land.
Draw and organise routes, send them to the watch, and download areas to the
phone for use offline.

<p>
  <img src="docs/images/tracks.webp" width="72%" alt="The map with a saved route, its height profile, and the library of tracks and places">
  <img src="docs/images/tracks-phone.webp" width="24%" alt="The same tracks on the phone's map">
</p>

**Directions for driving, cycling, mountain biking, hiking and overlanding.**
Times come from your own pace. Plan a route on the web, send it to your phone
in one click, and follow it there turn by turn.

<img src="docs/images/directions.webp" width="72%" alt="Hiking directions between two points, with the expected time, the height profile and the turns">

**Health and strength**: sleep, HRV, resting heart rate, stress and body
battery; a body map of the muscles each strength session works; guided
stretching.

<p>
  <img src="docs/images/health.webp" width="49%" alt="The health page: activity, body and vitals gauges, and sleep">
  <img src="docs/images/strength.webp" width="49%" alt="Strength: a front and back body map beside the exercise library">
</p>

**Light and dark**, on the web and the phone: follow your system's setting or
pick one, with an accent colour of your choice.

<p>
  <img src="docs/images/dark.webp" width="72%" alt="The dashboard on the web in dark mode">
  <img src="docs/images/dark-phone.webp" width="24%" alt="Fitness, form and weekly volume on the phone in dark mode">
</p>

**Tracks Music** on the watch: playlists, liked songs and your play
history from your own [Navidrome](https://www.navidrome.org) server, fetched
over the watch's Wi-Fi while it charges, for runs without the phone
([more](docs/music.md)).

<img src="docs/images/watch-music.webp" width="48%" alt="Tracks Music on the watch: the Play menu with Get music synced a minute ago, and the download list with Recently played ticked and six songs on the watch">

Also included:
- **Optional AI coaching** through Ollama, Anthropic or OpenAI.
- **Several accounts** in one household, each sealed under its own key.

## Watches

Development and testing are on a **fenix 6X Pro**. The Bluetooth layer builds
on [Gadgetbridge](https://gadgetbridge.org)'s Garmin support, so other Garmin
watches that Gadgetbridge supports will probably work, but only the fenix 6X
Pro has been verified.
A watch can also sync over USB, either on the server or from the browser
([details](docs/install.md#connect-a-garmin-watch)).

## Updating

```bash
docker compose pull && docker compose up -d
```

If you used `docker run`: pull the image, remove the container, and run the
same command again. Your data stays in the volumes. Take a backup first
(`docker exec tracks tracks-backup > tracks-$(date +%F).tar.gz`).
[docs/install.md](docs/install.md#updating) explains version tags and
downgrades. For the phone, install the newer APK over the old one, or let
Obtainium do it.

## More

- [Installing and running](docs/install.md): HTTPS, storage, USB sync,
  updating, backups.
- [Configuration](docs/configuration.md): every setting, and what runs
  inside the container.
- [Security](docs/security.md): what Tracks protects, and how. Tracks is built
  for a household behind your own HTTPS proxy, not as a public service.
  Report vulnerabilities through
  [GitHub's private reporting](https://github.com/exercisetracks/tracks/security/advisories/new).
- [Building from source](docs/building.md), and [AGENTS.md](AGENTS.md) for
  working on Tracks.

## License

Copyright © 2026 Hawk Fugagli

Tracks is free software under the
[GNU Affero General Public License v3.0 or later](LICENSE.md). You may use,
self-host, study, modify and redistribute it, commercially or not, as long as
derivative works carry the same license. Because it's the *Affero* GPL, that
extends across the network: if you run a modified Tracks that other people
use, you must offer them your modified source.

The Android app's Garmin support builds on
[Gadgetbridge](https://gadgetbridge.org). See [NOTICE](NOTICE) for
third-party attribution. Map data © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors.
Garmin and other product names are trademarks of their owners; Tracks is not
affiliated with or endorsed by them.
