# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# tracks-web: the released entry point. Caddy with the built frontend and the
# Caddyfile baked in, so an install needs no source checkout and no files of
# its own beyond compose.yml and .env.
#
# Built from the repository root (it needs both frontend/ and caddy/):
#   docker build -f caddy/Dockerfile -t exercisetracks/tracks-web .
# The root .dockerignore keeps everything else out of the build context.
#
# The development stack builds only the `server` stage (docker-compose.yml):
# the same Caddy, with the Caddyfile bind-mounted and Vite serving the
# frontend. It comes before the frontend's stage because Docker's legacy
# builder, which the release machine uses, builds every stage up to the one
# asked for.

# Caddy, built from source with Go 1.27.4 and the dependencies in
# server/go.mod, which says why the official binary is not used. The tags and
# flags are the ones Caddy's own release build uses.
FROM golang:1.27.4-alpine3.24 AS caddy
ENV CGO_ENABLED=0 GOTOOLCHAIN=local
WORKDIR /src
COPY caddy/server/go.mod caddy/server/go.sum ./
RUN go mod download
COPY caddy/server/ ./
RUN go build -tags nobadger,nomysql,nopgx -trimpath -ldflags="-s -w" -o /out/caddy .

# The official image of the same release, with that binary in place of its
# own: the user, directories and environment stay what Caddy documents. The
# capability is the one the official image gives its binary (binding :80
# without root), which a copied file does not keep.
FROM caddy:2.11.9-alpine AS server
COPY --from=caddy /out/caddy /usr/bin/caddy
RUN setcap cap_net_bind_service=+ep /usr/bin/caddy && caddy version

# Node 22 at least: see frontend/Dockerfile for why nothing older can build this.
FROM node:24-alpine AS build
WORKDIR /app
RUN apk add --no-cache libc6-compat
# Lockfile and patches before the install, for the reasons frontend/Dockerfile
# gives (reproducible tree; patch-package runs as a postinstall hook).
COPY frontend/package.json frontend/package-lock.json ./
COPY frontend/patches ./patches
RUN npm ci
COPY frontend/ .
ARG VITE_API_URL=/api
ENV VITE_API_URL=$VITE_API_URL
RUN npm run build

FROM server
COPY caddy/Caddyfile /etc/caddy/Caddyfile
COPY --from=build /app/dist /srv
ENV TRACKS_FRONTEND=static
