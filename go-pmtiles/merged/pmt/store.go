// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later

package pmt

import (
	"errors"
	"fmt"
	"io"
	"io/fs"
	"log"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"syscall"
	"time"
)

// Identity says which file an archive is: an atomic replace (the only way the
// backend rewrites a master, tile_archives.merge) is a new inode with a new
// mtime, and either one changing means the open file is no longer the one at
// the path. Size is there for a rewrite in place that kept both, which
// nothing here does but a person copying files by hand might.
type Identity struct {
	Dev, Ino  uint64
	MtimeSec  int64
	MtimeNsec int64
	// Ctime is the inode's last change: a write, and on Linux's filesystems
	// also a rename. Nothing can set it back, unlike the mtime (Changed).
	CtimeSec  int64
	CtimeNsec int64
	Size      int64
	// Present is false for a missing file, and for anything at the path
	// that is not a regular file (the Python's is_file()).
	Present bool
}

func identityOf(info fs.FileInfo) Identity {
	if !info.Mode().IsRegular() {
		return Identity{}
	}
	id := Identity{Present: true, Size: info.Size()}
	if st, ok := info.Sys().(*syscall.Stat_t); ok {
		id.Dev, id.Ino = uint64(st.Dev), uint64(st.Ino)
		id.MtimeSec, id.MtimeNsec = st.Mtim.Sec, st.Mtim.Nsec
		id.CtimeSec, id.CtimeNsec = st.Ctim.Sec, st.Ctim.Nsec
	} else {
		t := info.ModTime()
		id.MtimeSec, id.MtimeNsec = t.Unix(), int64(t.Nanosecond())
		id.CtimeSec, id.CtimeNsec = id.MtimeSec, id.MtimeNsec
	}
	return id
}

// Mtime is the file's mtime.
func (id Identity) Mtime() time.Time { return time.Unix(id.MtimeSec, id.MtimeNsec) }

// Changed is when the file at the path last became what it is: the later of
// its mtime and its ctime. That is the moment it was renamed into place, not
// the moment its bytes were last written, which can be much earlier (a merge
// written for a minute before its rename, a download that keeps the server's
// mtime). The ctime is what moves on the rename; the mtime is kept for a
// platform without one. The ctime also moves on a chown or chmod, so this is
// not when the bytes changed, only an upper bound on it: the server uses it
// only for a manifest without an archive record (server.settledUnder).
func (id Identity) Changed() time.Time {
	m := time.Unix(id.MtimeSec, id.MtimeNsec)
	if c := time.Unix(id.CtimeSec, id.CtimeNsec); c.After(m) {
		return c
	}
	return m
}

// PythonMtime is the archive's mtime as the backend's map_store.merged_version()
// writes it: int(st_mtime), where st_mtime is the double CPython makes from
// sec + nsec * 1e-9. Truncating the seconds alone would differ from it for
// an mtime within a few hundred nanoseconds below a whole second, where the
// double rounds up to the next one, and the browser's `v` would then never
// match. 0 for a missing archive, as there.
func (id Identity) PythonMtime() int64 {
	if !id.Present {
		return 0
	}
	return int64(float64(id.MtimeSec) + float64(id.MtimeNsec)*1e-9)
}

func (id Identity) key() string {
	if !id.Present {
		return "-"
	}
	return fmt.Sprintf("%x.%x.%x.%x.%x", id.Dev, id.Ino, id.MtimeSec, id.MtimeNsec, id.Size)
}

// slot is one archive name's state in a snapshot: open, missing, or failed.
type slot struct {
	ident   Identity
	archive *Archive // nil when missing or failed
	err     error    // why it failed to open; a request that needs it is a 500
}

// Sidecar is a small file beside the archives that says something about
// them (the tile versions manifest, docs/merged-tiles-versions.md). It is
// read in the same round as the archives and held in the same snapshot, so a
// request sees the file and the archives from one moment.
type Sidecar struct {
	// Name is the file's name in the store's directory.
	Name string
	// Parse turns the file's bytes into what Snapshot.Sidecar returns. An
	// error is treated as no file: Snapshot.Sidecar gives nil.
	Parse func([]byte) (any, error)
	// MaxBytes bounds the read; a larger file is an error like any other.
	MaxBytes int64
	// Key is what of the parsed file changes tiles' bytes, as a string that
	// differs whenever that does, and is added to the snapshot's Key; ""
	// for nothing. It is given what Parse returned, or nil when there is no
	// usable file. A nil Key means the file never changes a tile.
	Key func(value any) string
}

// sideState is the sidecar in one snapshot: its identity (Present false when
// there is none) and its parsed value, nil when missing or unreadable.
type sideState struct {
	ident Identity
	value any
}

// Snapshot is every archive at one moment. A request takes one, reads all
// its tiles and its version from it, and releases it, so the version it
// checks and the bytes it serves always come from the same files even when
// an archive is replaced halfway through.
type Snapshot struct {
	slots []slot
	side  sideState
	key   string
	refs  atomic.Int64
}

