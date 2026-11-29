// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later

package mvt

import (
	"bytes"
	"testing"
)

// Source tiles for these tests are written with the package's own encoder:
// for integer geometry it is a plain MVT writer, and what is under test is
// what an overzoom does to them, read back with decode.

func line(ps ...float64) []pt {
	var out []pt
	for i := 0; i+1 < len(ps); i += 2 {
		out = append(out, pt{ps[i], ps[i+1]})
	}
	return out
}

func rect(x0, y0, x1, y1 float64) []pt {
	return []pt{{x0, y0}, {x1, y0}, {x1, y1}, {x0, y1}}
}

func srcTile(t *testing.T, layers ...outLayer) []byte {
	t.Helper()
	b, err := encodeTile(nil, layers)
	if err != nil {
		t.Fatal(err)
	}
	return b
}

func overzoomed(t *testing.T, tile []byte, dz, cx, cy int) []layer {
	t.Helper()
	out, err := AppendOverzoom(nil, tile, "p_", dz, cx, cy)
	if err != nil {
		t.Fatal(err)
	}
	layers, err := decode(out)
	if err != nil {
		t.Fatal(err)
	}
	return layers
}

func findLayer(ls []layer, name string) *layer {
	for i := range ls {
		if ls[i].name == name {
			return &ls[i]
		}
	}
	return nil
}

func ids(l *layer) []uint64 {
	var out []uint64
	for _, f := range l.features {
		out = append(out, f.id)
	}
	return out
}

// TestALineThatOnlyTouchesTheClipBoxIsDropped is the first of the
// deliberate deviations (spec, "Go server deviations"). In the Python, GEOS
// intersects a line that meets the box at one point into a bare Point, and
// that Point is written as a POINT feature into a line layer (Suspected
// bugs, 4): a stray dot on a route or contour layer, styled as a line. Here
// such a line has no length in the child, so it is not in it.
func TestALineThatOnlyTouchesTheClipBoxIsDropped(t *testing.T) {
	// The top-right child of a z12 tile (dz 1, cx 1) keeps parent x from
	// 1920 to 4224: its box starts at child x = 2*1920 - 4096 = -256.
	tile := srcTile(t, outLayer{name: "routes", features: []outFeature{
		{id: 1, kind: outLine, lines: [][]pt{line(1000, 100, 1920, 100)}}, // ends on the edge
		{id: 2, kind: outLine, lines: [][]pt{line(1000, 300, 1920, 300, 1000, 400)}},
		{id: 3, kind: outLine, lines: [][]pt{line(1000, 500, 3000, 500)}}, // crosses in
	}})
	l := findLayer(overzoomed(t, tile, 1, 1, 0), "p_routes")
	if l == nil {
		t.Fatal("layer missing")
	}
	if got := ids(l); len(got) != 1 || got[0] != 3 {
		t.Fatalf("features %v, want only the line that crosses into the child (3)", got)
	}
	for _, f := range l.features {
		if f.geom.kind != gLineString && f.geom.kind != gMultiLineString {
			t.Fatalf("a non-line feature in a line layer: %+v", f)
		}
	}
}

// TestAPolygonThatOnlyTouchesTheClipBoxIsDropped is the same deviation for
// areas: a polygon sharing only an edge with the box became a LINESTRING in
// a polygon layer in the Python, which MapLibre's fill layers skip and line
// layers on the same source would draw.
func TestAPolygonThatOnlyTouchesTheClipBoxIsDropped(t *testing.T) {
	tile := srcTile(t, outLayer{name: "landuse", features: []outFeature{
		{id: 1, kind: outPolygon, polys: []polygon{{rect(1000, 100, 1920, 500)}}},               // shares the x = 1920 edge
		{id: 3, kind: outPolygon, polys: []polygon{{rect(1900, 700, 2100, 900)}}},               // straddles it
		{id: 4, kind: outPolygon, polys: []polygon{{line(1800, 1000, 1920, 1000, 1800, 1100)}}}, // touches at a vertex only
	}})
	l := findLayer(overzoomed(t, tile, 1, 1, 0), "p_landuse")
	if l == nil {
		t.Fatal("layer missing")
	}
	if got := ids(l); len(got) != 1 || got[0] != 3 {
		t.Fatalf("features %v, want only the polygon that reaches into the child (3)", got)
	}
	poly := l.features[0].geom.polys[0][0]
	want := []ipt{{-256, 1400}, {104, 1400}, {104, 1800}, {-256, 1800}}
	if !sameRingInts(poly, want) {
		t.Fatalf("clipped to %v, want the ring %v", poly, want)
	}
}

