// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later

package server

import (
	"encoding/json"
	"net/http"
	"os"
	"path/filepath"
	"slices"
	"testing"
	"time"
)

// The public-lands packs (spec §10): their archive, and the regions the
// manifest lists, which decide whether a tile carries the overlay's landuse.
// The goldens hold the rule itself; these hold what happens around it.

// packedTile is a tile whose overlay landuse is all in `us`, beside the
// pack's own (golden "z12 the pack listed"). It is in the cell cellTileKey.
const packedTile = "/tiles/merged/12/2050/2050.mvt"

// withRegions is a manifest giving every tile in the cell cellTileKey the
// version cell and listing regions as having packs; nil leaves the field
// out, as the backend does when there is no pack.
func withRegions(t testing.TB, cell string, regions []string) string {
	t.Helper()
	doc := map[string]any{"schema": 1, "cell_zoom": 8, "low": "l0", "default": "d0",
		"cells": map[string]string{cellTileKey: cell}}
	if regions != nil {
		doc["publiclands"] = map[string]any{"regions": regions}
	}
	b, err := json.Marshal(doc)
	if err != nil {
		t.Fatal(err)
	}
	return string(b)
}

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

func storeKey(h *Handler) string {
	snap := h.store.Acquire()
	defer snap.Release()
	return snap.Key()
}

// TestAChangeOfTheListedRegionsIsNeverAnsweredFromTheOldTiles: the regions
// change a tile's bytes without any archive changing, and joined tiles are
// cached by the snapshot's key. Were the regions not in that key, a pack's
// first install would keep serving the overlay's landuse beside the pack's
// from the cache, and its removal would keep serving tiles without it: a
// region's public lands gone from the map until the tile fell out of the
// cache. A manifest that only moves versions must keep the key, and so the
// tiles already built.
func TestAChangeOfTheListedRegionsIsNeverAnsweredFromTheOldTiles(t *testing.T) {
	dir := fixtureArchives(t)
	writeManifest(t, dir, withRegions(t, "c1", nil), fresh())
	h, store := newTestHandler(t, dir, 1<<20)
	clock := withFakeClock(store)
	both := []string{"ov_trails", "ov_landuse", "pl_landuse"}
	packOnly := []string{"ov_trails", "pl_landuse"}
	if got := layerNames(t, h, packedTile); !slices.Equal(got, both) {
		t.Fatalf("no packs: %v, want %v", got, both)
	}
	noPacks := storeKey(h)

	writeManifest(t, dir, withRegions(t, "c1", []string{"us"}), fresh().Add(time.Second))
	clock.advance(2 * time.Second)
	if got := layerNames(t, h, packedTile); !slices.Equal(got, packOnly) {
		t.Errorf("the pack installed: %v, want %v", got, packOnly)
	}
	usKey := storeKey(h)
	if usKey == noPacks {
		t.Error("the key did not change with the regions")
	}

	writeManifest(t, dir, withRegions(t, "c2", []string{"us"}), fresh().Add(2*time.Second))
	clock.advance(2 * time.Second)
	if storeKey(h) != usKey {
		t.Error("a manifest that only moved a version changed the key, and dropped every built tile")
	}

	writeManifest(t, dir, withRegions(t, "c3", nil), fresh().Add(3*time.Second))
	clock.advance(2 * time.Second)
	if got := layerNames(t, h, packedTile); !slices.Equal(got, both) {
		t.Errorf("the pack removed: %v, want %v", got, both)
	}
	if storeKey(h) != noPacks {
		t.Error("with no packs again, the key is not the archives' alone")
	}
}