// Sidecar is the store's sidecar as this snapshot read it, parsed, and its
// identity; nil when there is none, it could not be read, or it did not
// parse.
func (s *Snapshot) Sidecar() (any, Identity) { return s.side.value, s.side.ident }

// Archive is archive i (in the order the store was opened with), or nil when
// that file is missing. A missing archive contributes nothing, as in the
// Python; one that exists but would not open is an error.
func (s *Snapshot) Archive(i int) (*Archive, error) {
	sl := s.slots[i]
	return sl.archive, sl.err
}

// Identity is archive i's identity in this snapshot.
func (s *Snapshot) Identity(i int) Identity { return s.slots[i].ident }

// Key identifies every archive in the snapshot at once, with what of the
// sidecar changes tiles (Sidecar.Key): equal keys mean the same bytes for
// every tile, so it is what a cache of joined tiles is keyed on.
func (s *Snapshot) Key() string { return s.key }

// Release lets go of the snapshot. Every Acquire needs exactly one.
func (s *Snapshot) Release() {
	if s.refs.Add(-1) == 0 {
		for _, sl := range s.slots {
			if sl.archive != nil {
				sl.archive.release()
			}
		}
	}
}

// tryRetain takes a reference unless the snapshot has already been released
// for good. A count that has reached zero never comes back: its archives may
// be closed already.
func (s *Snapshot) tryRetain() bool {
	for {
		n := s.refs.Load()
		if n <= 0 {
			return false
		}
		if s.refs.CompareAndSwap(n, n+1) {
			return true
		}
	}
}

// Store keeps the current snapshot of a fixed list of archives in one
// directory, and replaces it when one of them changes on disk.
type Store struct {
	dir      string
	names    []string
	dirs     *DirCache
	side     Sidecar
	interval time.Duration

	cur       atomic.Pointer[Snapshot]
	lastCheck atomic.Int64 // UnixNano of the last stat round
	// refreshMu is held only while stat-ing and opening, by one goroutine at
	// a time. Requests never wait on it: one that finds a refresh due while
	// another is running serves from the current snapshot, which is at most
	// one interval old anyway.
	refreshMu sync.Mutex

	// Now is the clock, replaceable by tests.
	Now func() time.Time
	// Logf reports a sidecar that exists but cannot be used, once per
	// change of the file.
	Logf func(format string, args ...any)
}

// StatInterval is how often the archives are re-stat'ed at most. A replaced
// archive is therefore served for up to this long after the replace; a
// request whose `v` names the new version forces a check at once instead
// (server.Handler), so that window never turns into a refusal.
const StatInterval = time.Second

// Open is a store over dir/name.pmtiles for each name, opened now.
func Open(dir string, names []string, dirs *DirCache) *Store {
	return OpenWithSidecar(dir, names, dirs, Sidecar{})
}

// OpenWithSidecar is Open, also reading side (when its Name is set) in every
// round, at the same cadence and reloaded on the same changes as an archive.
func OpenWithSidecar(dir string, names []string, dirs *DirCache, side Sidecar) *Store {
	s := &Store{dir: dir, names: names, dirs: dirs, side: side, interval: StatInterval,
		Now: time.Now, Logf: log.Printf}
	empty := &Snapshot{slots: make([]slot, len(names))}
	empty.refs.Store(1)
	s.cur.Store(empty)
	s.Refresh()
	return s
}

// Acquire is the current snapshot, re-stat'ing the archives first if the
// last check is more than StatInterval old.
func (s *Store) Acquire() *Snapshot {
	now := s.Now().UnixNano()
	if now-s.lastCheck.Load() >= int64(s.interval) && s.refreshMu.TryLock() {
		s.refreshLocked(now)
		s.refreshMu.Unlock()
	}
	for {
		snap := s.cur.Load()
		if snap.tryRetain() {
			return snap
		}
		// Replaced and released between the load and the retain: the new
		// one is already in place, so the next load finds it.
	}
}

// Refresh re-stats every archive now and reopens those that changed.
func (s *Store) Refresh() {
	s.refreshMu.Lock()
	defer s.refreshMu.Unlock()
	s.refreshLocked(s.Now().UnixNano())
}

