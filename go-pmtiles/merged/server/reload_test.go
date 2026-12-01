// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later

package server

import (
	"bytes"
	"net/http"
	"os"
	"path/filepath"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

// planetOnly is a tile only the planet has (golden "z12 planet only").
const planetOnly = "/tiles/merged/12/2049/2048.mvt"

// TestAnArchiveRewrittenUnderTheServerIsPickedUp: builds replace archives
// while the server runs (the region builder, the planet update). The
// Python stats on every request; this server stats at most once a second,
// and must then serve the new file — not the old one from its tile cache,
// whose keys carry the archives' identities for exactly this.
func TestAnArchiveRewrittenUnderTheServerIsPickedUp(t *testing.T) {
	dir := fixtureArchives(t)
	h, store := newTestHandler(t, dir, 1<<20)
	clock := withFakeClock(store)

	before := get(h, planetOnly)
	if before.Code != http.StatusOK {
		t.Fatalf("before: %d", before.Code)
	}
	// The overlay's bytes under the planet's name: a valid archive with
	// different tiles, at the planet's old mtime, so only the inode and the
	// size say it changed.
	replaceArchive(t, dir, "planet_basemap", readArchive(t, "master_overlay"), goldenMtimes["planet_basemap"])

	if rec := get(h, planetOnly); !bytes.Equal(rec.Body.Bytes(), before.Body.Bytes()) {
		t.Fatalf("changed within the stat interval; the test's clock is not in charge")
	}
	clock.advance(2 * time.Second)
	after := get(h, planetOnly)
	if after.Code == before.Code && bytes.Equal(after.Body.Bytes(), before.Body.Bytes()) {
		t.Fatalf("still serving the old planet's tile after the re-stat")
	}

	// And a removed archive is no longer read, nor a missing one ignored
	// once it appears.
	if err := os.Remove(filepath.Join(dir, "planet_basemap.pmtiles")); err != nil {
		t.Fatal(err)
	}
	clock.advance(2 * time.Second)
	if rec := get(h, planetOnly); rec.Code != http.StatusNoContent {
		t.Fatalf("planet removed: %d, want 204", rec.Code)
	}
	replaceArchive(t, dir, "planet_basemap", readArchive(t, "planet_basemap"), goldenMtimes["planet_basemap"])
	clock.advance(2 * time.Second)
	if rec := get(h, planetOnly); !bytes.Equal(rec.Body.Bytes(), before.Body.Bytes()) {
		t.Fatalf("planet restored: %d, want the original tile back", rec.Code)
	}
}

// TestARequestKeepsTheArchivesItStartedWith: a tile is read from up to seven
// archives, and a replace can land between two of those reads. A request
// holds a snapshot, and the files in it stay open until it is done, so it
// never mixes two builds' files or reads from a closed one.
func TestARequestKeepsTheArchivesItStartedWith(t *testing.T) {
	dir := fixtureArchives(t)
	_, store := newTestHandler(t, dir, 0)
	snap := store.Acquire()
	want, err := Join(snap, 12, 2049, 2048)
	if err != nil || want == nil {
		t.Fatalf("join: %v", err)
	}
	replaceArchive(t, dir, "planet_basemap", readArchive(t, "master_overlay"), 1)
	store.Refresh()
	if store.Acquire().Key() == snap.Key() {
		t.Fatal("the store did not move to the new file")
	}
	got, err := Join(snap, 12, 2049, 2048)
	if err != nil || !bytes.Equal(got, want) {
		t.Fatalf("the held snapshot changed under its request (err %v)", err)
	}
	snap.Release()
}

// TestManyRequestsDuringReplacesNeitherRaceNorFail is run with -race. Tile
// builds share no lock, so what keeps them correct is the snapshot
// refcounts and the caches' shard locks; a replace every few requests puts
// those through archives being opened, swapped and closed under live reads.
// The replaced planet's bytes are the same, so every answer must equal the
// first one: a read from a closed file would be a 500, a torn cache entry
// another body.
func TestManyRequestsDuringReplacesNeitherRaceNorFail(t *testing.T) {
	dir := fixtureArchives(t)
	h, store := newTestHandler(t, dir, 64<<10) // small, so it also evicts
	// Every Acquire is a second later: each one finds a re-stat due.
	var tick atomic.Int64
	store.Now = func() time.Time { return time.Unix(2_000_000_000+tick.Add(1), 0) }

	paths := []string{}
	want := map[string][]byte{}
	for _, c := range loadGoldens(t) {
		if c.Request.V != nil || c.Request.Manifest != nil {
			// Unversioned only: the version moves under them. And without a
			// manifest, which this directory does not have.
			continue
		}
		rec := get(h, c.Request.Path)
		paths = append(paths, c.Request.Path)
		want[c.Request.Path] = rec.Body.Bytes()
	}

	planet := readArchive(t, "planet_basemap")
	stop := make(chan struct{})
	var replacer sync.WaitGroup
	replacer.Add(1)
	go func() {
		defer replacer.Done()
		for i := int64(0); ; i++ {
			select {
			case <-stop:
				return
			default:
			}
			replaceArchive(t, dir, "planet_basemap", planet, 1700000000+i%2)
		}
	}()

	var wg sync.WaitGroup
	var failures atomic.Int64
	for g := 0; g < 16; g++ {
		wg.Add(1)
		go func(g int) {
			defer wg.Done()
			for i := 0; i < 200; i++ {
				p := paths[(g+i)%len(paths)]
				rec := get(h, p)
				if rec.Code >= 500 || !bytes.Equal(rec.Body.Bytes(), want[p]) {
					if failures.Add(1) <= 5 {
						t.Errorf("%s: %d, %d bytes, want %d bytes", p, rec.Code, rec.Body.Len(), len(want[p]))
					}
				}
			}
		}(g)
	}
	wg.Wait()
	close(stop)
	replacer.Wait()
	if n := failures.Load(); n > 0 {
		t.Fatalf("%d bad answers", n)
	}
}
