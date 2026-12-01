// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later

package server

import (
	"encoding/json"
	"errors"
	"fmt"
	"slices"
	"strconv"
	"strings"
	"time"

	"tracks/merged/pmt"
)

// Versions says which version a tile's bytes belong to: the `v` a client
// must put on its URL to have them cached for good.
//
// settled is false when the bytes may be newer than the version says, so a
// matching `v` is served but must not be cached for good (CellManifest
// explains when). It is given the request's snapshot because a version has
// to come from the same moment as the archives the tile is read from.
type Versions interface {
	Version(snap *pmt.Snapshot, z uint8, x, y uint32) (v string, settled bool)
}

// ArchiveMtimes is the version the backend's map_store.merged_version() gives,
// computed from the same files the tile is read from: each archive's mtime
// in whole seconds, "-"-joined in join order, 0 for a missing one (§8). The
// browser gets its `v` from /api/tiles/version, which still runs that Python,
// so the two have to agree to the character. It is always settled: the
// version is read off the very files the bytes come from.
type ArchiveMtimes struct{}

// Version is the one version every tile has.
func (ArchiveMtimes) Version(snap *pmt.Snapshot, _ uint8, _, _ uint32) (string, bool) {
	return snap.Versions(), true
}

// ManifestFile is the per-cell versions manifest the backend writes beside
// the archives (docs/merged-tiles-versions.md).
const ManifestFile = "tile-versions.json"

// ManifestSidecar is the manifest as a store sidecar: read in the same round
// as the archives, before them (pmt.Store.refreshLocked says why), and held
// in each snapshot as a *manifest, or nil when it is missing, unreadable, or
// of a schema this server does not know.
func ManifestSidecar() pmt.Sidecar {
	return pmt.Sidecar{Name: ManifestFile, Parse: parseManifest, MaxBytes: 32 << 20, Key: manifestKey}
}

// manifestKey is the part of the manifest that changes tiles' bytes, for the
// snapshot's key and so for every joined tile's cache key: the regions with
// an installed pack, which decide whether the overlay's landuse is in a tile
// (packedLanduse). A change to them must never be answered from tiles
// joined under the old list. Nothing else in the manifest changes a byte, so
// a manifest that only moves versions keeps the tiles already built. "" with
// no regions, so the key is the archives' alone, as before packs existed.
// JSON, because a region's name could hold any separator.
func manifestKey(value any) string {
	m, _ := value.(*manifest)
	if m == nil || len(m.regions) == 0 {
		return ""
	}
	b, _ := json.Marshal(m.regions)
	return "publiclands=" + string(b)
}

type manifest struct {
	cellZoom uint8
	low, def string
	cells    map[uint64]string // x<<32 | y of the cell_zoom tile
	// archives is which file each archive was when the versions were
	// computed, by file name ("master_overlay.pmtiles"); an archive that was
	// missing then is not in it. nil when the manifest has no record, which
	// only a backend from before it writes (settledUnder).
	archives map[string]archiveID
	// regions is `publiclands.regions`, the regions whose public-lands pack
	// is installed: sorted, without repeats or empty names, empty for none
	// (packRegions).
	regions []string
}

// listed says whether region is one of the manifest's regions with a pack.
func (m *manifest) listed(region []byte) bool {
	for _, r := range m.regions {
		if string(region) == r {
			return true
		}
	}
	return false
}

// archiveID is an archive file as the backend records it: the three fields
// of its stat that an atomic replace always changes (a rename is a new
// inode) and a chown or chmod never does.
type archiveID struct {
	ino     uint64
	size    int64
	mtimeNs int64
}

func archiveIDOf(id pmt.Identity) archiveID {
	return archiveID{ino: id.Ino, size: id.Size, mtimeNs: id.MtimeSec*1e9 + id.MtimeNsec}
}

func cellKey(x, y uint32) uint64 { return uint64(x)<<32 | uint64(y) }