func (s *Store) refreshLocked(now int64) {
	s.lastCheck.Store(now)
	old := s.cur.Load()
	// The sidecar is read before the archives, never after. The backend
	// renames an archive into place and then rewrites the manifest that
	// describes it, so a manifest seen here was written after any archive
	// rename it describes, and the archive stats that follow see that
	// rename. Read the other way round, a round could pair the old archive
	// with the new manifest, and serve the old bytes under the new version.
	side, sideChanged := s.readSidecar(old.side)
	changed := sideChanged
	slots := make([]slot, len(s.names))
	for i, name := range s.names {
		path := filepath.Join(s.dir, name+".pmtiles")
		prev := old.slots[i]
		info, err := os.Stat(path)
		if err != nil && !errors.Is(err, fs.ErrNotExist) {
			// Unreadable for some other reason (permissions, I/O): report it
			// on the tiles that need it rather than treating it as missing,
			// which would quietly serve a map without that archive.
			slots[i] = slot{ident: Identity{Present: true}, err: err}
			changed = changed || prev.err == nil || prev.err.Error() != err.Error()
			continue
		}
		ident := Identity{}
		if err == nil {
			ident = identityOf(info)
		}
		// Unchanged: keep it as it was, open, missing or failed. A file that
		// failed to open is not retried until it changes, so a corrupt
		// archive costs one attempt, not one a second.
		if ident == prev.ident {
			slots[i] = prev
			continue
		}
		changed = true
		if !ident.Present {
			slots[i] = slot{}
			continue
		}
		a, err := openArchive(path, s.dirs)
		if err != nil {
			slots[i] = slot{ident: ident, err: err}
			continue
		}
		// What is recorded is the identity of the file actually opened, from
		// its descriptor. If the path was replaced between the stat and the
		// open, the next round's stat differs from it and opens again.
		slots[i] = slot{ident: a.ident, archive: a}
	}
	if !changed && old.key != "" {
		return
	}
	for i := range slots {
		if a := slots[i].archive; a != nil && a == old.slots[i].archive {
			a.retain() // carried over: the new snapshot holds it too
		}
	}
	// The key is the archives', and the part of the sidecar that changes
	// tiles' bytes (Sidecar.Key: the manifest's public-lands regions). A new
	// manifest that changes only versions keeps the built tiles cached
	// across it; one that changes what a tile holds makes every key new, as
	// a replaced archive does.
	key := snapshotKey(slots)
	if s.side.Key != nil {
		if k := s.side.Key(side.value); k != "" {
			key += "|" + k
		}
	}
	next := &Snapshot{slots: slots, side: side, key: key}
	next.refs.Store(1)
	s.cur.Store(next)
	old.Release()
}

// readSidecar is the sidecar now: prev when the file at its path is the one
// prev was read from, else read and parsed afresh. The identity recorded is
// the open descriptor's, as for an archive, so a file replaced between the
// stat and the open is read again next round. A partial read cannot happen:
// the backend renames a whole file into place, and an open descriptor keeps
// the file it opened.
func (s *Store) readSidecar(prev sideState) (sideState, bool) {
	if s.side.Name == "" {
		return sideState{}, false
	}
	path := filepath.Join(s.dir, s.side.Name)
	info, err := os.Stat(path)
	ident := Identity{}
	if err == nil {
		ident = identityOf(info)
	} else if !errors.Is(err, fs.ErrNotExist) {
		// Unreadable for some other reason: unusable, like a file that does
		// not parse. This sentinel keeps it from being retried and logged
		// every second while the stat keeps failing the same way.
		ident = Identity{Present: true}
		if prev.ident == ident {
			return prev, false
		}
		s.Logf("%s cannot be read, so it is treated as missing: %v", path, err)
		return sideState{ident: ident}, true
	}
	if ident == prev.ident {
		// Unchanged, usable or not: a file that would not parse is not read
		// again until it changes.
		return prev, false
	}
	if !ident.Present {
		return sideState{}, true
	}
	next, err := s.loadSidecar(path, ident)
	if err != nil {
		s.Logf("%s is not usable, so it is treated as missing: %v", path, err)
	}
	return next, true
}

// loadSidecar reads and parses the sidecar at path. On an error the value is
// nil and the identity is the one that failed, so it is not retried until the
// file changes.
func (s *Store) loadSidecar(path string, statIdent Identity) (sideState, error) {
	f, err := os.Open(path)
	if err != nil {
		return sideState{ident: statIdent}, err
	}
	defer f.Close()
	info, err := f.Stat()
	if err != nil {
		return sideState{ident: statIdent}, err
	}
	st := sideState{ident: identityOf(info)}
	if !st.ident.Present {
		return sideState{ident: statIdent}, errors.New("not a regular file")
	}
	limit := s.side.MaxBytes
	if limit <= 0 {
		limit = 16 << 20
	}
	data, err := io.ReadAll(io.LimitReader(f, limit+1))
	if err != nil {
		return sideState{ident: st.ident}, err
	}
	if int64(len(data)) > limit {
		return sideState{ident: st.ident}, fmt.Errorf("larger than %d bytes", limit)
	}
	v, err := s.side.Parse(data)
	if err != nil {
		return sideState{ident: st.ident}, err
	}
	st.value = v
	return st, nil
}

func snapshotKey(slots []slot) string {
	keys := make([]string, len(slots))
	for i := range slots {
		keys[i] = slots[i].ident.key()
	}
	return strings.Join(keys, "|")
}

// Versions is each archive's PythonMtime in this snapshot, "-"-joined in the
// store's order: what map_store.merged_version() returns for the same files.
func (s *Snapshot) Versions() string {
	parts := make([]string, len(s.slots))
	for i, sl := range s.slots {
		parts[i] = strconv.FormatInt(sl.ident.PythonMtime(), 10)
	}
	return strings.Join(parts, "-")
}
