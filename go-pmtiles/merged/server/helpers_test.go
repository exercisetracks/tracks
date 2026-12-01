// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later

package server

import (
	"bytes"
	"compress/gzip"
	"encoding/binary"
	"fmt"
	"io"
	"math"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"testing"
	"time"

	"tracks/merged/pmt"
)

// The tests' own reading of a served tile. It is written apart from package
// mvt on purpose: a test that decoded with the code under test would agree
// with any mistake that code makes.

const specDir = "../../../spec/merged-tiles"

// goldenVersion is the version the golden capture's "versioned" case
// carries; fixtureArchives sets the copies' mtimes so that it is current.
const goldenVersion = "1700000000-0-1700000001-0-0-0-0"

var goldenMtimes = map[string]int64{"planet_basemap": 1700000000, "master_overlay": 1700000001}

// fixtureArchives copies the synthetic archives into a fresh directory, with
// mtimes that make goldenVersion the current version.
func fixtureArchives(t testing.TB) string {
	t.Helper()
	dir := t.TempDir()
	for _, s := range Sources {
		data, err := os.ReadFile(filepath.Join(specDir, "archives", s.Name+".pmtiles"))
		if err != nil {
			t.Fatal(err)
		}
		p := filepath.Join(dir, s.Name+".pmtiles")
		if err := os.WriteFile(p, data, 0o644); err != nil {
			t.Fatal(err)
		}
		mt := time.Unix(goldenMtimes[s.Name], 0)
		if err := os.Chtimes(p, mt, mt); err != nil {
			t.Fatal(err)
		}
	}
	return dir
}

// newTestHandler is the handler main builds: per-cell versions from the
// manifest, if dir has one. The fixture directory has none, so the goldens,
// whose `v` is the backend's map_store.merged_version(), are answered through the
// fallback to the archives' mtimes, which is what an install without a
// manifest gets.
func newTestHandler(t testing.TB, dir string, cacheBytes int64) (*Handler, *pmt.Store) {
	t.Helper()
	store := pmt.OpenWithSidecar(dir, SourceNames(), pmt.NewDirCache(1<<20), ManifestSidecar())
	store.Logf = t.Logf
	h := New(store, CellManifest{}, cacheBytes)
	h.Logf = t.Logf
	return h, store
}

func get(h http.Handler, path string, header ...string) *httptest.ResponseRecorder {
	req := httptest.NewRequest(http.MethodGet, path, nil)
	for i := 0; i+1 < len(header); i += 2 {
		req.Header.Set(header[i], header[i+1])
	}
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	return rec
}

func gunzipBody(t testing.TB, b []byte) []byte {
	t.Helper()
	zr, err := gzip.NewReader(bytes.NewReader(b))
	if err != nil {
		t.Fatalf("body is not gzip: %v", err)
	}
	out, err := io.ReadAll(zr)
	if err != nil {
		t.Fatal(err)
	}
	return out
}

type tLayer struct {
	name     string
	version  uint64
	extent   uint64
	raw      []byte
	features []tFeature
}

type tFeature struct {
	id    *uint64
	typ   uint64
	cmds  []uint32
	props map[string]any
	types map[string]string
}

var valueFields = map[uint64]string{1: "string_value", 2: "float_value", 3: "double_value",
	4: "int_value", 5: "uint_value", 6: "sint_value", 7: "bool_value"}

type field struct {
	num, wire, v uint64
	body         []byte
}

func fields(t testing.TB, b []byte) []field {
	t.Helper()
	var out []field
	for len(b) > 0 {
		key, n := binary.Uvarint(b)
		if n <= 0 {
			t.Fatal("bad field key")
		}
		b = b[n:]
		f := field{num: key >> 3, wire: key & 7}
		switch f.wire {
		case 0:
			f.v, n = binary.Uvarint(b)
			b = b[n:]
		case 1:
			f.v, b = binary.LittleEndian.Uint64(b), b[8:]
		case 5:
			f.v, b = uint64(binary.LittleEndian.Uint32(b)), b[4:]
		case 2:
			l, n := binary.Uvarint(b)
			f.body, b = b[n:n+int(l)], b[n+int(l):]
		default:
			t.Fatalf("wire type %d", f.wire)
		}
		out = append(out, f)
	}
	return out
}

func packed(f field) []uint32 {
	if f.wire == 0 {
		return []uint32{uint32(f.v)}
	}
	var out []uint32
	b := f.body
	for len(b) > 0 {
		v, n := binary.Uvarint(b)
		out = append(out, uint32(v))
		b = b[n:]
	}
	return out
}

func decodeForTest(t testing.TB, body []byte) []tLayer {
	t.Helper()
	var layers []tLayer
	for _, top := range fields(t, body) {
		if top.num != 3 {
			continue
		}
		l := tLayer{raw: top.body, version: 1, extent: 4096}
		var keys []string
		var vals []field
		var feats [][]field
		for _, f := range fields(t, top.body) {
			switch f.num {
			case 1:
				l.name = string(f.body)
			case 2:
				feats = append(feats, fields(t, f.body))
			case 3:
				keys = append(keys, string(f.body))
			case 4:
				vf := fields(t, f.body)
				if len(vf) != 1 {
					t.Fatalf("value with %d fields", len(vf))
				}
				vals = append(vals, vf[0])
			case 5:
				l.extent = f.v
			case 15:
				l.version = f.v
			}
		}
		for _, ff := range feats {
			tf := tFeature{props: map[string]any{}, types: map[string]string{}}
			var tags []uint32
			for _, f := range ff {
				switch f.num {
				case 1:
					id := f.v
					tf.id = &id
				case 2:
					tags = append(tags, packed(f)...)
				case 3:
					tf.typ = f.v
				case 4:
					tf.cmds = append(tf.cmds, packed(f)...)
				}
			}
			for i := 0; i+1 < len(tags); i += 2 {
				k, v := keys[tags[i]], vals[tags[i+1]]
				tf.types[k] = valueFields[v.num]
				switch v.num {
				case 1:
					tf.props[k] = string(v.body)
				case 2:
					tf.props[k] = float64(math.Float32frombits(uint32(v.v)))
				case 3:
					tf.props[k] = math.Float64frombits(v.v)
				case 4:
					tf.props[k] = float64(int64(v.v))
				case 5:
					tf.props[k] = float64(v.v)
				case 6:
					tf.props[k] = float64(int64(v.v>>1) ^ -int64(v.v&1))
				case 7:
					tf.props[k] = v.v != 0
				}
			}
			l.features = append(l.features, tf)
		}
		layers = append(layers, l)
	}
	return layers
}

// parts is the command stream as one list of points per MoveTo, the closing
// point of a ring not repeated: the goldens' own reading (make_fixtures
// _geometry).
func parts(cmds []uint32) [][][2]int64 {
	var out [][][2]int64
	var x, y int64
	for i := 0; i < len(cmds); {
		cmd, count := cmds[i]&7, int(cmds[i]>>3)
		i++
		if cmd == 7 {
			continue
		}
		for k := 0; k < count; k++ {
			dx, dy := cmds[i], cmds[i+1]
			i += 2
			x += int64(dx>>1) ^ -int64(dx&1)
			y += int64(dy>>1) ^ -int64(dy&1)
			if cmd == 1 {
				out = append(out, nil)
			}
			out[len(out)-1] = append(out[len(out)-1], [2]int64{x, y})
		}
	}
	return out
}

func (f tFeature) String() string {
	return fmt.Sprintf("id=%v type=%d props=%v geom=%v", f.id, f.typ, f.props, parts(f.cmds))
}