// TestAPackListOfAnotherShapeCountsAsNoPacks: the rest of the manifest is
// strict, because the versions in it must be the backend's exactly, and a
// file this server cannot read sends every tile back to the archives'
// mtimes. The regions are not versions, so a `publiclands` it cannot read
// counts as no packs instead, and the manifest's versions are still served:
// a map that sends the overlay's landuse the style hides, not one whose
// every per-cell `v` is refused. Repeats and empty names are ignored.
func TestAPackListOfAnotherShapeCountsAsNoPacks(t *testing.T) {
	dir := fixtureArchives(t)
	h, store := newTestHandler(t, dir, 1<<20)
	clock := withFakeClock(store)
	for i, c := range []struct {
		field string
		want  []string
	}{
		{`{"regions":"us"}`, []string{"ov_trails", "ov_landuse", "pl_landuse"}},
		{`{"regions":["us",7]}`, []string{"ov_trails", "ov_landuse", "pl_landuse"}},
		{`["us"]`, []string{"ov_trails", "ov_landuse", "pl_landuse"}},
		{`"us"`, []string{"ov_trails", "ov_landuse", "pl_landuse"}},
		{`null`, []string{"ov_trails", "ov_landuse", "pl_landuse"}},
		{`{"regions":null}`, []string{"ov_trails", "ov_landuse", "pl_landuse"}},
		{`{"regions":[]}`, []string{"ov_trails", "ov_landuse", "pl_landuse"}},
		{`{"regions":[""]}`, []string{"ov_trails", "ov_landuse", "pl_landuse"}},
		{`{"regions":["us","","us"],"later":1}`, []string{"ov_trails", "pl_landuse"}},
	} {
		body := `{"schema":1,"cell_zoom":8,"low":"l0","default":"d0","cells":{"` + cellTileKey + `":"c1"},` +
			`"publiclands":` + c.field + `}`
		writeManifest(t, dir, body, fresh().Add(time.Duration(i)*time.Second))
		clock.advance(2 * time.Second)
		if rec := get(h, packedTile+"?v=c1"); rec.Code != http.StatusOK {
			t.Errorf("publiclands %s: the manifest's version got %d, want 200", c.field, rec.Code)
		}
		if got := layerNames(t, h, packedTile); !slices.Equal(got, c.want) {
			t.Errorf("publiclands %s: %v, want %v", c.field, got, c.want)
		}
	}
}

// TestAMissingPublicLandsArchiveIsLikeAnyOtherMissingArchive: most installs
// have no pack, so master_publiclands is missing far more often than not. It
// must then cost nothing: no layer, a 0 in the archives' version, and tiles
// still cached for good under a manifest whose record leaves it out, since
// it is missing on both sides. Once it appears, the record no longer
// describes the files, and the tiles that read it wait for the manifest.
func TestAMissingPublicLandsArchiveIsLikeAnyOtherMissingArchive(t *testing.T) {
	dir := fixtureArchives(t)
	pack := filepath.Join(dir, "master_publiclands.pmtiles")
	mt := time.Unix(1700000002, 0)
	if err := os.Chtimes(pack, mt, mt); err != nil {
		t.Fatal(err)
	}
	h, store := newTestHandler(t, dir, 1<<20)
	clock := withFakeClock(store)
	if got := versionOf(t, h, 12, 2050, 2050); got != "1700000000-0-1700000001-0-0-0-1700000002" {
		t.Fatalf("the archives' version with the pack: %q, want its mtime last", got)
	}

	if err := os.Remove(pack); err != nil {
		t.Fatal(err)
	}
	clock.advance(2 * time.Second)
	if got := versionOf(t, h, 12, 2050, 2050); got != goldenVersion {
		t.Errorf("the archives' version without the pack: %q, want %q", got, goldenVersion)
	}
	if got := layerNames(t, h, packedTile); !slices.Equal(got, []string{"ov_trails", "ov_landuse"}) {
		t.Errorf("z12 without the pack: %v, want the overlay's layers alone", got)
	}
	if got := layerNames(t, h, "/tiles/merged/15/16403/16404.mvt"); got != nil {
		t.Errorf("z15 where only the pack has anything: %v, want a 204", got)
	}

	writeManifest(t, dir, recordedManifest(t, dir, "c1"), fresh())
	clock.advance(2 * time.Second)
	for _, p := range []string{packedTile, "/tiles/merged/4/8/7.mvt"} {
		v := "c1"
		if p != packedTile {
			v = "l0"
		}
		if rec := get(h, p+"?v="+v); rec.Code != http.StatusOK || rec.Header().Get("Cache-Control") != immutable {
			t.Errorf("%s, missing from the record and the disk: %d %q, want 200 immutable",
				p, rec.Code, rec.Header().Get("Cache-Control"))
		}
	}

	replaceArchive(t, dir, "master_publiclands", readArchive(t, "master_publiclands"), 1700000003)
	clock.advance(2 * time.Second)
	if rec := get(h, packedTile+"?v=c1"); rec.Code != http.StatusOK || rec.Header().Get("Cache-Control") != "no-cache" {
		t.Errorf("the pack installed before the manifest records it: %d %q, want 200 no-cache",
			rec.Code, rec.Header().Get("Cache-Control"))
	}
	if rec := get(h, "/tiles/merged/3/4/4.mvt?v=l0"); rec.Code != http.StatusOK || rec.Header().Get("Cache-Control") != immutable {
		t.Errorf("z3, below the pack's band: %d %q, want 200 immutable", rec.Code, rec.Header().Get("Cache-Control"))
	}
}
