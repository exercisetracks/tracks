<!--
SPDX-FileCopyrightText: 2026 Hawk Fugagli
SPDX-License-Identifier: AGPL-3.0-or-later
-->
# Installing and running Tracks

The [README](../README.md) has the short version. This is everything else:
storage, HTTPS, the Android app, connecting a watch, updating and backups.
Settings are in [configuration.md](configuration.md), and the security model
in [security.md](security.md).

- [Install the server](#install-the-server)
- [Put it behind HTTPS](#put-it-behind-https)
- [Install the Android app](#install-the-android-app)
- [Connect a Garmin watch](#connect-a-garmin-watch)
- [Updating](#updating)
- [Backups](#backups)

---

## Install the server

You need [Docker](https://docs.docker.com/engine/install/) on Linux, a NAS,
or any machine that runs it. Then start Tracks with one command:

```bash
docker run -d --name tracks --restart unless-stopped \
  -p 4080:80 \
  -v tracks-data:/data \
  -v tracks-maps:/map-data \
  exercisetracks/tracks:latest
```

Or with Docker Compose, using
[`compose.yaml`](https://raw.githubusercontent.com/exercisetracks/tracks/main/deploy/compose.yaml)
and, optionally,
[`.env.example`](https://raw.githubusercontent.com/exercisetracks/tracks/main/deploy/.env.example)
for settings:

1. Save `compose.yaml` in a folder of its own.
2. To change a setting (the port, or where data and maps are kept), save
   `.env.example` in the same folder **renamed to `.env`**, and edit the
   values in it. Every line is optional and shows its default; leave out the
   file entirely to run with the defaults.
3. Run `docker compose up -d` in that folder. After editing `.env` later,
   run it again to apply the change.

Open **http://localhost:4080** (or `http://<server-ip>:4080`) and create
your admin account. There's nothing to configure first. On its first start,
Tracks generates its own secrets and database, and keeps them in the
`tracks-data` volume.

> **Create the admin account before exposing the port.** Until one exists,
> Tracks has no credentials to check, so anyone who can reach it can claim it.

### Storage

- `tracks-data` holds your database and the original files from your watch.
  It stays small (megabytes per year).
- `tracks-maps` holds offline maps. **Allow at least 20 GB** if you turn maps
  on:
  - When you turn maps on (during setup, or later in Settings), Tracks
    downloads a global basemap (about 16 GB) and terrain overview (about
    3 GB). With maps off, nothing is downloaded. Maps are the server's, so
    only an admin turns them on, and every account uses them.
  - Detailed regions add more as an admin downloads them. Any account can
    save a region the server already has to a phone.

To keep maps on a bigger disk, use a folder instead of the volume, e.g.
`-v /mnt/storage/tracks-maps:/map-data` (`TRACKS_MAPS` in `.env`).

---

## Put it behind HTTPS

Tracks serves plain HTTP on one port and expects your reverse proxy to handle
TLS. Plain HTTP is fine inside your own network, and the Android app accepts
it there. Anything reachable from outside should be HTTPS. Some examples:

**Caddy**
```
tracks.example.com {
	reverse_proxy localhost:4080
}
```

**nginx**
```nginx
server {
    listen 443 ssl;
    server_name tracks.example.com;
    # ssl_certificate / ssl_certificate_key …
    client_max_body_size 200m;   # FIT and music uploads
    location / {
        proxy_pass http://127.0.0.1:4080;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
    }
}
```

With your own proxy in front, set `BEHIND_PROXY=true`. That lets
login rate limiting see real client addresses rather than your proxy's.

---

## Install the Android app

Download `tracks-<version>.apk` from the
[latest release](https://github.com/exercisetracks/tracks/releases/latest)
and open it on the phone. Android will ask you to allow installing from your
browser or file manager. The app needs Android 8.0 or newer.

- **Automatic updates:** add `https://github.com/exercisetracks/tracks` to
  [Obtainium](https://obtainium.imranr.dev), and it will offer each new
  release as it comes out.
- **Verify the download:** each release lists the APK's SHA-256, and every
  release is signed with the same key.
- **F-Droid and Google Play** are planned.
- **iPhone:** there's no iOS app yet.

On first launch, either sign in to your Tracks server or start without one.
A phone without a server keeps everything on the phone, encrypted. You can
connect it to a server later, and it will sync what it has.

The app is a complete Tracks of its own. It parses the watch's files on the
phone, using ports of the server's own parsers and metrics, so the
dashboard, training load and plan all work with no server at all. When a
server is reachable, the two sync field by field, and edits made on either
side while apart are merged rather than overwritten.

---

## Connect a Garmin watch

**Over Bluetooth, with the phone:** pair the watch from the app's Settings.
The app then takes over what Garmin Connect did, covering all of these:
- Activities, sleep, HRV and monitoring come off the watch.
- Workouts, the training calendar and courses go onto it.
- Notifications, weather and GPS assistance data go to it.

The app also installs **Tracks Music** on the watch for you. Point it at your
[Navidrome](https://www.navidrome.org) server in the app's Music settings, pick
playlists, and the watch keeps them current over its own Wi-Fi whenever it's
charging. See [watchapp/README.md](../watchapp/README.md) and
[music.md](music.md).

Development and hardware testing are on a **fenix 6X Pro**. The Bluetooth
layer is built on [Gadgetbridge](https://gadgetbridge.org)'s Garmin support,
so watches Gadgetbridge supports are likely to work, but only the fenix 6X Pro
has been verified. [garmin-ble-protocol.md](garmin-ble-protocol.md)
records what has been seen working on real hardware.

**Over USB, on the server:** plug the watch into the machine running Tracks,
and add these two options to your `docker run` (or uncomment them in
`compose.yaml`):

```bash
  --device-cgroup-rule='c 189:* rwm' -v /dev/bus/usb:/dev/bus/usb \
```

Tracks starts its USB bridge when it sees the bus, and pulls new files
whenever the watch is connected. It gets the USB bus's device nodes only, not
a privileged container. It also seals every file against your account's key
before handing it to the server.

**From the browser:** the web app's **Sync device over USB** button reads a
watch plugged into the computer you're browsing from, or takes `.fit` files
you pick by hand. See [browser-device-sync.md](browser-device-sync.md).

---

## Updating

With Docker Compose:

```bash
docker compose pull && docker compose up -d
```

With `docker run`, pull the new image, remove the old container, and run the
same command you started it with. Your data lives in the volumes, not in
the container.

```bash
docker pull exercisetracks/tracks:latest
docker rm -f tracks
docker run -d --name tracks …   # as above
```

Database upgrades run automatically when the new version starts. **Take a
backup first** (below). Downgrading is not supported, and Tracks will refuse
to start an older version on a database a newer one has upgraded.

`:latest` follows every release, including a 2.0, which may need you to read
its release notes first. To stay on 1.x, use the `:1` tag instead, or pin an
exact release
(`exercisetracks/tracks:1.1.0`) to update only when you change it. Tools like
[Watchtower](https://containrrr.dev/watchtower/) or
[Diun](https://crazymax.dev/diun/) can update or notify for you.

To update the Android app, install the newer APK over the old one, or let
Obtainium do it. Your data stays.

**Settings › Version**, on the web and on the phone, shows which version the
server, the app and each signed-in phone runs, and the newest release. When
the server is behind, admins also get a banner on the web with the commands
to update it. To learn of new releases, the server asks GitHub every few
hours. That request is anonymous and sends nothing about you. Set
`UPDATE_CHECK=false` in `.env` (or pass `-e UPDATE_CHECK=false` to
`docker run`) to turn it off.

---

## Backups

One command writes everything Tracks needs to come back into a single file.
That covers the database, the original watch files and the generated
secrets.

```bash
docker exec tracks tracks-backup > tracks-$(date +%F).tar.gz
```

It runs safely while Tracks is in use. Map data isn't included, since it
downloads again. **Keep the backup file private.** It contains the keys that
protect the database, so it's as sensitive as the install itself.

To restore, start a fresh install (same command, new volumes) and feed it
the file:

```bash
docker exec -i tracks tracks-restore < tracks-2026-10-01.tar.gz
```

Everyone signs in again afterwards. If the install already has accounts,
`tracks-restore` refuses unless you add `--replace`. On top of all this,
health data is sealed under a key derived from each user's password. That's
why the **recovery phrase** shown at account setup matters: keep it
somewhere safe.
