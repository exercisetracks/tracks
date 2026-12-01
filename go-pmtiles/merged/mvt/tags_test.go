// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later

package mvt

import (
	"bytes"
	"encoding/binary"
	"testing"
)

// Layers for these tests are written field by field with encoding/binary,
// so each can carry exactly the oddity it is about: the package's encoder
// writes only well-formed layers, and only the ones an overzoom makes.

func lenField(num uint64, payload []byte) []byte {
	b := binary.AppendUvarint(nil, num<<3|2)
	b = binary.AppendUvarint(b, uint64(len(payload)))
	return append(b, payload...)
}

func varintField(num, v uint64) []byte {
	return binary.AppendUvarint(binary.AppendUvarint(nil, num<<3), v)
}

func packedVarints(vs ...uint64) []byte {
	var b []byte
	for _, v := range vs {
		b = binary.AppendUvarint(b, v)
	}
	return b
}

func join(parts ...[]byte) []byte { return bytes.Join(parts, nil) }

// strValue is a Value message holding a string; intValue one holding an int.
func strValue(s string) []byte { return lenField(1, []byte(s)) }
func intValue(i uint64) []byte { return varintField(4, i) }
func tags(kv ...uint64) []byte { return lenField(2, packedVarints(kv...)) }
func pointGeometry() []byte    { return lenField(4, packedVarints(9, 50, 50)) }
func featureMsg(fs ...[]byte) []byte {
	return join(append([][]byte{varintField(3, 1)}, append(fs, pointGeometry())...)...)
}

// layerOf is a Layer message in the field order every encoder writes: name,
// features, keys, values, extent, version.
func layerOf(name string, keys []string, values [][]byte, features ...[]byte) []byte {
	parts := [][]byte{lenField(1, []byte(name))}
	for _, f := range features {
		parts = append(parts, lenField(2, f))
	}
	for _, k := range keys {
		parts = append(parts, lenField(3, []byte(k)))
	}
	for _, v := range values {
		parts = append(parts, lenField(4, v))
	}
	parts = append(parts, varintField(5, 4096), varintField(15, 2))
	return join(parts...)
}

func inUS(v []byte) bool { return string(v) == "us" }

