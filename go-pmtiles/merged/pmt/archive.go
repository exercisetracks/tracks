// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later

// Package pmt reads tiles out of PMTiles archives on local disk, keeping each
// archive open and its directories parsed between requests.
//
// This is the cost the audit's F6 measured in the Python: 22-50 ms of every
// cold tile went to re-reading and re-parsing the root and leaf directories on
// every call. Here the header and root directory are parsed once when an
// archive is opened, and leaf directories are kept in an LRU bounded in
// bytes, shared by every archive. The format itself comes from go-pmtiles,
// the library the tiles image's own server is built from, so the two cannot
// disagree about what an archive says.
package pmt

import (
	"bytes"
	"compress/gzip"
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"os"
	"sync/atomic"

	"github.com/protomaps/go-pmtiles/pmtiles"

	"tracks/merged/lru"
)

// MaxTileBytes bounds a tile after gunzip. The archives are built on this
// server from public map data, so this is not a defence against a hostile
// file so much as a bound on what one corrupt tile can cost: without it, a
// gzip stream that inflates to gigabytes would take the process down with
// it, and every other tile with it.
const MaxTileBytes = 64 << 20

// maxDirectoryBytes bounds a directory after gunzip, for the same reason.
// The PMTiles writers keep the root under 16 KB and leaves to a few MB.
const maxDirectoryBytes = 64 << 20

// entryCost is what one parsed directory entry holds in memory: a
// pmtiles.EntryV3 is a uint64, a uint64 and two uint32s.
const entryCost = 24

var errCorrupt = errors.New("corrupt archive")

// dirKey names a leaf directory across every archive this process has open.
// The archive's id is unique per open, so a reopened archive never reads a
// directory parsed from the file it replaced.
type dirKey struct {
	archive uint64
	offset  uint64
}

// DirCache is the leaf-directory cache every archive shares.
type DirCache = lru.Cache[dirKey, []pmtiles.EntryV3]

// NewDirCache is a directory cache holding at most maxBytes of entries.
func NewDirCache(maxBytes int64) *DirCache {
	return lru.New[dirKey, []pmtiles.EntryV3](maxBytes)
}

var nextArchiveID atomic.Uint64

// Archive is one open PMTiles file. Its methods are safe for concurrent use:
// tiles are read with ReadAt (pread), which needs no shared file offset.
type Archive struct {
	id     uint64
	f      *os.File
	ident  Identity
	header pmtiles.HeaderV3
	root   []pmtiles.EntryV3
	dirs   *DirCache

	// refs counts the snapshots holding this archive. The file is closed when
	// the last one lets go, which is after the last request reading through
	// it has finished: an archive replaced mid-request is still readable by
	// that request, from the old inode.
	refs atomic.Int64
}

// openArchive opens path and reads its header and root directory. The file's
// identity is taken from the open descriptor, not from the path, so a
// replace between the stat and the open cannot pair a new file with an old
// identity.
func openArchive(path string, dirs *DirCache) (*Archive, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	a, err := readArchive(f, dirs)
	if err != nil {
		f.Close()
		return nil, fmt.Errorf("%s: %w", path, err)
	}
	return a, nil
}

func readArchive(f *os.File, dirs *DirCache) (*Archive, error) {
	info, err := f.Stat()
	if err != nil {
		return nil, err
	}
	buf := make([]byte, pmtiles.HeaderV3LenBytes)
	if _, err := f.ReadAt(buf, 0); err != nil {
		return nil, fmt.Errorf("%w: header: %v", errCorrupt, err)
	}
	header, err := pmtiles.DeserializeHeader(buf)
	if err != nil {
		return nil, fmt.Errorf("%w: %v", errCorrupt, err)
	}
	a := &Archive{
		id:     nextArchiveID.Add(1),
		f:      f,
		ident:  identityOf(info),
		header: header,
		dirs:   dirs,
	}
	a.root, err = a.readDirectory(header.RootOffset, header.RootLength)
	if err != nil {
		return nil, err
	}
	a.refs.Store(1)
	return a, nil
}

func (a *Archive) release() {
	if a.refs.Add(-1) == 0 {
		a.f.Close()
	}
}

func (a *Archive) retain() { a.refs.Add(1) }

// Identity is the identity the archive was opened with.
func (a *Archive) Identity() Identity { return a.ident }

