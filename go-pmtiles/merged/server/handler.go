// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later

package server

import (
	"bytes"
	"compress/gzip"
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"log"
	"net/http"
	"strconv"
	"strings"
	"sync"

	"tracks/merged/lru"
	"tracks/merged/pmt"
)

// The HTTP side: GET /tiles/merged/{z}/{x}/{y}.mvt[?v=…], the path the
// backend serves today once Caddy has replaced /api/ with / (spec §1).
//
// The sign-in is checked in front of this server, not in it: Caddy asks the
// backend's /auth/check before it passes on any tile under /api/tiles
// (caddy/Caddyfile, the signed-in snippet), so this server knows nothing of
// accounts and must be reachable only through Caddy, which is why the
// all-in-one image binds it to loopback. The archives are OpenStreetMap and
// public-domain data, but which areas they cover is roughly where the
// household lives. What bounds the cost of a request is the zoom range, the
// x/y range check, and the caches: a tile costs at most a few archive reads
// and, above z12, one decode, cut and encode, and the result is kept.

const (
	// Private: every tile is fetched with a sign-in, and `public` would let
	// a shared cache in front of Tracks hand one to requests without it.
	immutable = "private, max-age=31536000, immutable"
	noCache   = "no-cache"
	noStore   = "no-store"
	mvtType   = "application/vnd.mapbox-vector-tile"
)

type tileKey struct {
	snap string
	z    uint8
	x, y uint32
}

// tileEntry is a built tile: gzipped bytes and their ETag, or none (gz nil),
// which is cached as well because finding nothing costs the same reads as
// finding something.
type tileEntry struct {
	gz   []byte
	etag string
}

// Handler serves merged tiles and /healthz.
type Handler struct {
	store    *pmt.Store
	versions Versions
	tiles    *lru.Cache[tileKey, tileEntry]
	// Logf reports failures (the 500s). Replaceable by tests.
	Logf func(format string, args ...any)
}

// New is a handler over store, with a tile cache of at most tileCacheBytes
// (0 for none).
func New(store *pmt.Store, versions Versions, tileCacheBytes int64) *Handler {
	return &Handler{
		store:    store,
		versions: versions,
		tiles:    lru.New[tileKey, tileEntry](tileCacheBytes),
		Logf:     log.Printf,
	}
}

func (h *Handler) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	switch {
	case r.URL.Path == "/healthz":
		w.Header().Set("Content-Type", "text/plain; charset=utf-8")
		w.Header().Set("Cache-Control", noStore)
		fmt.Fprintln(w, "ok")
	case strings.HasPrefix(r.URL.Path, "/tiles/merged/"):
		h.serveTile(w, r)
	default:
		http.NotFound(w, r)
	}
}

func plain(w http.ResponseWriter, status int, msg string) {
	w.Header().Set("Content-Type", "text/plain; charset=utf-8")
	w.Header().Set("Cache-Control", noStore)
	w.WriteHeader(status)
	fmt.Fprintln(w, msg)
}

// parsePath splits /tiles/merged/{z}/{x}/{y}.mvt the way FastAPI's route
// does: three non-empty segments, the last ending in .mvt. ok is false for a
// path the route does not match (404); err for one it matches whose numbers
// do not parse (422, as FastAPI answers).
func parsePath(p string) (z, x, y int, ok bool, err error) {
	rest := strings.TrimPrefix(p, "/tiles/merged/")
	parts := strings.Split(rest, "/")
	if len(parts) != 3 || !strings.HasSuffix(parts[2], ".mvt") {
		return 0, 0, 0, false, nil
	}
	parts[2] = strings.TrimSuffix(parts[2], ".mvt")
	nums := [3]int{}
	for i, s := range parts {
		if s == "" {
			return 0, 0, 0, false, nil
		}
		n, e := strconv.Atoi(s)
		if e != nil {
			err = e
		}
		nums[i] = n
	}
	return nums[0], nums[1], nums[2], true, err
}

