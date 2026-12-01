// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later

package server

import (
	"encoding/json"
	"errors"
	"io"
	"io/fs"
	"net/http"
	"os"
	"path/filepath"
	"syscall"
	"testing"
	"time"
)

// Per-cell versions from tile-versions.json (docs/merged-tiles-versions.md).

// cellTile is a tile with bytes in the fixtures (12/2048/2048), and cellKey
// its z8 cell: 2048 >> 4 = 128.
const (
	cellTile    = "/tiles/merged/12/2048/2048.mvt?v="
	cellTileKey = "128/128"
)

// writeManifest puts a manifest at dir/tile-versions.json the way the
// backend does, written beside it and renamed over it, with the given mtime.
func writeManifest(t testing.TB, dir, body string, mtime time.Time) {
	t.Helper()
	p := filepath.Join(dir, ManifestFile)
	tmp := filepath.Join(dir, ".tile-versions-test.json")
	if err := os.WriteFile(tmp, []byte(body), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.Chtimes(tmp, mtime, mtime); err != nil {
		t.Fatal(err)
	}
	if err := os.Rename(tmp, p); err != nil {
		t.Fatal(err)
	}
}

// fresh is a manifest time later than every fixture archive's ctime: a
// manifest written after the archives it describes. Chtimes cannot move a
// ctime, so the archives' side of the comparison is always "now".
func fresh() time.Time { return time.Now().Add(time.Minute) }

func cellManifest(cell string) string {
	return `{"cell_zoom":8,"cells":{"` + cellTileKey + `":"` + cell + `"},"default":"d0","low":"l0","schema":1}`
}

func versionOf(t *testing.T, h *Handler, z uint8, x, y uint32) string {
	t.Helper()
	snap := h.store.Acquire()
	defer snap.Release()
	v, _ := h.versions.Version(snap, z, x, y)
	return v
}

// TestATileKeysOnItsZ8CellAndOneBelowZ8OnLow: the backend, the browser and
// this server must map a tile to the same manifest entry, or every tile is
// requested under a version the server refuses. z7/22/45 lies over the cell
// 22/45's ground at z7, which must not be read as a z8 key; z15 shifts by 7.
func TestATileKeysOnItsZ8CellAndOneBelowZ8OnLow(t *testing.T) {
	dir := fixtureArchives(t)
	writeManifest(t, dir, `{"schema":1,"cell_zoom":8,"low":"low","default":"def",
		"cells":{"44/90":"c44","22/45":"c22"}}`, fresh())
	h, _ := newTestHandler(t, dir, 0)
	for _, c := range []struct {
		z    uint8
		x, y uint32
		want string
	}{
		{7, 22, 45, "low"},
		{8, 44, 90, "c44"},
		{8, 22, 45, "c22"},
		{15, 5637, 11647, "c44"}, // 5637 >> 7 = 44, 11647 >> 7 = 90
	} {
		if got := versionOf(t, h, c.z, c.x, c.y); got != c.want {
			t.Errorf("%d/%d/%d: %q, want %q", c.z, c.x, c.y, got, c.want)
		}
	}
}

// TestACellTheManifestDoesNotListHasTheDefaultVersion: only cells with
// areas near them are listed; every other one is `default`, the neighbour
// of a listed cell included.
func TestACellTheManifestDoesNotListHasTheDefaultVersion(t *testing.T) {
	dir := fixtureArchives(t)
	writeManifest(t, dir, `{"schema":1,"cell_zoom":8,"low":"low","default":"def","cells":{"44/90":"c44"}}`, fresh())
	h, _ := newTestHandler(t, dir, 0)
	for _, c := range [][3]uint32{{12, 0, 0}, {8, 45, 90}, {15, 5760, 11647}} {
		if got := versionOf(t, h, uint8(c[0]), c[1], c[2]); got != "def" {
			t.Errorf("%v: %q, want default", c, got)
		}
	}
}

// TestAStalePerCellVersionIsRefused: a version the cell had before is a
// 409 nothing stores, as for the archives' mtimes, and so are the versions of
// other scopes: the default, low, and the archives' mtimes themselves.
func TestAStalePerCellVersionIsRefused(t *testing.T) {
	dir := fixtureArchives(t)
	writeManifest(t, dir, cellManifest("c1"), fresh())
	h, store := newTestHandler(t, dir, 1<<20)
	clock := withFakeClock(store)
	if rec := get(h, cellTile+"c1"); rec.Code != http.StatusOK {
		t.Fatalf("current: %d", rec.Code)
	}
	writeManifest(t, dir, cellManifest("c2"), fresh().Add(time.Second))
	clock.advance(2 * time.Second)
	for _, v := range []string{"c1", "d0", "l0", goldenVersion} {
		rec := get(h, cellTile+v)
		if rec.Code != http.StatusConflict || rec.Header().Get("Cache-Control") != "no-store" {
			t.Errorf("v=%s: %d %q, want 409 no-store", v, rec.Code, rec.Header().Get("Cache-Control"))
		}
	}
}

// TestTheCurrentPerCellVersionIsServedImmutable: the point of the versions
// is that a tile is fetched once and kept; with a manifest newer than every
// archive, a matching `v` gets the year's immutable caching and the ETag.
func TestTheCurrentPerCellVersionIsServedImmutable(t *testing.T) {
	dir := fixtureArchives(t)
	writeManifest(t, dir, cellManifest("c1"), fresh())
	h, _ := newTestHandler(t, dir, 1<<20)
	rec := get(h, cellTile+"c1")
	if rec.Code != http.StatusOK || rec.Header().Get("Cache-Control") != immutable || rec.Header().Get("ETag") == "" {
		t.Fatalf("%d %q ETag %q, want 200 immutable with an ETag", rec.Code, rec.Header().Get("Cache-Control"), rec.Header().Get("ETag"))
	}
}

// TestAManifestWithoutAnArchiveRecordFallsBackToComparingTimes: a manifest
// from a backend older than the archive record (cellManifest writes none).
// The backend renames an archive into place and rewrites the manifest a
// moment later; in between, the old version names new bytes, and cached for
// good those would stay under a version that can be handed out again.
// Without a record the only sign of that window is an archive changed after
// the manifest's mtime, so the tile is served, with no-cache, until the
// manifest is newer.
func TestAManifestWithoutAnArchiveRecordFallsBackToComparingTimes(t *testing.T) {
	dir := fixtureArchives(t)
	// Written an hour ago: every archive was renamed in after it.
	writeManifest(t, dir, cellManifest("c1"), time.Now().Add(-time.Hour))
	h, store := newTestHandler(t, dir, 1<<20)
	clock := withFakeClock(store)
	rec := get(h, cellTile+"c1")
	if rec.Code != http.StatusOK || rec.Header().Get("Cache-Control") != "no-cache" {
		t.Fatalf("in the window: %d %q, want 200 no-cache", rec.Code, rec.Header().Get("Cache-Control"))
	}
	etag := rec.Header().Get("ETag")
	if r := get(h, cellTile+"c1", "If-None-Match", etag); r.Code != http.StatusNotModified || r.Header().Get("Cache-Control") != "no-cache" {
		t.Errorf("revalidated in the window: %d %q, want 304 no-cache", r.Code, r.Header().Get("Cache-Control"))
	}

	// The backend's rewrite lands: the same version is now settled.
	writeManifest(t, dir, cellManifest("c1"), fresh())
	clock.advance(2 * time.Second)
	if r := get(h, cellTile+"c1"); r.Code != http.StatusOK || r.Header().Get("Cache-Control") != immutable || r.Header().Get("ETag") != etag {
		t.Errorf("after the manifest: %d %q, want 200 immutable with the same ETag", r.Code, r.Header().Get("Cache-Control"))
	}
}

// TestWithoutAUsableManifestTheArchiveMtimesAreTheVersion: an install from
// before the manifest has none, and the backend removes it when it cannot
// compute it. Either way the backend hands out map_store.merged_version()
// again, so that is what must be served; and a manifest read before the
// file went is never used again, since it was removed for being stale.
func TestWithoutAUsableManifestTheArchiveMtimesAreTheVersion(t *testing.T) {
	dir := fixtureArchives(t)
	h, store := newTestHandler(t, dir, 1<<20)
	clock := withFakeClock(store)
	fallsBack := func(what string) {
		t.Helper()
		if rec := get(h, cellTile+goldenVersion); rec.Code != http.StatusOK || rec.Header().Get("Cache-Control") != immutable {
			t.Errorf("%s, the archives' version: %d %q, want 200 immutable", what, rec.Code, rec.Header().Get("Cache-Control"))
		}
		if rec := get(h, cellTile+"c1"); rec.Code != http.StatusConflict {
			t.Errorf("%s, a cell's version: %d, want 409", what, rec.Code)
		}
	}
	fallsBack("no manifest")

	writeManifest(t, dir, cellManifest("c1"), fresh())
	clock.advance(2 * time.Second)
	if rec := get(h, cellTile+"c1"); rec.Code != http.StatusOK {
		t.Fatalf("with a manifest: %d", rec.Code)
	}
	if err := os.Remove(filepath.Join(dir, ManifestFile)); err != nil {
		t.Fatal(err)
	}
	clock.advance(2 * time.Second)
	fallsBack("manifest removed")

	for name, body := range map[string]string{
		"not JSON":   `{"schema":1,"cell_zoom":8,"low":"l`,
		"schema 2":   `{"schema":2,"cell_zoom":8,"low":"l0","default":"d0","cells":{"` + cellTileKey + `":"c1"}}`,
		"no schema":  `{"cell_zoom":8,"low":"l0","default":"d0","cells":{"` + cellTileKey + `":"c1"}}`,
		"a bad cell": `{"schema":1,"cell_zoom":8,"low":"l0","default":"d0","cells":{"` + cellTileKey + `":"c1","x/1":"c9"}}`,
		"no default": `{"schema":1,"cell_zoom":8,"low":"l0","cells":{"` + cellTileKey + `":"c1"}}`,
		"a bad archive record": `{"schema":1,"cell_zoom":8,"low":"l0","default":"d0","cells":{"` + cellTileKey + `":"c1"},` +
			`"archives":{"master_overlay.pmtiles":{"ino":1,"size":2}}}`,
		"a directory":   "",
		"an empty file": " ",
	} {
		os.RemoveAll(filepath.Join(dir, ManifestFile))
		if name == "a directory" {
			if err := os.Mkdir(filepath.Join(dir, ManifestFile), 0o755); err != nil {
				t.Fatal(err)
			}
		} else {
			writeManifest(t, dir, body, fresh())
		}
		clock.advance(2 * time.Second)
		fallsBack(name)
	}
}

// TestTheManifestIsReadAgainAfterARename: the backend replaces the file by
// renaming a new one over it. That is seen within the once-a-second
// re-stat, and at once when a client asks for a version the old file did
// not have, so a client that learned the new version first is not refused.
func TestTheManifestIsReadAgainAfterARename(t *testing.T) {
	dir := fixtureArchives(t)
	writeManifest(t, dir, cellManifest("c1"), fresh())
	h, store := newTestHandler(t, dir, 1<<20)
	clock := withFakeClock(store)
	if rec := get(h, cellTile+"c1"); rec.Code != http.StatusOK {
		t.Fatalf("first manifest: %d", rec.Code)
	}

	// The same mtime: only the inode says it is a new file.
	same := fresh()
	writeManifest(t, dir, cellManifest("c2"), same)
	if rec := get(h, cellTile+"c2"); rec.Code != http.StatusOK || rec.Header().Get("Cache-Control") != immutable {
		t.Fatalf("the new version before the re-stat: %d %q, want 200 immutable", rec.Code, rec.Header().Get("Cache-Control"))
	}
	if rec := get(h, cellTile+"c1"); rec.Code != http.StatusConflict {
		t.Fatalf("the old version: %d, want 409", rec.Code)
	}

	writeManifest(t, dir, cellManifest("c3"), same)
	if got := versionOf(t, h, 12, 2048, 2048); got != "c2" {
		t.Fatalf("within the stat interval: %q, want c2 still", got)
	}
	clock.advance(2 * time.Second)
	if got := versionOf(t, h, 12, 2048, 2048); got != "c3" {
		t.Fatalf("after the re-stat: %q, want c3", got)
	}
}

// recordedManifest is cellManifest with the archive record the backend
// writes (map_store._archive_identities): each fixture archive in dir as it
// is now, by inode, size and mtime in nanoseconds, and none for one that is
// missing, which the backend leaves out.
func recordedManifest(t testing.TB, dir, cell string) string {
	t.Helper()
	type rec struct {
		Ino     uint64 `json:"ino"`
		Size    int64  `json:"size"`
		MtimeNs int64  `json:"mtime_ns"`
	}
	archives := map[string]rec{}
	for _, s := range Sources {
		info, err := os.Stat(filepath.Join(dir, s.Name+".pmtiles"))
		if errors.Is(err, fs.ErrNotExist) {
			continue
		}
		if err != nil {
			t.Fatal(err)
		}
		st := info.Sys().(*syscall.Stat_t)
		archives[s.Name+".pmtiles"] = rec{st.Ino, info.Size(), st.Mtim.Sec*1e9 + st.Mtim.Nsec}
	}
	doc := map[string]any{"schema": 1, "cell_zoom": 8, "low": "l0", "default": "d0",
		"cells": map[string]string{cellTileKey: cell}, "archives": archives}
	b, err := json.Marshal(doc)
	if err != nil {
		t.Fatal(err)
	}
	return string(b)
}

// renameIn replaces dir's archive name with a copy of itself, renamed over
// it as the backend publishes a master: the same bytes and mtime, a new inode.
func renameIn(t testing.TB, dir, name string) {
	t.Helper()
	p := filepath.Join(dir, name+".pmtiles")
	tmp := filepath.Join(dir, "."+name+"-new.pmtiles")
	src, err := os.Open(p)
	if err != nil {
		t.Fatal(err)
	}
	defer src.Close()
	dst, err := os.Create(tmp)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := io.Copy(dst, src); err != nil {
		t.Fatal(err)
	}
	if err := dst.Close(); err != nil {
		t.Fatal(err)
	}
	info, _ := src.Stat()
	if err := os.Chtimes(tmp, info.ModTime(), info.ModTime()); err != nil {
		t.Fatal(err)
	}
	if err := os.Rename(tmp, p); err != nil {
		t.Fatal(err)
	}
}

// TestAChmodOrChownOfAnArchiveKeepsItsTilesImmutable: the backend's
// entrypoint chowns /map-data on every start, and a restore or an admin's
// chmod does the same. Each moves every archive's ctime past the manifest's
// mtime. Compared by time, every merged tile was then no-cache until the
// manifest was next rewritten; the archives are the same files, so their
// tiles must stay immutable. The manifest's hour-old mtime stands for "the
// chown came after it", since nothing can move a ctime back.
func TestAChmodOrChownOfAnArchiveKeepsItsTilesImmutable(t *testing.T) {
	dir := fixtureArchives(t)
	writeManifest(t, dir, recordedManifest(t, dir, "c1"), time.Now().Add(-time.Hour))
	h, store := newTestHandler(t, dir, 1<<20)
	clock := withFakeClock(store)
	if rec := get(h, cellTile+"c1"); rec.Code != http.StatusOK || rec.Header().Get("Cache-Control") != immutable {
		t.Fatalf("before: %d %q, want 200 immutable", rec.Code, rec.Header().Get("Cache-Control"))
	}
	for _, s := range Sources {
		p := filepath.Join(dir, s.Name+".pmtiles")
		info, err := os.Stat(p)
		if err != nil {
			t.Fatal(err)
		}
		// The same mode, and the same owner: only the ctime moves.
		if err := os.Chmod(p, info.Mode().Perm()); err != nil {
			t.Fatal(err)
		}
		st := info.Sys().(*syscall.Stat_t)
		if err := os.Chown(p, int(st.Uid), int(st.Gid)); err != nil {
			t.Fatal(err)
		}
	}
	clock.advance(2 * time.Second)
	if rec := get(h, cellTile+"c1"); rec.Code != http.StatusOK || rec.Header().Get("Cache-Control") != immutable {
		t.Errorf("after a chmod and chown: %d %q, want 200 immutable", rec.Code, rec.Header().Get("Cache-Control"))
	}
}

// TestAnArchiveRenamedInIsNoCacheUntilTheManifestRecordsIt: the window
// between the backend's two renames, with the record. The manifest is newer
// than the rename by its mtime, so a time rule would call the tile settled;
// it is not, because the record names the file before the rename. Cached
// for good, those bytes would sit under a version that never described them.
// Once the manifest records the new file, the same `v` is immutable again.
func TestAnArchiveRenamedInIsNoCacheUntilTheManifestRecordsIt(t *testing.T) {
	dir := fixtureArchives(t)
	writeManifest(t, dir, recordedManifest(t, dir, "c1"), fresh())
	h, store := newTestHandler(t, dir, 1<<20)
	clock := withFakeClock(store)
	if rec := get(h, cellTile+"c1"); rec.Code != http.StatusOK || rec.Header().Get("Cache-Control") != immutable {
		t.Fatalf("before: %d %q, want 200 immutable", rec.Code, rec.Header().Get("Cache-Control"))
	}

	renameIn(t, dir, "master_overlay")
	clock.advance(2 * time.Second)
	rec := get(h, cellTile+"c1")
	if rec.Code != http.StatusOK || rec.Header().Get("Cache-Control") != "no-cache" {
		t.Fatalf("in the window: %d %q, want 200 no-cache", rec.Code, rec.Header().Get("Cache-Control"))
	}
	if r := get(h, cellTile+"c1", "If-None-Match", rec.Header().Get("ETag")); r.Code != http.StatusNotModified || r.Header().Get("Cache-Control") != "no-cache" {
		t.Errorf("revalidated in the window: %d %q, want 304 no-cache", r.Code, r.Header().Get("Cache-Control"))
	}

	// A low tile reads the overlay only from z4, so a z3 tile is not touched.
	if r := get(h, "/tiles/merged/3/4/4.mvt?v=l0"); r.Code != http.StatusOK || r.Header().Get("Cache-Control") != immutable {
		t.Errorf("a z3 tile, which does not read the overlay: %d %q, want 200 immutable", r.Code, r.Header().Get("Cache-Control"))
	}

	writeManifest(t, dir, recordedManifest(t, dir, "c1"), fresh())
	clock.advance(2 * time.Second)
	if r := get(h, cellTile+"c1"); r.Code != http.StatusOK || r.Header().Get("Cache-Control") != immutable {
		t.Errorf("after the manifest records it: %d %q, want 200 immutable", r.Code, r.Header().Get("Cache-Control"))
	}
}

// TestAnArchiveTheRecordDoesNotListIsNotSettled: an archive that appears
// (the first overlay, a routes build) after a manifest that recorded it as
// missing is new bytes the versions do not cover, and one that disappears is
// a change too; both wait for the manifest to catch up.
func TestAnArchiveTheRecordDoesNotListIsNotSettled(t *testing.T) {
	dir := fixtureArchives(t)
	var doc map[string]any
	if err := json.Unmarshal([]byte(recordedManifest(t, dir, "c1")), &doc); err != nil {
		t.Fatal(err)
	}
	delete(doc["archives"].(map[string]any), "master_routes.pmtiles")
	b, _ := json.Marshal(doc)
	writeManifest(t, dir, string(b), fresh())
	h, store := newTestHandler(t, dir, 1<<20)
	clock := withFakeClock(store)
	if rec := get(h, cellTile+"c1"); rec.Code != http.StatusOK || rec.Header().Get("Cache-Control") != "no-cache" {
		t.Fatalf("an archive the record lacks: %d %q, want 200 no-cache", rec.Code, rec.Header().Get("Cache-Control"))
	}
	if err := os.Remove(filepath.Join(dir, "master_routes.pmtiles")); err != nil {
		t.Fatal(err)
	}
	clock.advance(2 * time.Second)
	if rec := get(h, cellTile+"c1"); rec.Code != http.StatusOK || rec.Header().Get("Cache-Control") != immutable {
		t.Errorf("missing on both sides: %d %q, want 200 immutable", rec.Code, rec.Header().Get("Cache-Control"))
	}
	if err := os.Remove(filepath.Join(dir, "master_pois.pmtiles")); err != nil {
		t.Fatal(err)
	}
	clock.advance(2 * time.Second)
	if rec := get(h, cellTile+"c1"); rec.Code != http.StatusOK || rec.Header().Get("Cache-Control") != "no-cache" {
		t.Errorf("recorded but removed: %d %q, want 200 no-cache", rec.Code, rec.Header().Get("Cache-Control"))
	}
}