// Tile returns the tile at z/x/y as stored, gunzipped when it starts with the
// gzip magic. The header's tile_compression is not consulted, as in the
// Python (docs/merged-tiles-spec.md §2): sniffing is what decides. nil means
// no tile: absent, zero-length, or gunzipping to nothing (§2, "Reading a
// tile"), which every caller treats alike.
func (a *Archive) Tile(z uint8, x, y uint32) ([]byte, error) {
	data, err := a.raw(z, x, y)
	if err != nil || len(data) == 0 {
		return nil, err
	}
	if len(data) >= 2 && data[0] == 0x1f && data[1] == 0x8b {
		data, err = gunzip(data, MaxTileBytes)
		if err != nil {
			return nil, fmt.Errorf("%w: tile %d/%d/%d: %v", errCorrupt, z, x, y, err)
		}
	}
	if len(data) == 0 {
		return nil, nil
	}
	return data, nil
}

// raw follows the root and up to three levels of leaves, as the PMTiles
// reader in the Python and go-pmtiles' own server both do.
func (a *Archive) raw(z uint8, x, y uint32) ([]byte, error) {
	id := pmtiles.ZxyToID(z, x, y)
	dir := a.root
	for depth := 0; depth <= 3; depth++ {
		entry, ok := pmtiles.FindTile(dir, id)
		if !ok {
			return nil, nil
		}
		if entry.RunLength > 0 {
			if entry.Length == 0 {
				return nil, nil
			}
			buf := make([]byte, entry.Length)
			if _, err := a.f.ReadAt(buf, int64(a.header.TileDataOffset+entry.Offset)); err != nil {
				return nil, fmt.Errorf("%w: tile data: %v", errCorrupt, err)
			}
			return buf, nil
		}
		off := a.header.LeafDirectoryOffset + entry.Offset
		key := dirKey{a.id, off}
		leaf, hit := a.dirs.Get(key)
		if !hit {
			var err error
			leaf, err = a.readDirectory(off, uint64(entry.Length))
			if err != nil {
				return nil, err
			}
			a.dirs.Add(key, leaf, int64(len(leaf))*entryCost+64)
		}
		dir = leaf
	}
	return nil, nil
}

func (a *Archive) readDirectory(off, length uint64) (entries []pmtiles.EntryV3, err error) {
	if length > maxDirectoryBytes {
		return nil, fmt.Errorf("%w: directory of %d bytes", errCorrupt, length)
	}
	buf := make([]byte, length)
	if _, err := a.f.ReadAt(buf, int64(off)); err != nil {
		return nil, fmt.Errorf("%w: directory: %v", errCorrupt, err)
	}
	switch a.header.InternalCompression {
	case pmtiles.Gzip:
		if buf, err = gunzip(buf, maxDirectoryBytes); err != nil {
			return nil, fmt.Errorf("%w: directory: %v", errCorrupt, err)
		}
	case pmtiles.NoCompression:
	default:
		return nil, fmt.Errorf("%w: internal compression %d is not supported", errCorrupt, a.header.InternalCompression)
	}
	// DeserializeEntries trusts its input: it ignores read errors and sizes
	// its slice from the first varint. Bound that count by the bytes there
	// are (every entry takes at least four), so a corrupt directory is an
	// error rather than a multi-gigabyte allocation, and catch the panics it
	// raises on anything else.
	n, k := binary.Uvarint(buf)
	if k <= 0 || n > uint64(len(buf))/4 {
		return nil, fmt.Errorf("%w: directory entry count", errCorrupt)
	}
	defer func() {
		if r := recover(); r != nil {
			entries, err = nil, fmt.Errorf("%w: directory: %v", errCorrupt, r)
		}
	}()
	return pmtiles.DeserializeEntries(bytes.NewBuffer(buf), pmtiles.NoCompression), nil
}

func gunzip(data []byte, limit int64) ([]byte, error) {
	zr, err := gzip.NewReader(bytes.NewReader(data))
	if err != nil {
		return nil, err
	}
	defer zr.Close()
	var out bytes.Buffer
	out.Grow(len(data) * 4)
	n, err := io.Copy(&out, io.LimitReader(zr, limit+1))
	if err != nil {
		return nil, err
	}
	if n > limit {
		return nil, fmt.Errorf("inflates past %d bytes", limit)
	}
	return out.Bytes(), nil
}
