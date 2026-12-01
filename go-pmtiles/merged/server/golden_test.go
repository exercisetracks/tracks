// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later

package server

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"math"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

type goldenFile struct {
	Cases []goldenCase `json:"cases"`
}

type goldenCase struct {
	Name    string `json:"name"`
	Request struct {
		Z, X, Y int
		V       *string
		Path    string
		// Manifest is the tile-versions.json beside the archives for this
		// case, or nil for none (the public-lands cases list packs in it).
		Manifest json.RawMessage
	} `json:"request"`
	Status     int               `json:"status"`
	Headers    map[string]string `json:"headers"`
	BodySHA256 string            `json:"body_sha256"`
	Layers     []goldenLayer     `json:"layers"`
}

type goldenLayer struct {
	Name        string          `json:"name"`
	Version     uint64          `json:"version"`
	Extent      uint64          `json:"extent"`
	LayerSHA256 string          `json:"layer_sha256"`
	How         string          `json:"how"`
	Features    []goldenFeature `json:"features"`
}

type goldenFeature struct {
	ID            *uint64           `json:"id"`
	Type          string            `json:"type"`
	Geometry      json.RawMessage   `json:"geometry"`
	Properties    map[string]any    `json:"properties"`
	PropertyTypes map[string]string `json:"property_types"`
}

func loadGoldens(t *testing.T) []goldenCase {
	t.Helper()
	data, err := os.ReadFile(filepath.Join(specDir, "goldens.json"))
	if err != nil {
		t.Fatal(err)
	}
	var g goldenFile
	if err := json.Unmarshal(data, &g); err != nil {
		t.Fatal(err)
	}
	if len(g.Cases) == 0 {
		t.Fatal("no golden cases")
	}
	return g.Cases
}

// TestEveryGoldenTileIsAnsweredAsThePythonAnsweredIt serves every case of
// spec/merged-tiles/goldens.json through the HTTP handler and compares status,
// headers and the decoded tile with what the Python route returned. It is the
// test that this server is a replacement and not a rewrite: the goldens are
// the Python's answers, so a rule the Go gets wrong shows up here as a
// difference from them, not as a test written to match the Go. The rules
// added since the Python (the public-lands packs, spec §10) are answered by
// the reference join in make_fixtures.py, Python written apart from this
// server, which gives the Python's answer to every case the old rules cover.
//
// A case with a manifest is served from a directory of its own with that
// manifest beside the archives; every other case from one without any.
//
// Cases whose `v` is not the current version are the one expected
// deviation the goldens contain: the Python serves them (Suspected bugs, 3),
// this server answers 409 (docs/merged-tiles-spec.md, "Go server
// deviations"). For those the 409 is checked, and then the same tile is
// asked for under the current version and compared with the golden, so the
// tile itself is still held to the Python's answer.
func TestEveryGoldenTileIsAnsweredAsThePythonAnsweredIt(t *testing.T) {
	plain, _ := newTestHandler(t, fixtureArchives(t), 1<<20)
	matched, deviations := 0, 0
	cases := loadGoldens(t)
	for _, c := range cases {
		t.Run(c.Name, func(t *testing.T) {
			h := plain
			if c.Request.Manifest != nil {
				dir := fixtureArchives(t)
				writeManifest(t, dir, string(c.Request.Manifest), fresh())
				h, _ = newTestHandler(t, dir, 1<<20)
			}
			path := c.Request.Path
			if v := c.Request.V; v != nil && *v != "" && *v != goldenVersion {
				rec := get(h, path)
				if rec.Code != http.StatusConflict || rec.Header().Get("Cache-Control") != "no-store" {
					t.Fatalf("stale v=%q: got %d %q, want 409 no-store", *v, rec.Code, rec.Header().Get("Cache-Control"))
				}
				path = strings.Replace(path, "v="+*v, "v="+goldenVersion, 1)
				deviations++
			}
			rec := get(h, path)
			if rec.Code != c.Status {
				t.Fatalf("status %d, want %d (body %q)", rec.Code, c.Status, rec.Body.String())
			}
			for _, k := range []string{"cache-control", "content-type", "content-encoding"} {
				if got, want := rec.Header().Get(k), c.Headers[k]; got != want {
					t.Errorf("%s: %q, want %q", k, got, want)
				}
			}
			if c.Status != http.StatusOK {
				if rec.Body.Len() != 0 {
					t.Errorf("%d with a body of %d bytes", c.Status, rec.Body.Len())
				}
				if t.Failed() {
					return
				}
				matched++
				return
			}
			body := gunzipBody(t, rec.Body.Bytes())
			allPassthrough := true
			for _, l := range c.Layers {
				allPassthrough = allPassthrough && l.How == "passthrough"
			}
			if allPassthrough {
				// Every layer is a source layer renamed, so the whole body is
				// fixed byte for byte (spec §6).
				if got := sha(body); got != c.BodySHA256 {
					t.Errorf("body sha256 %s, want %s", got, c.BodySHA256)
				}
			}
			compareLayers(t, decodeForTest(t, body), c.Layers)
			if !t.Failed() {
				matched++
			}
		})
	}
	t.Logf("%d/%d golden cases match (%d of them after the expected 409 for a stale v)", matched, len(cases), deviations)
}

