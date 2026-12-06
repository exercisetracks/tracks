# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later

# ── tippecanoe build stage ───────────────────────────────────────────────────
# Build tippecanoe + tile-join from source (no reliable apt package). These
# replace the old pure-Python MVT tiler: one tippecanoe run produces the whole
# multi-layer region overlay.pmtiles, and tile-join stitches per-region overlays
# into master_overlay.pmtiles. Only the two binaries are copied into the runtime
# image (the build toolchain is discarded).
FROM debian:trixie-slim AS tippecanoe
ENV DEBIAN_FRONTEND=noninteractive
ARG TIPPECANOE_REF=2.79.0
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       git build-essential libsqlite3-dev zlib1g-dev ca-certificates \
    && git clone --depth 1 --branch "${TIPPECANOE_REF}" https://github.com/felt/tippecanoe /tmp/tippecanoe \
    && make -C /tmp/tippecanoe -j"$(nproc)" \
    && make -C /tmp/tippecanoe install \
    && strip /usr/local/bin/tippecanoe /usr/local/bin/tile-join \
    && rm -rf /tmp/tippecanoe /var/lib/apt/lists/*

# ── go-pmtiles build stage ───────────────────────────────────────────────────
# go-pmtiles' CLI: `pmtiles extract` when a region is downloaded, and in the
# all-in-one image the tile server too (deploy/Dockerfile links it). Built from
# source at the release go-pmtiles/go.mod names, with the dependencies it lists
# — a copy of the tiles image's list, which says why the release binary is
# not used. Static and stripped, so it runs on the Debian runtime below as it
# is, and on whichever machine the image is built for (arm64 included).
FROM golang:1.27.4-alpine3.24 AS pmtiles
ENV CGO_ENABLED=0 GOTOOLCHAIN=local
WORKDIR /src
COPY go-pmtiles/go.mod go-pmtiles/go.sum ./
RUN v="$(go list -m -f '{{.Version}}' github.com/protomaps/go-pmtiles)" \
    && go build -trimpath -ldflags="-s -w -X main.version=${v#v}" -o /out/pmtiles \
       github.com/protomaps/go-pmtiles

# ── ffmpeg build stage ───────────────────────────────────────────────────────
# app.services.music_transcode needs ffprobe and an mp3 encoder, nothing more.
# Debian's ffmpeg package brings the whole of FFmpeg's dependency tree with it
# — LLVM and Mesa for GPU filters, a speech synthesiser, every video codec —
# which was over 300 MB of a 1.5 GB image, for transcoding music.
#
# So it is built here from the release tarball (signature-verified when the
# checksum was pinned) with every decoder and demuxer — an upload can be in
# any format, and they are plain C costing a few MB — but the only encoder that
# ships is libmp3lame. flac, png, the mp3/flac/image2 muxers and the lavfi
# source are the exceptions: tests/test_services/test_music_transcode.py
# generates its inputs with them, which is what lets that suite run against
# this exact build rather than a different ffmpeg.
#
# Same base as the runtime image, so the libmp3lame it links against is the
# one the runtime installs.
FROM python:3.14-slim AS ffmpeg
ARG FFMPEG_VERSION=9.1
ARG FFMPEG_SHA256=1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       build-essential nasm pkg-config curl ca-certificates xz-utils libmp3lame-dev zlib1g-dev \
    && curl -fsSL -o /tmp/ffmpeg.tar.xz "https://ffmpeg.org/releases/ffmpeg-${FFMPEG_VERSION}.tar.xz" \
    && echo "${FFMPEG_SHA256}  /tmp/ffmpeg.tar.xz" | sha256sum -c - \
    && mkdir /tmp/ffmpeg && tar -xJf /tmp/ffmpeg.tar.xz -C /tmp/ffmpeg --strip-components=1 \
    && cd /tmp/ffmpeg \
    && ./configure --prefix=/opt/ffmpeg \
       --enable-shared --disable-static --disable-debug --disable-doc --disable-ffplay \
       --disable-autodetect --enable-zlib --enable-libmp3lame \
       --disable-network --disable-hwaccels \
       --disable-devices --enable-indev=lavfi \
       --disable-encoders --enable-encoder=libmp3lame,flac,png \
       --disable-muxers --enable-muxer=mp3,flac,image2 \
       --disable-protocols --enable-protocol=file,pipe \
    && make -j"$(nproc)" && make install \
    && strip /opt/ffmpeg/bin/* /opt/ffmpeg/lib/*.so.* \
    && rm -rf /opt/ffmpeg/include /opt/ffmpeg/lib/pkgconfig /opt/ffmpeg/share

# ── runtime image ─────────────────────────────────────────────────────────────
FROM python:3.14-slim

ENV DEBIAN_FRONTEND=noninteractive

WORKDIR /app

# libsqlite3-0 + zlib1g are tippecanoe/tile-join runtime deps; libmp3lame0 is
# the slim ffmpeg's (see its stage above). osmium-tool cuts OSM extracts.
# gosu lets entrypoint.sh do root-only setup (chown) then run the app as HOST_UID.
# No libwebp: the DEM tiles are decoded by Pillow, whose wheel bundles its own.
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates libmp3lame0 osmium-tool libsqlite3-0 zlib1g gosu \
    && rm -rf /var/lib/apt/lists/*

COPY --from=tippecanoe /usr/local/bin/tippecanoe /usr/local/bin/tile-join /usr/local/bin/
COPY --from=pmtiles /out/pmtiles /usr/local/bin/pmtiles
COPY --from=ffmpeg /opt/ffmpeg /opt/ffmpeg
ENV PATH="/opt/ffmpeg/bin:${PATH}"
RUN echo /opt/ffmpeg/lib > /etc/ld.so.conf.d/ffmpeg.conf && ldconfig

COPY requirements.txt requirements-dev.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Test dependencies, controlled by a build arg. On by default because this
# image is what `docker compose` builds for development, and the test suite
# runs inside it — without them, `docker exec backend pytest` fails until
# somebody pip-installs into the running container by hand, and that repair
# evaporates the next time the container is recreated.
#
# Build with --build-arg INSTALL_DEV_DEPS=false for a production image.
ARG INSTALL_DEV_DEPS=true
RUN if [ "$INSTALL_DEV_DEPS" = "true" ]; then \
      pip install --no-cache-dir -r requirements-dev.txt; \
    fi

COPY . .

RUN chmod +x entrypoint.sh
ENTRYPOINT ["./entrypoint.sh"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