// parseManifest is strict on purpose: a file this server does not fully
// understand is treated as missing, which sends every tile back to
// ArchiveMtimes, the version the backend serves when there is no manifest.
// Guessing at part of one would hand out versions the backend never did.
func parseManifest(data []byte) (any, error) {
	var doc struct {
		Schema   *int              `json:"schema"`
		CellZoom *int              `json:"cell_zoom"`
		Low      string            `json:"low"`
		Default  string            `json:"default"`
		Cells    map[string]string `json:"cells"`
		Archives map[string]*struct {
			Ino     *uint64 `json:"ino"`
			Size    *int64  `json:"size"`
			MtimeNs *int64  `json:"mtime_ns"`
		} `json:"archives"`
		Publiclands json.RawMessage `json:"publiclands"`
	}
	if err := json.Unmarshal(data, &doc); err != nil {
		return nil, err
	}
	if doc.Schema == nil || *doc.Schema != 1 {
		return nil, errors.New("not schema 1")
	}
	if doc.CellZoom == nil || *doc.CellZoom < 0 || *doc.CellZoom > MaxZoom {
		return nil, errors.New("no usable cell_zoom")
	}
	if doc.Low == "" || doc.Default == "" {
		return nil, errors.New("no low or default version")
	}
	m := &manifest{cellZoom: uint8(*doc.CellZoom), low: doc.Low, def: doc.Default,
		cells: make(map[uint64]string, len(doc.Cells))}
	n := uint64(1) << m.cellZoom
	for k, v := range doc.Cells {
		xs, ys, ok := strings.Cut(k, "/")
		x, ex := strconv.ParseUint(xs, 10, 32)
		y, ey := strconv.ParseUint(ys, 10, 32)
		if !ok || ex != nil || ey != nil || x >= n || y >= n || v == "" {
			return nil, fmt.Errorf("bad cell %q", k)
		}
		m.cells[cellKey(uint32(x), uint32(y))] = v
	}
	if doc.Archives != nil {
		m.archives = make(map[string]archiveID, len(doc.Archives))
		for name, a := range doc.Archives {
			if a == nil || a.Ino == nil || a.Size == nil || a.MtimeNs == nil {
				return nil, fmt.Errorf("bad archive record %q", name)
			}
			m.archives[name] = archiveID{ino: *a.Ino, size: *a.Size, mtimeNs: *a.MtimeNs}
		}
	}
	m.regions = packRegions(doc.Publiclands)
	return m, nil
}

// packRegions is the manifest's `publiclands.regions` (docs/merged-tiles-
// versions.md): the regions whose public-lands pack is installed, sorted,
// without repeats or empty names. Absent means none, so an older manifest
// lists none.
//
// A field of any other shape also means none, while the rest of the file is
// used: an exception to parseManifest's strictness, on purpose. That
// strictness protects the versions, and the regions are not versions. They
// only decide whether a tile carries an overlay layer that the style hides
// anyway (packedLanduse), so reading them as none costs bytes and draws the
// same map. Rejecting the file would cost the map: every per-cell `v` the
// backend hands out would then be refused.
func packRegions(raw json.RawMessage) []string {
	var field struct {
		Regions []string `json:"regions"`
	}
	if len(raw) == 0 || json.Unmarshal(raw, &field) != nil {
		return nil
	}
	out := make([]string, 0, len(field.Regions))
	for _, r := range field.Regions {
		if r != "" {
			out = append(out, r)
		}
	}
	slices.Sort(out)
	return slices.Compact(out)
}

// version is the manifest's version for z/x/y: the cell_zoom ancestor's
// entry, or default, at and past cell_zoom; low below it.
func (m *manifest) version(z uint8, x, y uint32) string {
	if z < m.cellZoom {
		return m.low
	}
	d := z - m.cellZoom
	if v, ok := m.cells[cellKey(x>>d, y>>d)]; ok {
		return v
	}
	return m.def
}

