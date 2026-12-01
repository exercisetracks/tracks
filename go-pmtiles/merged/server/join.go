// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later

// Package server joins the archives' tiles into one merged tile and serves
// it over HTTP. The rules are the Python's (backend/app/services/
// merged_tiles.py, since removed; commit 12f5e8d still has it), as
// docs/merged-tiles-spec.md writes them down; where this server departs
// from them on purpose, that file's "Go server deviations" section says so
// and why.
package server

import (
	"tracks/merged/mvt"
	"tracks/merged/pmt"
)

// Source is one archive of the merged tile: its file name, the prefix its
// layers are renamed with, and the zooms it is read at natively.
type Source struct {
	Name   string
	Prefix string
	Lo, Hi uint8
}

// Sources are the seven archives in join order (§2): the Python's six
// (mt:60-67), then the public-lands packs (§10). The zoom bands are fixed
// here, not read from the archives' headers: an archive that has a tile
// outside its band is never asked for it.
//
// The order is also the order of the parts of the fallback version (§8),
// which has to match the backend's map_store.MERGED_ARCHIVES to the
// character. That is why the packs come last: appended, they left the six
// parts before them where they were.
var Sources = []Source{
	{"planet_basemap", "", 0, 12},
	{"master_basemap_detail", "", 13, 15},
	// From z4, not the Python's z6: the overlay is built from z4 now, its
	// z4-5 tiles holding only landuse (docs/public-lands-plan.md).
	{"master_overlay", "ov_", 4, 15},
	{"master_routes", "rt_", 3, 12},
	{"master_contours", "ct_", 9, 12},
	{"master_pois", "po_", 4, 13},
	{"master_publiclands", "pl_", 4, 12},
}

const (
	planet  = 0
	detail  = 1
	overlay = 2
)

// MaxZoom is the merged source's last zoom (mt:71), the basemap's. MapLibre
// overzooms z15 itself past it.
const MaxZoom = 15

// SourceNames is Sources' file names, in order, for opening the store.
func SourceNames() []string {
	names := make([]string, len(Sources))
	for i, s := range Sources {
		names[i] = s.Name
	}
	return names
}

// Join is the merged tile at z/x/y from snap, ungzipped; nil when no archive
// has anything there (§6). z, x and y are already in range.
func Join(snap *pmt.Snapshot, z uint8, x, y uint32) ([]byte, error) {
	var body []byte
	var detailTile []byte
	if z > Sources[planet].Hi {
		// Past z12 the basemap is the detail archive's, which only covers
		// downloaded areas; elsewhere the planet's z12 is cut down so the map
		// is not blank. Never both, or roads would draw twice (§4).
		var err error
		if detailTile, err = tile(snap, detail, z, x, y); err != nil {
			return nil, err
		}
	}
	packed := packedLanduse(snap)
	for i, src := range Sources {
		if i == planet && len(detailTile) > 0 {
			continue
		}
		if i == detail {
			// Read once above; it is native at every zoom it is read at.
			if len(detailTile) > 0 {
				body = append(body, detailTile...)
			}
			continue
		}
		var drop func(name, layer []byte) bool
		if i == overlay {
			drop = packed
		}
		var err error
		if body, err = appendPart(body, snap, i, src, z, x, y, drop); err != nil {
			return nil, err
		}
	}
	if len(body) == 0 {
		return nil, nil
	}
	return body, nil
}

// appendPart is one archive's share of the tile (mt:263-276): nothing below
// its band, its own tile renamed inside it, and its last zoom's tile cut down
// above it. A tile the archive has above its band is ignored. Inside the
// band, the layers drop is true for are left out (nil leaves out none); a cut
// leaves out nothing, and no archive with a drop rule is ever cut.
func appendPart(dst []byte, snap *pmt.Snapshot, i int, src Source, z uint8, x, y uint32,
	drop func(name, layer []byte) bool) ([]byte, error) {
	if z < src.Lo {
		return dst, nil
	}
	if z <= src.Hi {
		raw, err := tile(snap, i, z, x, y)
		if err != nil || raw == nil {
			return dst, err
		}
		return mvt.AppendRenamedWithout(dst, raw, src.Prefix, drop)
	}
	dz := z - src.Hi
	parent, err := tile(snap, i, src.Hi, x>>dz, y>>dz)
	if err != nil || parent == nil {
		return dst, err
	}
	cx := int(x - (x>>dz)<<dz)
	cy := int(y - (y>>dz)<<dz)
	return mvt.AppendOverzoom(dst, parent, src.Prefix, int(dz), cx, cy)
}

// packedLanduse is the rule that leaves the overlay's `landuse` layer out of
// a tile when the installed public-lands packs draw all of it (§10), or nil
// when the snapshot's manifest lists no region with a pack.
//
// Why: an area's overlay holds its public lands clipped to the area's ground,
// and a region's pack holds all of them, unclipped. Where a region's pack is
// installed it is the only source of that region's public lands; the style
// hides every overlay feature whose `region` the manifest lists
// (`!(region in regions)`), and shows the pack's. The browser cannot choose
// between the two any other way: MapLibre's `within` is false for every
// polygon, an area's ground is a polygon rather than whole cells, and the
// overlay's features carry no id to deduplicate by
// (docs/public-lands-plan.md, "Why the design is what it is"). So a layer
// whose every feature is in a listed region is bytes no one draws, and is
// left out. A layer with any other feature, untagged or in a region without a
// pack, is kept whole and passed through byte for byte: the style's filter
// hides its packed features, and cutting them out here would mean decoding
// and re-encoding the layer, which the in-band path exists not to do. Leaving
// a layer out therefore never changes what is drawn; it only saves the bytes.
//
// The rule reads the regions from the same snapshot as the archives, and a
// change to them gives the snapshot a new key (ManifestSidecar), so no tile
// joined under the old list is served under the new one.
func packedLanduse(snap *pmt.Snapshot) func(name, layer []byte) bool {
	side, _ := snap.Sidecar()
	m, _ := side.(*manifest)
	if m == nil || len(m.regions) == 0 {
		return nil
	}
	return func(name, layer []byte) bool {
		return string(name) == "landuse" && mvt.EveryFeatureTagged(layer, "region", m.listed)
	}
}

func tile(snap *pmt.Snapshot, i int, z uint8, x, y uint32) ([]byte, error) {
	a, err := snap.Archive(i)
	if err != nil || a == nil {
		return nil, err
	}
	return a.Tile(z, x, y)
}