// TestALayerIsAllPackedOnlyWhenEveryFeatureIsInAListedRegion holds the
// question the overlay's landuse drop asks (server.packedLanduse) to "when in
// doubt, no": a layer is only ever left out on a yes, so a wrong yes loses
// public lands from the map where no pack draws them, while a wrong no only
// sends bytes the style hides.
func TestALayerIsAllPackedOnlyWhenEveryFeatureIsInAListedRegion(t *testing.T) {
	us, ca := strValue("us"), strValue("ca")
	for _, c := range []struct {
		name  string
		layer []byte
		want  bool
	}{
		{"every feature in a listed region", layerOf("landuse", []string{"region"}, [][]byte{us},
			featureMsg(tags(0, 0)), featureMsg(tags(0, 0))), true},
		{"one feature in a region without a pack", layerOf("landuse", []string{"region"}, [][]byte{us, ca},
			featureMsg(tags(0, 0)), featureMsg(tags(0, 1))), false},
		{"one feature in no region", layerOf("landuse", []string{"region", "cat"}, [][]byte{us, strValue("park")},
			featureMsg(tags(0, 0, 1, 1)), featureMsg(tags(1, 1))), false},
		{"one feature with no tags at all", layerOf("landuse", []string{"region"}, [][]byte{us},
			featureMsg(tags(0, 0)), featureMsg()), false},
		{"no features", layerOf("landuse", []string{"region"}, [][]byte{us}), false},
		{"no region key", layerOf("landuse", []string{"cat"}, [][]byte{us}, featureMsg(tags(0, 0))), false},
		{"a region stored as a number", layerOf("landuse", []string{"region"}, [][]byte{intValue(7)},
			featureMsg(tags(0, 0))), false},
		{"a region value that is a string and a number", layerOf("landuse", []string{"region"},
			[][]byte{join(strValue("us"), intValue(7))}, featureMsg(tags(0, 0))), false},
		{"a value repeating its string: the last counts", layerOf("landuse", []string{"region"},
			[][]byte{join(strValue("ca"), strValue("us"))}, featureMsg(tags(0, 0))), true},
		{"a value repeating its string, the last unlisted", layerOf("landuse", []string{"region"},
			[][]byte{join(strValue("us"), strValue("ca"))}, featureMsg(tags(0, 0))), false},
		{"the key written twice, both used", layerOf("landuse", []string{"region", "region"}, [][]byte{us},
			featureMsg(tags(0, 0)), featureMsg(tags(1, 0))), true},
		{"a listed region tagged again with an unlisted one", layerOf("landuse", []string{"region"}, [][]byte{us, ca},
			featureMsg(tags(0, 0, 0, 1))), false},
		{"an unlisted region tagged again with a listed one", layerOf("landuse", []string{"region"}, [][]byte{us, ca},
			featureMsg(tags(0, 1, 0, 0))), true},
		{"the last of two tags fields unlisted", layerOf("landuse", []string{"region"}, [][]byte{us, ca},
			featureMsg(tags(0, 0), tags(0, 1))), false},
		{"tags not packed", layerOf("landuse", []string{"region"}, [][]byte{us},
			featureMsg(varintField(2, 0), varintField(2, 0))), false},
		{"a value index past the values", layerOf("landuse", []string{"region"}, [][]byte{us},
			featureMsg(tags(0, 0)), featureMsg(tags(0, 1))), false},
		{"a key index past the keys", layerOf("landuse", []string{"region"}, [][]byte{us},
			featureMsg(tags(0, 0, 3, 0))), false},
		{"a key without a value", layerOf("landuse", []string{"region"}, [][]byte{us},
			featureMsg(tags(0, 0, 0))), false},
	} {
		if got := EveryFeatureTagged(c.layer, "region", inUS); got != c.want {
			t.Errorf("%s: %v, want %v", c.name, got, c.want)
		}
	}
	// Without the extent and version, the value comes last: every cut short
	// of the whole is malformed, or lacks the value its tag points at.
	whole := join(lenField(1, []byte("landuse")), lenField(2, featureMsg(tags(0, 0))),
		lenField(3, []byte("region")), lenField(4, us))
	if !EveryFeatureTagged(whole, "region", inUS) {
		t.Fatal("the whole layer: no, want yes")
	}
	for n := 1; n < len(whole); n++ {
		if EveryFeatureTagged(whole[:n], "region", inUS) {
			t.Errorf("cut to %d of %d bytes: yes, want no for a malformed layer", n, len(whole))
		}
	}
}

// TestLeavingALayerOutKeepsEveryOtherByte: the overlay's landuse is left out
// on the in-band path, which exists to pass layers through untouched (spec
// §3). Leaving one out must not cost the others that: they are exactly what
// a rename alone writes, and a nil drop is a rename alone.
func TestLeavingALayerOutKeepsEveryOtherByte(t *testing.T) {
	us := strValue("us")
	trails := layerOf("trails", []string{"name"}, [][]byte{strValue("Trilha")}, featureMsg(tags(0, 0)))
	landuse := layerOf("landuse", []string{"region"}, [][]byte{us}, featureMsg(tags(0, 0)))
	water := layerOf("water", []string{"kind"}, [][]byte{strValue("lake")}, featureMsg(tags(0, 0)))
	tile := join(lenField(3, trails), lenField(3, landuse), lenField(3, water))

	var asked []string
	drop := func(name, layer []byte) bool {
		asked = append(asked, string(name))
		return string(name) == "landuse" && EveryFeatureTagged(layer, "region", inUS)
	}
	got, err := AppendRenamedWithout([]byte("x"), tile, "ov_", drop)
	if err != nil {
		t.Fatal(err)
	}
	want, err := AppendRenamed([]byte("x"), join(lenField(3, trails), lenField(3, water)), "ov_")
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(got, want) {
		t.Fatalf("got\n %x\nwant the other two layers as a rename writes them\n %x", got, want)
	}
	if len(asked) != 3 || asked[0] != "trails" || asked[1] != "landuse" || asked[2] != "water" {
		t.Errorf("drop was asked about %v, want every layer by its name before the rename", asked)
	}

	renamed, _ := AppendRenamed(nil, tile, "ov_")
	if same, _ := AppendRenamedWithout(nil, tile, "ov_", nil); !bytes.Equal(same, renamed) {
		t.Error("a nil drop must be a rename alone")
	}
	if same, _ := AppendRenamedWithout(nil, tile, "", nil); !bytes.Equal(same, tile) {
		t.Error("no prefix and no drop must leave the tile untouched")
	}
}