func sameRingInts(got, want []ipt) bool {
	if len(got) > 0 && got[0] == got[len(got)-1] {
		got = got[:len(got)-1]
	}
	if len(got) != len(want) {
		return false
	}
	for s := range got {
		ok := true
		for i := range want {
			if got[(i+s)%len(got)] != want[i] {
				ok = false
				break
			}
		}
		if ok {
			return true
		}
	}
	return false
}

// TestACutFeatureWithoutAnIdGetsIdZero matches the Python on purpose
// (Suspected bugs, 5): its decoder reads an absent id as 0 and its encoder
// writes it. Nothing in the web style keys feature-state on these ids, and
// changing it would be a difference from the goldens for no gain.
func TestACutFeatureWithoutAnIdGetsIdZero(t *testing.T) {
	var b []byte
	// A feature with no id field at all: type 2, MoveTo(1) 0,0 LineTo(1) 10,10.
	feat := appendPacked(appendUvarint(appendUvarint(nil, 3<<3), 2), 4,
		[]uint32{command(cmdMoveTo, 1), 0, 0, command(cmdLineTo, 1), 20, 20})
	lay := appendField(nil, 1, []byte("routes"))
	lay = appendField(lay, 2, feat)
	lay = append(lay, 15<<3, 2)
	b = appendField(b, 3, lay)
	out, err := AppendOverzoom(nil, b, "", 1, 0, 0)
	if err != nil {
		t.Fatal(err)
	}
	// The re-encoded feature starts with field 1 (id), value 0.
	l := findLayerBytes(t, out, "routes")
	if !bytes.Contains(l, []byte{1 << 3, 0, 2<<3 | 2}) && !bytes.Contains(l, []byte{1 << 3, 0, 3 << 3}) {
		t.Fatalf("no explicit id 0 in %x", l)
	}
}

func findLayerBytes(t *testing.T, tile []byte, name string) []byte {
	t.Helper()
	var found []byte
	eachField(tile, func(num, wire, v uint64, body []byte) error {
		if num == 3 && bytes.Contains(body, []byte(name)) {
			found = body
		}
		return nil
	})
	if found == nil {
		t.Fatalf("layer %s missing", name)
	}
	return found
}

// TestOneAndOnePointZeroShareAValueWhenCut matches the Python's encoder,
// whose per-layer value dict finds 1.0 under 1 (Suspected bugs, 7): the
// first decides the stored type. MapLibre reads every number alike, so the
// sharing is invisible; matching it keeps overzoomed layers comparable value
// for value with the goldens' rules.
func TestOneAndOnePointZeroShareAValueWhenCut(t *testing.T) {
	tile := srcTile(t, outLayer{name: "pois", features: []outFeature{
		{id: 1, kind: outPoint, pts: []pt{{100, 100}}, props: []Prop{{"n", Value{Kind: kindInt, I: 1}}}},
		{id: 2, kind: outPoint, pts: []pt{{200, 200}}, props: []Prop{{"n", Value{Kind: kindFloat, F: 1.0}}}},
		{id: 3, kind: outPoint, pts: []pt{{300, 300}}, props: []Prop{{"n", Value{Kind: kindBool, B: true}}}},
		{id: 4, kind: outPoint, pts: []pt{{400, 400}}, props: []Prop{{"n", Value{Kind: kindFloat, F: 1.5}}}},
	}})
	out, err := AppendOverzoom(nil, tile, "", 1, 0, 0)
	if err != nil {
		t.Fatal(err)
	}
	ls, _ := decode(out)
	got := []Value{}
	for _, f := range ls[0].features {
		got = append(got, f.props[0].Value)
	}
	want := []Value{{Kind: kindInt, I: 1}, {Kind: kindInt, I: 1}, {Kind: kindBool, B: true}, {Kind: kindFloat, F: 1.5}}
	for i := range want {
		if got[i] != want[i] {
			t.Fatalf("values %+v, want %+v", got, want)
		}
	}
	values := 0
	eachField(findLayerBytes(t, out, "pois"), func(num, _, _ uint64, _ []byte) error {
		if num == 4 {
			values++
		}
		return nil
	})
	if values != 3 {
		t.Fatalf("%d values in the layer, want 3 (1 and 1.0 sharing one, true apart)", values)
	}
}

