#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# The Connect IQ simulator in a container, with a demo Navidrome to sync from.
#
#   sim/sim.sh up             build the image, make the demo library, start it all
#   sim/sim.sh build          a dev build of this checkout against the demo server
#   sim/sim.sh run [PRG]      restart the simulator and launch PRG (default: the build)
#   sim/sim.sh mode MODE      relaunch the app as the system would: playback,
#                             sync (the charger's sync), pconf or sconf
#   sim/sim.sh cancel         dismiss Garmin Connect sign-in dialogs (see below)
#   sim/sim.sh key KEY...     press watch buttons: Up Down Return Escape (xdotool names)
#   sim/sim.sh shot NAME      screenshot the watch to sim/work/shots/NAME.png
#   sim/sim.sh trace          the app's System.println output since the last run
#   sim/sim.sh down           remove the containers and network (work/ is kept)
#
# Why a container: the simulator wants an X display, GTK and an old webkit,
# and driving its menus means injecting input. On the host that took a KDE
# consent prompt for every session and put synthetic keypresses into whatever
# the person was typing. Inside, it has its own Xvfb and nothing on the host
# is installed or touched.
#
# Why a demo server: the watch app talks to Navidrome directly, and a
# simulator pointed at someone's real server records their account in its
# storage and their library in every screenshot. Everything here is invented:
# four albums of generated tones behind music.example.com, with a TLS
# certificate from a CA made on the spot and trusted only inside the
# simulator's container. The app insists on HTTPS, so the TLS is not optional.
#
# `build` compiles from a copy of watchapp/ without .dev.env, because
# build.sh lets .dev.env override the environment: built in place, a
# developer's own server would be baked into the demo build.
#
# The Garmin Connect sign-in dialog: the simulator raises it for every image
# request (album art). Always Cancel it (`cancel`), never sign in: the
# request then fails as a 401, which the app already handles, and no Garmin
# credentials ever enter the container.
#
# Screen positions below are for the simulator's window on a 1280x900
# display, as Xvfb is started in the Dockerfile; they move if that does.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
WORK="$HERE/work"
GARMIN="${CIQ_HOME:-$HOME/.Garmin/ConnectIQ}"
SDK="${CIQ_SDK:-$GARMIN/Sdks/connectiq-sdk-9.2.0}"
DEVICE="${SIM_DEVICE:-fenix6xpro}"
IMAGE=tracks-ciqsim:22.04
NAVIDROME=deluan/navidrome:0.65.0
NET=ciqsim-net

xdo() { docker exec -u sim -e DISPLAY=:99 ciqsim xdotool "$@"; }

up() {
    [ -x "$SDK/bin/simulator" ] || { echo "No SDK at $SDK (set CIQ_SDK)." >&2; exit 1; }
    [ -d "$GARMIN/Devices/$DEVICE" ] || { echo "No $DEVICE in $GARMIN/Devices: download it with the SDK Manager." >&2; exit 1; }
    docker build -q -t "$IMAGE" "$HERE" >/dev/null
    mkdir -p "$WORK/music/data" "$WORK/music/library" "$WORK/tls" "$WORK/shots"
    library
    tls
    down >/dev/null 2>&1 || true
    docker network create "$NET" >/dev/null
    docker run -d --name ciq-navidrome --network "$NET" --user "$(id -u):$(id -g)" \
        -v "$WORK/music/data:/data" -v "$WORK/music/library:/music:ro" \
        -e ND_SCANSCHEDULE=0 -e ND_ENABLEINSIGHTSCOLLECTOR=false \
        -e ND_ENABLEEXTERNALSERVICES=false -e ND_LASTFM_ENABLED=false \
        -e ND_LISTENBRAINZ_ENABLED=false -e ND_ENABLESHARING=false \
        "$NAVIDROME" >/dev/null
    docker run -d --name ciq-music --network "$NET" --network-alias music.example.com \
        -v "$WORK/tls:/tls:ro" -v "$WORK/Caddyfile:/etc/caddy/Caddyfile:ro" \
        caddy:2-alpine >/dev/null
    docker run -d --name ciqsim --network "$NET" \
        -v "$SDK:/sdk:ro" \
        -v "$GARMIN/Devices:/home/sim/.Garmin/ConnectIQ/Devices:ro" \
        -v "$GARMIN/Fonts:/home/sim/.Garmin/ConnectIQ/Fonts:ro" \
        -v "$WORK:/work" \
        -v "$WORK/tls/ca.crt:/usr/local/share/ca-certificates/tracks-demo.crt:ro" \
        "$IMAGE" >/dev/null
    docker exec -u root ciqsim update-ca-certificates --fresh >/dev/null 2>&1
    docker exec -i -u sim ciqsim python3 - < "$HERE/seed.py"
    echo "Up. Next: sim/sim.sh build && sim/sim.sh run"
}

