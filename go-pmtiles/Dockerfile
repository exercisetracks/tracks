# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# go-pmtiles + in-container reload watcher, and the merged-tile server.
#
# The upstream image is distroless (single /go-pmtiles binary, no shell), so the
# binary is copied onto an alpine base where reload-wrapper.sh can supervise it:
# the wrapper restarts the serve process whenever region_merger.py writes
# /map-data/.reload-trigger. See reload-wrapper.sh for why this exists.
#
# The same image carries tracks-merged (merged/, the web map's one vector tile
# per z/x/y, joined from the archives in Go; merged/main.go says why). It is a
# second program rather than a second image, so the image names a release
# publishes stay as they are and the all-in-one image takes both binaries from
# one stage. It is not the default: the development stack runs it as its own
# service (docker-compose.yml, tiles-merged) by overriding the entrypoint, and
# the all-in-one image as its own supervisor program. It needs no reload
# wrapper — it re-stats the archives itself and reopens a replaced one.
FROM protomaps/go-pmtiles:v1.31.2 AS upstream

# Pinned to an exact release, like everything else here. Any Go at or above
# merged/go.mod's `go` line builds it; GOTOOLCHAIN=local makes a go.mod that
# ever asks for more fail here instead of quietly downloading another
# toolchain mid-build.
FROM golang:1.27.3-alpine3.24 AS merged
ENV CGO_ENABLED=0 GOTOOLCHAIN=local
WORKDIR /src
# The module list first, so a source edit does not download every dependency
# again. (No cache mounts: the release machine builds with Docker's legacy
# builder, which has none.)
COPY merged/go.mod merged/go.sum ./
RUN go mod download
COPY merged/ ./
# Static (no cgo), with no build paths or symbol tables in it: the binary runs
# on alpine here and on Debian in the all-in-one image, and is the same bytes
# for the same source wherever it was built.
RUN go build -trimpath -ldflags="-s -w" -o /out/tracks-merged .

FROM alpine:3.24
COPY --from=upstream /go-pmtiles /usr/local/bin/go-pmtiles
COPY --from=merged /out/tracks-merged /usr/local/bin/tracks-merged
COPY reload-wrapper.sh /usr/local/bin/reload-wrapper.sh
RUN chmod +x /usr/local/bin/reload-wrapper.sh

ENTRYPOINT ["/usr/local/bin/reload-wrapper.sh"]
CMD ["serve", "/map-data", "--cache-size=128"]