// CellManifest is the version per z8 cell from the backend's manifest, so
// that an area build moves only the versions of the cells it touches. With
// no usable manifest in the snapshot it is ArchiveMtimes: the backend
// removes the file when it cannot compute it, precisely because the
// versions in it may be stale, and then hands out map_store.merged_version()
// again; a manifest read earlier is never used once the file is gone.
type CellManifest struct{}

// Version is the tile's version in the snapshot's manifest, and whether
// every archive the tile reads is the file that manifest describes.
func (CellManifest) Version(snap *pmt.Snapshot, z uint8, x, y uint32) (string, bool) {
	side, ident := snap.Sidecar()
	m, _ := side.(*manifest)
	if m == nil {
		return ArchiveMtimes{}.Version(snap, z, x, y)
	}
	return m.version(z, x, y), settledUnder(snap, m, ident.Mtime(), z)
}

// settledUnder says whether a tile's bytes can be cached for good under a
// version from manifest m, written at written.
//
// Correctness decision: the backend renames an archive into place first and
// rewrites the manifest a moment later (map_store.write_tile_versions). In
// between, this server serves the new bytes while the manifest still names
// the old versions. A tile fetched then under its old `v` would be cached as
// immutable for a year holding bytes that version never named, and an old
// version can be handed out again (a cell whose only area is removed returns
// to `default`, which it had before the area's first publish). So unless
// every archive this tile reads is the very file the manifest records, the
// matching `v` is served with no-cache instead: correct now, revalidated by
// ETag next time, never kept for good. A refusal (409) would be wrong here:
// the client's version is the current one as far as anything yet says.
//
//   - The record is inode, size and mtime in nanoseconds, from the same stat
//     this snapshot opened the archive with. A rename is always a new inode,
//     so a renamed-in archive never matches the record of the file before
//     it. Times are not compared: the obvious rule, "archive changed before
//     the manifest was written", has to read the archive's ctime (its mtime
//     can be long before the rename), and ctime also moves on chown and
//     chmod. The backend's entrypoint chowns /map-data on every start, and a
//     restore, a backup tool or an admin's chmod do the same; under that rule
//     each sent every tile to no-cache until the manifest was next rewritten.
//   - The backend stats the archives before it computes the versions, under
//     its manifest lock, so the record never names a file newer than the
//     versions describe. An archive renamed in while they are computed is
//     recorded as the file before it, mismatches here, and is no-cache until
//     the renamer's own write.
//   - An archive this tile reads that the record does not list, or one the
//     record lists that is missing here, is a mismatch too: the manifest was
//     computed with a different set of files. Missing on both sides matches.
//   - Only archives the tile reads count (those whose band starts at or below
//     z; the planet past z12 is counted although the detail archive may
//     replace it), so a places rebuild does not uncache the world below z4.
//   - An archive that failed to stat or open has no inode (pmt's sentinel)
//     and never matches.
//
// With no record at all, the manifest is from a backend older than it, and
// the rule is the one that backend was written for: while any archive the
// tile reads changed (pmt.Identity.Changed, the later of ctime and mtime)
// at or after the manifest's mtime, no-cache. "At or after" because file
// times have the kernel's tick as their grain; the manifest's mtime rather
// than its ctime, so a manifest restored with an old mtime errs towards
// no-cache. The current backend rewrites the manifest at every start, so this
// lasts until its first start.
func settledUnder(snap *pmt.Snapshot, m *manifest, written time.Time, z uint8) bool {
	for i, src := range Sources {
		if z < src.Lo {
			continue
		}
		id := snap.Identity(i)
		if m.archives == nil {
			if id.Present && !id.Changed().Before(written) {
				return false
			}
			continue
		}
		rec, listed := m.archives[src.Name+".pmtiles"]
		if !id.Present {
			if listed {
				return false
			}
			continue
		}
		if !listed || rec != archiveIDOf(id) {
			return false
		}
	}
	return true
}