# Four artists, one album each, four 40-second tracks of chords: enough for
# paging, playlists and Recently played to mean something, small enough to
# sync in seconds. FLAC, like a real library, so Navidrome transcodes.
library() {
    cat > "$WORK/music/gen-audio.sh" <<'SH'
set -e
command -v bc >/dev/null || apk add --no-cache bc >/dev/null 2>&1
album() { a="$1"; al="$2"; y="$3"; g="$4"; hz="$5"; shift 5
  mkdir -p "/music/$a/$al"; n=1
  for t in "$@"; do
    f1=$(echo "$hz * (1 + $n * 0.125)" | bc -l); f2=$(echo "$f1 * 1.5" | bc -l); f3=$(echo "$f1 * 1.25" | bc -l)
    out="/music/$a/$al/0$n - $t.flac"
    [ -f "$out" ] || ffmpeg -loglevel error -f lavfi -i "sine=f=$f1:d=40" -f lavfi -i "sine=f=$f2:d=40" -f lavfi -i "sine=f=$f3:d=40" \
      -filter_complex "[0][1][2]amix=inputs=3,volume=0.6,afade=t=in:d=2,afade=t=out:st=36:d=4,tremolo=f=$n:d=0.3" \
      -ar 44100 -metadata title="$t" -metadata artist="$a" -metadata album_artist="$a" -metadata album="$al" \
      -metadata track="$n/4" -metadata date="$y" -metadata genre="$g" "$out"
    n=$((n+1))
  done; }
album "Harbor Lights" "Low Tide" 2021 "Ambient" 196 "Breakwater" "Salt Air" "Lantern Row" "Ebb"
album "The Meridian Line" "Northbound" 2019 "Indie" 220 "Switchback" "Cold Front" "Mile Marker" "Last Light"
album "Sol Avenue" "Paper Kites" 2023 "Pop" 262 "Updraft" "Paper Kites" "Golden Hour" "String Theory"
album "Quiet Engine" "Telemetry" 2022 "Electronic" 247 "Cadence" "Split Time" "Threshold" "Negative Split"
SH
    # bc comes from apk, which needs root; the files are handed back after.
    docker run --rm -v "$WORK/music/library:/music" -v "$WORK/music/gen-audio.sh:/gen.sh:ro" \
        --entrypoint sh "$NAVIDROME" -c "sh /gen.sh && chown -R $(id -u):$(id -g) /music"
    cat > "$WORK/music/gen-art.sh" <<'SH'
set -e
art() { d="/music/$1/$2"; [ -f "$d/cover.jpg" ] && return 0
  convert -size 600x600 "gradient:$3-$4" -rotate 35 -gravity center -crop 600x600+0+0 +repage \
    -fill 'rgba(255,255,255,0.92)' -font DejaVu-Sans-Bold -pointsize 54 -annotate +0+150 "$2" \
    -fill 'rgba(255,255,255,0.7)' -font DejaVu-Sans -pointsize 30 -annotate +0+210 "$1" "$d/cover.jpg"; }
art "Harbor Lights" "Low Tide" "#0f4c75" "#3fc1c9"
art "The Meridian Line" "Northbound" "#2d3561" "#c05c7e"
art "Sol Avenue" "Paper Kites" "#f6b93b" "#e55039"
art "Quiet Engine" "Telemetry" "#1e272e" "#05c46b"
SH
    docker run --rm --user "$(id -u):$(id -g)" -v "$WORK/music/library:/music" \
        -v "$WORK/music/gen-art.sh:/gen.sh:ro" --entrypoint bash "$IMAGE" /gen.sh
}

