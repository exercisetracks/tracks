// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later

package server

import (
	"fmt"
	"net/http"
	"os"
	"path/filepath"
	"testing"
	"time"

	"tracks/merged/pmt"
)

// One test per deliberate departure from the Python, each named in
// docs/merged-tiles-spec.md, "Go server deviations".

// replaceArchive puts data at dir/name.pmtiles the way a build does: written
// beside it and renamed over it, so a reader holding the old file keeps it.
func replaceArchive(t testing.TB, dir, name string, data []byte, mtime int64) {
	t.Helper()
	p := filepath.Join(dir, name+".pmtiles")
	tmp := p + ".tmp"
	if err := os.WriteFile(tmp, data, 0o644); err != nil {
		t.Fatal(err)
	}
	mt := time.Unix(mtime, 0)
	if err := os.Chtimes(tmp, mt, mt); err != nil {
		t.Fatal(err)
	}
	if err := os.Rename(tmp, p); err != nil {
		t.Fatal(err)
	}
}

func readArchive(t testing.TB, name string) []byte {
	t.Helper()
	b, err := os.ReadFile(filepath.Join(specDir, "archives", name+".pmtiles"))
	if err != nil {
		t.Fatal(err)
	}
	return b
}

// fakeClock is a store clock moved by hand, so a test decides when the
// once-a-second re-stat is due instead of sleeping for it.
type fakeClock struct{ now time.Time }

func (c *fakeClock) Now() time.Time          { return c.now }
func (c *fakeClock) advance(d time.Duration) { c.now = c.now.Add(d) }

func withFakeClock(store *pmt.Store) *fakeClock {
	c := &fakeClock{now: time.Unix(2_000_000_000, 0)}
	store.Now = c.Now
	return c
}

// TestATileOffTheGridIsRefusedNotWrapped: the Python answers 500 for an x
// or y past the grid and, for a negative one, serves the tile that Python's
// negative indexing lands on (Suspected bugs 1, 2) — and caches that for a
// year under a versioned URL. Neither is a tile, so this server says 400
// and lets nothing keep the answer.
func TestATileOffTheGridIsRefusedNotWrapped(t *testing.T) {
	h, _ := newTestHandler(t, fixtureArchives(t), 1<<20)
	for _, p := range []string{
		"/tiles/merged/0/1/0.mvt",
		"/tiles/merged/0/0/1.mvt",
		"/tiles/merged/3/-1/0.mvt",
		"/tiles/merged/3/0/-1.mvt",
		"/tiles/merged/12/4096/0.mvt?v=" + goldenVersion,
		"/tiles/merged/13/0/8192.mvt",
	} {
		rec := get(h, p)
		if rec.Code != http.StatusBadRequest || rec.Header().Get("Cache-Control") != "no-store" {
			t.Errorf("%s: %d %q, want 400 no-store", p, rec.Code, rec.Header().Get("Cache-Control"))
		}
	}
	// The last tile of the grid is still a tile.
	if rec := get(h, "/tiles/merged/3/7/7.mvt"); rec.Code == http.StatusBadRequest {
		t.Errorf("3/7/7 refused")
	}
}

// TestAnUnchangedTileIsAnsweredWithNotModified: the Python sends no
// validator, so an unversioned tile (no-cache) is downloaded again in full
// on every revalidation. The ETag here is a hash of the gzipped body, which
// is fixed for given archives (no gzip mtime), so it is a strong one and two
// servers over the same files agree on it.
func TestAnUnchangedTileIsAnsweredWithNotModified(t *testing.T) {
	dir := fixtureArchives(t)
	h, _ := newTestHandler(t, dir, 1<<20)
	const p = "/tiles/merged/12/2048/2048.mvt"
	first := get(h, p)
	etag := first.Header().Get("ETag")
	if first.Code != http.StatusOK || len(etag) < 3 || etag[0] != '"' {
		t.Fatalf("%d, ETag %q: want 200 with a strong ETag", first.Code, etag)
	}
	other, _ := newTestHandler(t, dir, 0)
	if e := get(other, p).Header().Get("ETag"); e != etag {
		t.Errorf("a second server's ETag %q, want %q", e, etag)
	}
	for _, inm := range []string{etag, "W/" + etag, `"nope", ` + etag, "*"} {
		rec := get(h, p, "If-None-Match", inm)
		if rec.Code != http.StatusNotModified || rec.Body.Len() != 0 {
			t.Errorf("If-None-Match %s: %d with %d bytes, want an empty 304", inm, rec.Code, rec.Body.Len())
		}
		if rec.Header().Get("ETag") != etag || rec.Header().Get("Cache-Control") != "no-cache" {
			t.Errorf("If-None-Match %s: 304 without its ETag and Cache-Control: %v", inm, rec.Header())
		}
	}
	if rec := get(h, p, "If-None-Match", `"some-other-tile"`); rec.Code != http.StatusOK {
		t.Errorf("a different ETag: %d, want 200", rec.Code)
	}
}

