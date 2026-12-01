// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later

package server

import (
	"net/http"
	"os"
	"path/filepath"
	"slices"
	"testing"
	"time"
)

// The public-lands master (spec §10): one archive, joined like any other
// under its own prefix, z4-12 natively and cut down past z12. The goldens
// hold the band; these hold what happens around it.

// landTile is a tile where the overlay has trails and the public-lands
// master has the forest under them (golden "z12 public lands at their last
// native zoom").
const landTile = "/tiles/merged/12/2050/2050.mvt"

func layerNames(t *testing.T, h *Handler, path string) []string {
	t.Helper()
	rec := get(h, path)
	if rec.Code == http.StatusNoContent {
		return nil
	}
	if rec.Code != http.StatusOK {
		t.Fatalf("%s: %d %s", path, rec.Code, rec.Body.String())
	}
	var names []string
	for _, l := range decodeForTest(t, gunzipBody(t, rec.Body.Bytes())) {
		names = append(names, l.name)
	}
	return names
}

// TestAMissingPublicLandsArchiveIsLikeAnyOtherMissingArchive: an install
// with no areas, or with areas outside every public land, has no
// master_publiclands. It must then cost nothing: no layer, a 0 in the archives' version, and tiles
// still cached for good under a manifest whose record leaves it out, since
// it is missing on both sides. Once it appears, the record no longer
// describes the files, and the tiles that read it wait for the manifest.
func TestAMissingPublicLandsArchiveIsLikeAnyOtherMissingArchive(t *testing.T) {
	dir := fixtureArchives(t)
	lands := filepath.Join(dir, "master_publiclands.pmtiles")
	mt := time.Unix(1700000002, 0)
	if err := os.Chtimes(lands, mt, mt); err != nil {
		t.Fatal(err)
	}
	h, store := newTestHandler(t, dir, 1<<20)
	clock := withFakeClock(store)
	if got := versionOf(t, h, 12, 2050, 2050); got != "1700000000-0-1700000001-0-0-0-1700000002" {
		t.Fatalf("the archives' version with public lands: %q, want their mtime last", got)
	}

	if err := os.Remove(lands); err != nil {
		t.Fatal(err)
	}
	clock.advance(2 * time.Second)
	if got := versionOf(t, h, 12, 2050, 2050); got != goldenVersion {
		t.Errorf("the archives' version without public lands: %q, want %q", got, goldenVersion)
	}
	if got := layerNames(t, h, landTile); !slices.Equal(got, []string{"ov_trails"}) {
		t.Errorf("z12 without public lands: %v, want the overlay's trails alone", got)
	}
	if got := layerNames(t, h, "/tiles/merged/15/16403/16404.mvt"); got != nil {
		t.Errorf("z15 where only public lands have anything: %v, want a 204", got)
	}

	writeManifest(t, dir, recordedManifest(t, dir, "c1"), fresh())
	clock.advance(2 * time.Second)
	for _, p := range []string{landTile, "/tiles/merged/4/8/7.mvt"} {
		v := "c1"
		if p != landTile {
			v = "l0"
		}
		if rec := get(h, p+"?v="+v); rec.Code != http.StatusOK || rec.Header().Get("Cache-Control") != immutable {
			t.Errorf("%s, missing from the record and the disk: %d %q, want 200 immutable",
				p, rec.Code, rec.Header().Get("Cache-Control"))
		}
	}

	replaceArchive(t, dir, "master_publiclands", readArchive(t, "master_publiclands"), 1700000003)
	clock.advance(2 * time.Second)
	if rec := get(h, landTile+"?v=c1"); rec.Code != http.StatusOK || rec.Header().Get("Cache-Control") != "no-cache" {
		t.Errorf("public lands built before the manifest records them: %d %q, want 200 no-cache",
			rec.Code, rec.Header().Get("Cache-Control"))
	}
	if rec := get(h, "/tiles/merged/3/4/4.mvt?v=l0"); rec.Code != http.StatusOK || rec.Header().Get("Cache-Control") != immutable {
		t.Errorf("z3, below the public lands' band: %d %q, want 200 immutable", rec.Code, rec.Header().Get("Cache-Control"))
	}
}