func (h *Handler) serveTile(w http.ResponseWriter, r *http.Request) {
	z, x, y, ok, err := parsePath(r.URL.Path)
	if !ok {
		http.NotFound(w, r)
		return
	}
	if r.Method != http.MethodGet {
		// Only GET is routed in the Python too: HEAD there is a 405.
		w.Header().Set("Allow", http.MethodGet)
		plain(w, http.StatusMethodNotAllowed, "method not allowed")
		return
	}
	if err != nil {
		plain(w, http.StatusUnprocessableEntity, "z, x and y must be integers")
		return
	}
	// Starlette's query dict keeps the last of repeated keys.
	var v string
	if vs := r.URL.Query()["v"]; len(vs) > 0 {
		v = vs[len(vs)-1]
	}
	cache := noCache
	if v != "" {
		cache = immutable
	}

	if z < 0 || z > MaxZoom {
		// Empty at every version, so the Python's 204, cached by its rule,
		// is safe as it is (§7).
		w.Header().Set("Cache-Control", cache)
		w.WriteHeader(http.StatusNoContent)
		return
	}
	// Deviation: the Python answers 500 past the grid and serves some other
	// tile for a negative x or y (Suspected bugs 1, 2). Neither is a tile.
	if n := 1 << z; x < 0 || y < 0 || x >= n || y >= n {
		plain(w, http.StatusBadRequest, fmt.Sprintf("x and y must be in [0, %d) at z%d", n, z))
		return
	}

	snap := h.store.Acquire()
	defer func() { snap.Release() }()
	zz, xx, yy := uint8(z), uint32(x), uint32(y)

	cur, settled := h.versions.Version(snap, zz, xx, yy)
	if v != "" && v != cur {
		// The archives or the manifest may have been replaced since the
		// last stat, and the client learned the new version from the
		// backend first: look again before refusing it.
		snap.Release()
		h.store.Refresh()
		snap = h.store.Acquire()
		cur, settled = h.versions.Version(snap, zz, xx, yy)
		if v != cur {
			// Deviation: the Python serves the current bytes under any `v`,
			// cached for a year (Suspected bugs 3), so a browser holding a
			// stale version keeps a tile the version never named.
			//
			// A 409 is safe to send: nothing caches it (no-store), and
			// MapLibre takes it as a failed tile, not an empty one, so it
			// keeps nothing for that URL. The web map takes a 409 as its cue
			// to re-read /api/tiles/version at once (useRegionDownload's
			// version watcher, throttled to one check every few seconds) and
			// to move the tile to its new URL, whose request succeeds. A
			// stale client sees a blank tile for about one round trip, never
			// a wrong one kept for a year.
			plain(w, http.StatusConflict, "stale tile version; current is "+cur)
			return
		}
	}

	if v != "" && !settled {
		// The manifest has not caught up with an archive this tile reads
		// (settledUnder): serve the bytes, but let nothing keep them.
		cache = noCache
	}

	entry, err := h.lookup(snap, zz, xx, yy)
	if err != nil {
		h.Logf("merged tile %d/%d/%d: %v", z, x, y, err)
		plain(w, http.StatusInternalServerError, "internal server error")
		return
	}
	hd := w.Header()
	hd.Set("Cache-Control", cache)
	if entry.gz == nil {
		w.WriteHeader(http.StatusNoContent)
		return
	}
	hd.Set("ETag", entry.etag)
	if matchesETag(r.Header.Get("If-None-Match"), entry.etag) {
		w.WriteHeader(http.StatusNotModified)
		return
	}
	hd.Set("Content-Type", mvtType)
	// Always gzip, whatever Accept-Encoding says, as the Python does (§8):
	// every client of this URL is a browser, and Caddy passes a body that
	// already has a Content-Encoding through as it is.
	hd.Set("Content-Encoding", "gzip")
	hd.Set("Content-Length", strconv.Itoa(len(entry.gz)))
	w.WriteHeader(http.StatusOK)
	w.Write(entry.gz)
}

// matchesETag is If-None-Match's weak comparison (RFC 9110 §13.1.2): any
// listed tag equal to ours once W/ is set aside, or *.
func matchesETag(header, etag string) bool {
	if header == "" {
		return false
	}
	for _, t := range strings.Split(header, ",") {
		t = strings.TrimSpace(t)
		if t == "*" || strings.TrimPrefix(t, "W/") == etag {
			return true
		}
	}
	return false
}

func (h *Handler) lookup(snap *pmt.Snapshot, z uint8, x, y uint32) (entry tileEntry, err error) {
	key := tileKey{snap.Key(), z, x, y}
	if e, ok := h.tiles.Get(key); ok {
		return e, nil
	}
	defer func() {
		// A bug in the cut must cost one tile, not the connection: net/http
		// would otherwise drop it without a status.
		if p := recover(); p != nil {
			err = fmt.Errorf("panic: %v", p)
		}
	}()
	body, err := Join(snap, z, x, y)
	if err != nil {
		return tileEntry{}, err
	}
	if body != nil {
		entry.gz = gzipBytes(body)
		sum := sha256.Sum256(entry.gz)
		entry.etag = `"` + hex.EncodeToString(sum[:16]) + `"`
	}
	h.tiles.Add(key, entry, int64(len(entry.gz)+len(key.snap)+128))
	return entry, nil
}

var gzipPool = sync.Pool{New: func() any {
	zw, _ := gzip.NewWriterLevel(nil, 6)
	return zw
}}

// gzipBytes is gzip.compress(body, compresslevel=6), the Python's level
// (§6). The header carries no name and no mtime, so the same body always
// gives the same bytes, which is what makes the ETag a strong one.
func gzipBytes(body []byte) []byte {
	var buf bytes.Buffer
	buf.Grow(len(body)/3 + 64)
	zw := gzipPool.Get().(*gzip.Writer)
	zw.Reset(&buf)
	zw.Write(body)
	zw.Close()
	gzipPool.Put(zw)
	return buf.Bytes()
}