func sha(b []byte) string {
	s := sha256.Sum256(b)
	return hex.EncodeToString(s[:])
}

func compareLayers(t *testing.T, got []tLayer, want []goldenLayer) {
	t.Helper()
	if len(got) != len(want) {
		names := []string{}
		for _, l := range got {
			names = append(names, l.name)
		}
		t.Fatalf("%d layers %v, want %d", len(got), names, len(want))
	}
	for i, w := range want {
		g := got[i]
		if g.name != w.Name || g.version != w.Version || g.extent != w.Extent {
			t.Errorf("layer %d: %s v%d extent %d, want %s v%d extent %d",
				i, g.name, g.version, g.extent, w.Name, w.Version, w.Extent)
			continue
		}
		if w.How == "passthrough" && sha(g.raw) != w.LayerSHA256 {
			t.Errorf("layer %s: bytes differ from the source layer's (sha %s, want %s)", w.Name, sha(g.raw), w.LayerSHA256)
		}
		if len(g.features) != len(w.Features) {
			t.Errorf("layer %s: %d features, want %d:\n got %v", w.Name, len(g.features), len(w.Features), g.features)
			continue
		}
		for j, wf := range w.Features {
			compareFeature(t, fmt.Sprintf("%s[%d]", w.Name, j), g.features[j], wf, w.How == "overzoom")
		}
	}
}

var typeNames = map[uint64]string{0: "Unknown", 1: "Point", 2: "LineString", 3: "Polygon"}

func compareFeature(t *testing.T, where string, g tFeature, w goldenFeature, overzoom bool) {
	t.Helper()
	switch {
	case (g.id == nil) != (w.ID == nil):
		t.Errorf("%s: id %v, want %v", where, g.id, w.ID)
	case g.id != nil && *g.id != *w.ID:
		t.Errorf("%s: id %d, want %d", where, *g.id, *w.ID)
	}
	if typeNames[g.typ] != w.Type {
		t.Errorf("%s: type %s, want %s", where, typeNames[g.typ], w.Type)
		return
	}
	if len(g.props) != len(w.Properties) {
		t.Errorf("%s: properties %v, want %v", where, g.props, w.Properties)
	}
	for k, wv := range w.Properties {
		gv, ok := g.props[k]
		if !ok || !sameValue(gv, wv) {
			t.Errorf("%s: %s = %v, want %v", where, k, gv, wv)
		}
		gt, wt := g.types[k], w.PropertyTypes[k]
		if overzoom {
			gt, wt = valueKind(gt), valueKind(wt)
		}
		if gt != wt {
			t.Errorf("%s: %s stored as %s, want %s", where, k, g.types[k], w.PropertyTypes[k])
		}
	}
	if err := compareGeometry(w.Type, w.Geometry, parts(g.cmds), overzoom); err != nil {
		t.Errorf("%s: %v\n got  %v\n want %s", where, err, parts(g.cmds), w.Geometry)
	}
}

func sameValue(g, w any) bool {
	switch w := w.(type) {
	case float64:
		gf, ok := g.(float64)
		return ok && gf == w
	default:
		return g == w
	}
}

// valueKind is the README's comparison by kind for overzoomed layers:
// integers are one kind, floats another.
func valueKind(field string) string {
	switch field {
	case "int_value", "sint_value", "uint_value":
		return "integer"
	case "float_value", "double_value":
		return "float"
	}
	return field
}

