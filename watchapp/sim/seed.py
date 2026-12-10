# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Give the demo Navidrome an account, playlists, stars and a play history.

Run inside the simulator container (which trusts the demo CA), after the
library has been generated. Safe to run again: the account and playlists are
only created once. Every name here is invented; the songs are generated tones.

The play history matters: the watch's "Recently played" is Navidrome's own
list of what this account played, so without scrobbles it is empty and a sync
of it proves nothing.
"""
import json
import time
import urllib.parse
import urllib.request

BASE = "https://music.example.com"
USER, PASSWORD = "demo", "demo-password"


def native(path, data):
    r = urllib.request.Request(BASE + path, data=json.dumps(data).encode(),
                               headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=30) as f:
        return json.loads(f.read() or b"null")


def sub(view, **kw):
    q = [("u", USER), ("p", PASSWORD), ("v", "1.16.1"), ("c", "seed"), ("f", "json")]
    q += [(k, x) for k, v in kw.items() for x in (v if isinstance(v, list) else [v])]
    url = BASE + "/rest/" + view + "?" + urllib.parse.urlencode(q)
    return json.loads(urllib.request.urlopen(url, timeout=60).read())["subsonic-response"]


for _ in range(30):
    try:
        urllib.request.urlopen(BASE + "/app/", timeout=5)
        break
    except Exception:
        time.sleep(2)

try:
    native("/auth/createAdmin", {"username": USER, "password": PASSWORD})
    print("account created")
except Exception:
    print("account exists")

sub("startScan.view", fullScan="true")
for _ in range(60):
    s = sub("getScanStatus.view")["scanStatus"]
    if not s.get("scanning") and s.get("count", 0) > 0:
        break
    time.sleep(2)

songs = sub("search3.view", query="", songCount=100, albumCount=0, artistCount=0)["searchResult3"]["song"]
by = {s["title"]: s["id"] for s in songs}
existing = {p["name"] for p in sub("getPlaylists.view")["playlists"].get("playlist", [])}
for name, titles in [
    ("Morning Run", ["Updraft", "Switchback", "Cadence", "Golden Hour", "Split Time"]),
    ("Long Ride", ["Cold Front", "Mile Marker", "Threshold", "Negative Split", "Salt Air", "String Theory"]),
    ("Recovery", ["Breakwater", "Lantern Row", "Ebb", "Last Light"]),
]:
    if name not in existing:
        sub("createPlaylist.view", name=name, songId=[by[t] for t in titles])
for t in ["Golden Hour", "Cadence", "Last Light", "Ebb", "Paper Kites"]:
    sub("star.view", id=by[t])
now = int(time.time() * 1000)
for i, t in enumerate(["Negative Split", "Updraft", "Salt Air", "Mile Marker", "Golden Hour", "Threshold"]):
    sub("scrobble.view", id=by[t], submission="true", time=str(now - i * 600000))

print("songs:", len(songs))
print("playlists:", [(p["name"], p["songCount"]) for p in sub("getPlaylists.view")["playlists"]["playlist"]])
print("starred:", len(sub("getStarred2.view")["starred2"].get("song", [])))
