// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later

// Command merged serves the web map's merged vector tile: one tile per z/x/y
// with every vector archive's layers in it, joined per request from the
// PMTiles archives in the map data directory.
//
// It replaces the Python join in backend/app/services/merged_tiles.py
// (docs/map-performance-plan.md, Phase 2), since removed; commit 12f5e8d
// still has it. The Python spent 22-50 ms of every cold tile re-parsing
// archive directories and up to a few hundred cutting a z12 tile down for
// z13-15, two tiles at a time on two workers (audit F6).
// Here directories are parsed once and kept, tiles are cut in compiled code,
// and requests run on every core: net/http gives each its own goroutine, and
// nothing on the way to a built tile takes a lock wider than one cache shard.
//
// What it must answer is docs/merged-tiles-spec.md, and the goldens in
// spec/merged-tiles/ are that answer as data; server/golden_test.go holds it
// to them.
package main

import (
	"context"
	"errors"
	"flag"
	"log"
	"net/http"
	"os"
	"os/signal"
	"strconv"
	"syscall"
	"time"

	"tracks/merged/pmt"
	"tracks/merged/server"
)

func env(name, fallback string) string {
	if v := os.Getenv(name); v != "" {
		return v
	}
	return fallback
}

func envInt(name string, fallback int) int {
	if v := os.Getenv(name); v != "" {
		if n, err := strconv.Atoi(v); err == nil {
			return n
		}
		log.Fatalf("%s=%q is not a number", name, v)
	}
	return fallback
}

func main() {
	dir := flag.String("dir", env("MERGED_DATA_DIR", "/map-data"), "directory holding the .pmtiles archives (env MERGED_DATA_DIR)")
	// All interfaces by default, because Caddy reaches this from another
	// container in the development stack. The development compose publishes it
	// on 127.0.0.1 only, for debugging, like the stack's other debug ports; the
	// all-in-one image binds it to 127.0.0.1 with MERGED_ADDR. Nothing here
	// checks a sign-in: Caddy does, in front of it (server/handler.go), so
	// only Caddy may reach it.
	addr := flag.String("addr", env("MERGED_ADDR", ":8081"), "listen address (env MERGED_ADDR)")
	tileMB := flag.Int("tile-cache-mb", envInt("MERGED_TILE_CACHE_MB", 256), "joined-tile cache bound in MB, 0 for none (env MERGED_TILE_CACHE_MB)")
	dirMB := flag.Int("dir-cache-mb", envInt("MERGED_DIR_CACHE_MB", 64), "leaf-directory cache bound in MB (env MERGED_DIR_CACHE_MB)")
	flag.Parse()

	// Per-cell versions from the backend's tile-versions.json, or the
	// archives' mtimes while there is none (server/versions.go).
	store := pmt.OpenWithSidecar(*dir, server.SourceNames(), pmt.NewDirCache(int64(*dirMB)<<20), server.ManifestSidecar())
	h := server.New(store, server.CellManifest{}, int64(*tileMB)<<20)

	srv := &http.Server{
		Addr:              *addr,
		Handler:           h,
		ReadHeaderTimeout: 10 * time.Second,
		ReadTimeout:       30 * time.Second,
		WriteTimeout:      60 * time.Second,
		IdleTimeout:       120 * time.Second,
		MaxHeaderBytes:    16 << 10,
	}
	go func() {
		stop := make(chan os.Signal, 1)
		signal.Notify(stop, syscall.SIGTERM, syscall.SIGINT)
		<-stop
		ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		srv.Shutdown(ctx)
	}()
	log.Printf("merged tiles from %s on %s (tile cache %d MB, directory cache %d MB)", *dir, *addr, *tileMB, *dirMB)
	if err := srv.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
		log.Fatal(err)
	}
}