// TestLayersOfOneNameMergeWhenCut matches the Python's decoder, which builds
// a dict of layers (Suspected bugs, 8): the last layer of a name wins, in
// the first one's place. The native path keeps both; no archive is known to
// repeat a name, and matching keeps the two paths' quirks the Python's.
func TestLayersOfOneNameMergeWhenCut(t *testing.T) {
	tile := srcTile(t,
		outLayer{name: "a", features: []outFeature{{id: 1, kind: outPoint, pts: []pt{{10, 10}}}}},
		outLayer{name: "b", features: []outFeature{{id: 2, kind: outPoint, pts: []pt{{10, 10}}}}},
	)
	again := srcTile(t, outLayer{name: "a", features: []outFeature{{id: 3, kind: outPoint, pts: []pt{{10, 10}}}}})
	ls := overzoomed(t, append(tile, again...), 1, 0, 0)
	if len(ls) != 2 || ls[0].name != "p_a" || ls[1].name != "p_b" || ls[0].features[0].id != 3 {
		t.Fatalf("layers %+v, want p_a (from the second a) then p_b", ls)
	}
}

// TestRenamingKeepsEveryByteButTheName holds the native path to its one
// promise: only Layer.name changes, so features, keys, values and their
// types are exactly what the archive stored.
func TestRenamingKeepsEveryByteButTheName(t *testing.T) {
	tile := srcTile(t, outLayer{name: "water", features: []outFeature{
		{id: 7, kind: outPolygon, polys: []polygon{{rect(0, 0, 10, 10)}}, props: []Prop{{"kind", Value{Kind: kindString, S: "lake"}}}},
	}})
	out, err := AppendRenamed(nil, tile, "ov_")
	if err != nil {
		t.Fatal(err)
	}
	want := bytes.Replace(tile, []byte("\x0a\x05water"), []byte("\x0a\x08ov_water"), 1)
	// The layer is three bytes longer, so its own length prefix moves too.
	want[1] += 3
	if !bytes.Equal(out, want) {
		t.Fatalf("renamed\n %x\nwant\n %x", out, want)
	}
	if same, _ := AppendRenamed(nil, tile, ""); !bytes.Equal(same, tile) {
		t.Fatal("no prefix must leave the tile untouched")
	}
}

// TestAHoleOnTheCutStaysAHole covers the polygon walk where it is easiest to
// get wrong: a hole that the cut runs through becomes part of the outline,
// and one wholly inside the child stays a hole of the right polygon.
func TestAHoleOnTheCutStaysAHole(t *testing.T) {
	b := box{-256, -256, 4352, 4352}
	outer := rect(-1000, -1000, 1000, 1000)
	cutHole := reversed(rect(-500, -100, 0, 100))   // crosses x = -256
	innerHole := reversed(rect(100, 100, 200, 200)) // inside the box
	got := clipPolygon([][]pt{outer, cutHole, innerHole}, b)
	if len(got) != 1 || len(got[0]) != 2 {
		t.Fatalf("got %v, want one polygon with one hole", got)
	}
	if a := signedArea(got[0][0]); a != 1256*1256-256*200 {
		t.Fatalf("exterior area %v, want the box quarter less the notch", a)
	}
	if a := signedArea(got[0][1]); a != -100*100 {
		t.Fatalf("hole area %v, want -10000", a)
	}
}

// TestABoxInsideAPolygonComesOutAsTheBox is the case with no crossing at all:
// a polygon that covers the whole child gives the child's box, and one with
// a hole covering it gives nothing.
func TestABoxInsideAPolygonComesOutAsTheBox(t *testing.T) {
	b := box{-256, -256, 4352, 4352}
	big := rect(-9000, -9000, 9000, 9000)
	got := clipPolygon([][]pt{big}, b)
	if len(got) != 1 || signedArea(got[0][0]) != 4608*4608 {
		t.Fatalf("got %v, want the box", got)
	}
	if got := clipPolygon([][]pt{big, reversed(rect(-5000, -5000, 5000, 5000))}, b); len(got) != 0 {
		t.Fatalf("got %v inside a hole, want nothing", got)
	}
}