// TestAStaleVersionIsRefusedRatherThanCached: the Python serves today's
// bytes under any `v` with a year's immutable caching (Suspected bugs 3), so
// a URL naming an old version ends up holding a tile it never named, for
// good. Here it is a 409 nothing may store, and only the current version, or
// none, is served.
func TestAStaleVersionIsRefusedRatherThanCached(t *testing.T) {
	h, _ := newTestHandler(t, fixtureArchives(t), 1<<20)
	const p = "/tiles/merged/12/2048/2048.mvt"
	for _, v := range []string{"1", "0-0-0-0-0-0-0", "1700000000-0-1700000002-0-0-0-0",
		"1700000000-0-1700000001-0-0-0"} { // the last: as before the public-lands packs
		rec := get(h, p+"?v="+v)
		if rec.Code != http.StatusConflict || rec.Header().Get("Cache-Control") != "no-store" {
			t.Errorf("v=%s: %d %q, want 409 no-store", v, rec.Code, rec.Header().Get("Cache-Control"))
		}
	}
	if rec := get(h, p+"?v="+goldenVersion); rec.Code != http.StatusOK || rec.Header().Get("Cache-Control") != immutable {
		t.Errorf("current v: %d %q, want 200 immutable", rec.Code, rec.Header().Get("Cache-Control"))
	}
	for _, q := range []string{"", "?v="} {
		if rec := get(h, p+q); rec.Code != http.StatusOK || rec.Header().Get("Cache-Control") != "no-cache" {
			t.Errorf("%q: %d %q, want 200 no-cache", q, rec.Code, rec.Header().Get("Cache-Control"))
		}
	}
}

// TestANewVersionIsServedTheMomentTheBackendAnnouncesIt: the backend stats
// the archives itself, so a client can hold the new version before this
// server's once-a-second re-stat has seen the file. That request must not be
// refused as stale: a mismatched `v` makes the server look again first.
func TestANewVersionIsServedTheMomentTheBackendAnnouncesIt(t *testing.T) {
	dir := fixtureArchives(t)
	h, store := newTestHandler(t, dir, 1<<20)
	withFakeClock(store) // frozen: no throttled re-stat will run
	const p = "/tiles/merged/12/2048/2048.mvt?v="
	if rec := get(h, p+goldenVersion); rec.Code != http.StatusOK {
		t.Fatalf("before the replace: %d", rec.Code)
	}
	replaceArchive(t, dir, "planet_basemap", readArchive(t, "planet_basemap"), 1700000500)
	newVersion := "1700000500-0-1700000001-0-0-0-0"
	if rec := get(h, p+newVersion); rec.Code != http.StatusOK || rec.Header().Get("Cache-Control") != immutable {
		t.Fatalf("new version: %d %q, want 200 immutable", rec.Code, rec.Header().Get("Cache-Control"))
	}
	if rec := get(h, p+goldenVersion); rec.Code != http.StatusConflict {
		t.Fatalf("old version after the replace: %d, want 409", rec.Code)
	}
}

// cellVersions stands in for any Versions other than the archives' mtimes,
// to hold the handler to asking the Versions it was given.
type cellVersions struct{}

func (cellVersions) Version(_ *pmt.Snapshot, z uint8, x, y uint32) (string, bool) {
	return fmt.Sprintf("cell-%d-%d", z, x>>3), true
}

// TestTheVersionATileIsCheckedAgainstComesFromItsVersions: the version is
// behind an interface so that per-cell versions could replace the archives'
// mtimes without touching the handler. If the handler read the mtimes
// itself, the swap would silently change nothing.
func TestTheVersionATileIsCheckedAgainstComesFromItsVersions(t *testing.T) {
	store := pmt.Open(fixtureArchives(t), SourceNames(), pmt.NewDirCache(1<<20))
	h := New(store, cellVersions{}, 1<<20)
	h.Logf = t.Logf
	if rec := get(h, "/tiles/merged/12/2048/2048.mvt?v=cell-12-256"); rec.Code != http.StatusOK {
		t.Errorf("the cell's version: %d, want 200", rec.Code)
	}
	if rec := get(h, "/tiles/merged/12/2048/2048.mvt?v="+goldenVersion); rec.Code != http.StatusConflict {
		t.Errorf("the archives' version: %d, want 409", rec.Code)
	}
}