type ring = [][2]int64

// compareGeometry compares a feature's geometry with the golden's. Passthrough
// geometry is exact. Overzoomed geometry is compared up to GEOS's arbitrary
// choices (spec, "Comparing a Go server with the goldens"): a ring may start
// at any vertex, a Multi- geometry's parts may come in any order, and a
// vertex on the clip box's edge, which the clip made, may be one unit off.
func compareGeometry(typ string, raw json.RawMessage, got []ring, overzoom bool) error {
	var want []ring
	switch typ {
	case "Point":
		var pts [][2]int64
		if err := json.Unmarshal(raw, &pts); err != nil {
			return err
		}
		want = []ring{pts}
		var flat ring
		for _, p := range got {
			flat = append(flat, p...)
		}
		got = []ring{flat}
		if overzoom {
			return matchSets(singles(got[0]), singles(want[0]), sameLine)
		}
	default:
		if err := json.Unmarshal(raw, &want); err != nil {
			return err
		}
	}
	if !overzoom {
		if fmt.Sprint(got) != fmt.Sprint(want) {
			return fmt.Errorf("geometry differs")
		}
		return nil
	}
	if typ == "LineString" {
		return matchSets(got, want, sameLine)
	}
	gp, err := polygons(got)
	if err != nil {
		return fmt.Errorf("got: %v", err)
	}
	wp, err := polygons(want)
	if err != nil {
		return fmt.Errorf("want: %v", err)
	}
	return matchSets(gp, wp, samePolygon)
}

func singles(r ring) []ring {
	out := make([]ring, len(r))
	for i, p := range r {
		out[i] = ring{p}
	}
	return out
}

const clipLo, clipHi = -256, 4352

func onClipEdge(p [2]int64) bool {
	return p[0] == clipLo || p[0] == clipHi || p[1] == clipLo || p[1] == clipHi
}

func near(g, w [2]int64) bool {
	if g == w {
		return true
	}
	if !onClipEdge(g) && !onClipEdge(w) {
		return false
	}
	return math.Abs(float64(g[0]-w[0])) <= 1 && math.Abs(float64(g[1]-w[1])) <= 1
}

func sameLine(g, w ring) bool {
	if len(g) != len(w) {
		return false
	}
	for i := range g {
		if !near(g[i], w[i]) {
			return false
		}
	}
	return true
}

func sameRing(g, w ring) bool {
	if len(g) != len(w) {
		return false
	}
	n := len(g)
	for s := 0; s < n; s++ {
		ok := true
		for i := 0; i < n && ok; i++ {
			ok = near(g[(i+s)%n], w[i])
		}
		if ok {
			return true
		}
	}
	return false
}

func samePolygon(g, w []ring) bool {
	if len(g) != len(w) || !sameRing(g[0], w[0]) {
		return false
	}
	return matchSets(g[1:], w[1:], sameRing) == nil
}

func area2(r ring) int64 {
	var a int64
	for i := range r {
		j := (i + 1) % len(r)
		a += r[i][0]*r[j][1] - r[j][0]*r[i][1]
	}
	return a
}

// polygons groups rings the MVT way: a positive ring (the orientation the
// spec fixes for exteriors, §5 "Winding") starts a polygon, a negative one
// is a hole of the polygon before it.
func polygons(rings []ring) ([][]ring, error) {
	var out [][]ring
	for _, r := range rings {
		a := area2(r)
		switch {
		case a > 0:
			out = append(out, []ring{r})
		case a < 0:
			if len(out) == 0 {
				return nil, fmt.Errorf("a hole before any exterior: %v", r)
			}
			out[len(out)-1] = append(out[len(out)-1], r)
		}
	}
	return out, nil
}

// matchSets says whether got and want hold the same things in any order.
func matchSets[T any](got, want []T, same func(T, T) bool) error {
	if len(got) != len(want) {
		return fmt.Errorf("%d parts, want %d", len(got), len(want))
	}
	used := make([]bool, len(got))
	var try func(i int) bool
	try = func(i int) bool {
		if i == len(want) {
			return true
		}
		for j := range got {
			if !used[j] && same(got[j], want[i]) {
				used[j] = true
				if try(i + 1) {
					return true
				}
				used[j] = false
			}
		}
		return false
	}
	if !try(0) {
		return fmt.Errorf("parts differ")
	}
	return nil
}