tls() {
    if [ ! -f "$WORK/tls/server.crt" ]; then
        docker run --rm --user "$(id -u):$(id -g)" -v "$WORK/tls:/tls" -w /tls --entrypoint bash "$IMAGE" -c '
            openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj "/CN=Tracks demo CA" -keyout ca.key -out ca.crt 2>/dev/null
            openssl req -newkey rsa:2048 -nodes -subj "/CN=music.example.com" -keyout server.key -out server.csr 2>/dev/null
            printf "subjectAltName=DNS:music.example.com\nbasicConstraints=CA:FALSE\nextendedKeyUsage=serverAuth\n" > ext.cnf
            openssl x509 -req -in server.csr -CA ca.crt -CAkey ca.key -CAcreateserial -days 825 -extfile ext.cnf -out server.crt 2>/dev/null
            chmod 644 server.key'
    fi
    cat > "$WORK/Caddyfile" <<'CADDY'
{
	auto_https disable_redirects
}
music.example.com:443 {
	tls /tls/server.crt /tls/server.key
	reverse_proxy ciq-navidrome:4533
}
CADDY
}

build() {
    local src="$WORK/src"
    rm -rf "$src" && mkdir -p "$src"
    (cd "$HERE/.." && tar --exclude=.dev.env --exclude=build --exclude=sim -cf - .) | tar -xf - -C "$src"
    (cd "$src" && TRACKS_DEV_URL=https://music.example.com TRACKS_DEV_USER=demo \
        TRACKS_DEV_PASS=demo-password TRACKS_DEV_PLAYLISTS="${TRACKS_DEV_PLAYLISTS:-~recent}" \
        ./build.sh "$DEVICE" --dev 2>&1 | grep -E "ERROR|BUILD")
    cp "$src/build/TracksMusic-dev.prg" "$WORK/TracksMusic.prg"
    echo "Built $WORK/TracksMusic.prg"
}

# A fresh simulator every run: after an app crash it refuses the next launch
# until restarted, and a stale one is the commonest reason a run "does nothing".
run() {
    local prg="${1:-$WORK/TracksMusic.prg}"
    [ "$prg" = "$WORK/TracksMusic.prg" ] || cp "$prg" "$WORK/TracksMusic.prg"
    docker exec ciqsim pkill -f "[M]onkeyDoDeux" || true
    docker exec ciqsim pkill -x simulator || true
    sleep 2
    # A simulator killed mid-draw can leave Xvfb wedged; restart it if so.
    if ! docker exec -u sim ciqsim xdpyinfo -display :99 >/dev/null 2>&1; then
        docker restart ciqsim >/dev/null
        docker exec -u root ciqsim rm -f /tmp/.X99-lock /tmp/.X11-unix/X99
        docker exec -d -u sim ciqsim bash -c 'Xvfb :99 -screen 0 1280x900x24 -nolisten tcp >/tmp/xvfb.log 2>&1'
        sleep 2
        docker exec -u root ciqsim update-ca-certificates --fresh >/dev/null 2>&1
    fi
    docker exec -d -u sim ciqsim bash -c '/sdk/bin/simulator > /tmp/sim.log 2>&1'
    sleep 12
    docker exec -d -u sim ciqsim bash -c "cd /work && /sdk/bin/monkeydo /work/TracksMusic.prg $DEVICE > /work/trace.txt 2>&1"
    sleep 10
    trace
}

# monkeydo always launches an audio provider in playback mode; the other
# modes, the charger's sync among them, are only reachable from the
# simulator's Settings > Media Mode menu, which relaunches the app.
mode() {
    local y
    case "${1:-}" in
        playback) y=183 ;; sync) y=208 ;; pconf) y=233 ;; sconf) y=258 ;;
        *) echo "mode: playback | sync | pconf | sconf" >&2; exit 2 ;;
    esac
    xdo key Escape; sleep 0.3
    xdo mousemove 73 12 click 1; sleep 1.5
    xdo mousemove 108 183; sleep 1.5
    xdo mousemove 320 183; sleep 1
    xdo mousemove 380 183; sleep 0.5
    xdo mousemove 380 "$y" click 1; sleep 4
}

cancel() {
    for _ in 1 2 3 4 5 6; do xdo mousemove 270 375 click 1; sleep 2.5; done
}

key() {
    for k in "$@"; do xdo key "$k"; sleep 1.2; done
}

shot() {
    docker exec -u sim ciqsim bash -c "mkdir -p /work/shots && import -window root -crop 432x598+0+26 +repage '/work/shots/$1.png'"
    echo "$WORK/shots/$1.png"
}

trace() {
    cat "$WORK/trace.txt" 2>/dev/null || true
}

down() {
    docker rm -f ciqsim ciq-music ciq-navidrome >/dev/null 2>&1 || true
    docker network rm "$NET" >/dev/null 2>&1 || true
}

cmd="${1:-}"; shift || true
case "$cmd" in
    up|build|run|mode|cancel|key|shot|trace|down) "$cmd" "$@" ;;
    *) sed -n '5,17p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
