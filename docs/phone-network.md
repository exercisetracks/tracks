<!--
SPDX-FileCopyrightText: 2026 Hawk Fugagli
SPDX-License-Identifier: AGPL-3.0-or-later
-->

# What the phone connects to

The phone talks to its Tracks server. Anything else it reaches, the person
chose: there is no other host the app contacts on its own. This page is the
list, and `NetworkPolicyTest` (mobile/app/src/test/.../net) fails when code
opens a connection, or names a host, that this page does not account for.
Adding one is a decision: write it down here, with what it sends and when,
before adding it to the test.

| Reaches | For | Only when | Code |
|---|---|---|---|
| The Tracks server | Everything: sync, sign-in, map packs (tiles, terrain, search), routing data, the map style, AGPS, pace models, directions when the phone cannot route itself | Once one is linked | `TracksClient`, `Discovery`, MapLibre's client in `TracksApplication` |
| Open-Meteo | A forecast for a point tapped on the map, and the watch's forecast | Weather is on. It is **off until someone turns it on** (the server's column, the web's switch and `WeatherLocationSync.enabled` all read unset as off) | `OpenMeteo`, every call behind `AppContainer.weatherAllowed()` |
| The person's music server | Signing in, the playlists and songs to send to the watch, and the watch's own requests to it, proxied | One is connected in Music settings | `SubsonicClient`, `MusicServerDiscovery`, `WatchHttpProxy` (same scheme, host and port as the configured server, every redirect checked) |
| The local network | Finding a Tracks server or a music server whose address nobody knows: one `GET /capabilities` or Subsonic ping per address | Someone presses Search | `LanScan`, `MusicServerDiscovery` |

What that leaves out, on purpose:

- **No other map host.** The served style names only the server's own paths
  (`/api/tiles/…`, `/api/fonts/…`, `/api/sprite/…`), which the phone points
  at the server's address. `PackInterceptor` answers them from saved packs
  before they reach the network.
- **No update check of its own.** The server asks GitHub for the newest
  release (`GET /version`), so a phone on a LAN or VPN still hears of one.
  The release page opens in the browser only when tapped.
- **No analytics or crash reporting**, and no Android cloud backup
  (`allowBackup="false"`: the app holds a device secret that must not leave).
- **Nothing from the vendored Gadgetbridge code.** It opens no connections;
  the watch's HTTP requests go through `HttpHandler`, which answers or refuses
  them, and proxies only to the music server.
- **Links** (donations, weather apps, release pages, pairing help) open in the
  browser when someone taps them; the app does not fetch them.

What the operating system does on the app's behalf, such as its text-to-speech
engine or Android Auto's voice input, follows the phone's own settings and is
outside this list.

## The server builds; the phone reads

The same rule from the other side. Data the server can make, it makes, and the
phone downloads it ready to use and only reads it. It does not build
databases, indexes or caches of its own from what the server sends.

| Data | Built by the server as | Read on the phone by |
|---|---|---|
| Map, overlay, contours, public lands, places | PMTiles packs per map cell | `PackInterceptor` → MapLibre |
| Terrain and point elevation | The `dem` pack layer | MapLibre, and `OfflineDem` for heights |
| Offline search | A SQLite search pack per cell, plus a shared one (services/search_packs) | `OfflineSearch` |
| Routing | BRouter's own rd5 segments and profiles | `OfflineRouter` (BRouter, the engine the server runs) |

Two cases that look like exceptions are not. The person's own data, such as
activities, plans, fitness and the profile of a track drawn on the phone, is
the phone's to compute, because a phone with no server has to
([offline-first.md](offline-first.md)). Routing with no signal runs BRouter
on the phone, but over segments the server supplies, and the phone builds no
data of its own for it.
