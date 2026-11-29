// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later

package mvt

import (
	"encoding/binary"
	"fmt"
	"math"
)

// Geometry types, as the vector-tile spec numbers them.
const (
	typeUnknown    = 0
	typePoint      = 1
	typeLineString = 2
	typePolygon    = 3
)

// Value kinds, after decoding. The Python decoder turns every Value into a
// Python str, bool, int or float, and the encoder chooses the wire field again
// from that (§5, "Properties"), so these four are all an overzoom keeps.
type valueKind uint8

const (
	kindString valueKind = iota
	kindBool
	kindInt
	kindFloat
	// kindBigUint is a uint_value past int64. The Python decodes it to an int
	// and then fails to encode it as int_value, which fails the tile.
	kindBigUint
)

// Value is one decoded property value.
type Value struct {
	Kind valueKind
	S    string
	B    bool
	I    int64
	U    uint64
	F    float64
}

// Prop is one property, in the feature's order.
type Prop struct {
	Key   string
	Value Value
}

// layer is a decoded source layer.
type layer struct {
	name     string
	extent   uint32
	features []feature
}

type feature struct {
	id    uint64 // 0 when the feature has none, as the Python reads it (§5)
	props []Prop
	geom  geom
}

// geomKind is the shape the Python decoder builds from a feature (decoder.py
// parse_geometry), which decides how shapely treats it.
type geomKind uint8

const (
	gPoint geomKind = iota
	gMultiPoint
	gLineString
	gMultiLineString
	gPolygon
	gMultiPolygon
)

type ipt = [2]int64

type geom struct {
	kind  geomKind
	pts   []ipt     // gPoint (one), gMultiPoint
	lines [][]ipt   // gLineString (one), gMultiLineString
	polys [][][]ipt // gPolygon (one), gMultiPolygon: rings, the first the exterior
}

// decode reads a tile as mapbox-vector-tile's decode does (§5, "Decode"):
// layers in the tile's order, a later layer of the same name replacing an
// earlier one in the earlier one's place (it builds a dict), features with
// their properties, and geometry in the layer's own coordinates, y down.
//
// Anything the Python raises on fails the whole tile here too: a feature
// whose type is not point, line or polygon, a tag pointing past the keys or
// values, an odd number of tags, a value with no field set, or geometry that
// runs out mid-command. Those raise in its get_message, outside the
// per-feature try (mt:218), so the tile is a 500 there.
func decode(tile []byte) ([]layer, error) {
	var layers []layer
	index := map[string]int{}
	err := eachField(tile, func(num uint64, wire uint64, v uint64, b []byte) error {
		if num != 3 || wire != wireBytes {
			return nil
		}
		l, err := decodeLayer(b)
		if err != nil {
			return err
		}
		if i, ok := index[l.name]; ok {
			layers[i] = l
		} else {
			index[l.name] = len(layers)
			layers = append(layers, l)
		}
		return nil
	})
	return layers, err
}

type rawValue struct {
	has      [8]bool
	s        string
	f32      float32
	f64      float64
	i64, s64 int64
	u64      uint64
	b        bool
}

type rawFeature struct {
	id   uint64
	tags []uint32
	typ  uint64
	cmds []uint32
}

func decodeLayer(b []byte) (layer, error) {
	l := layer{extent: 4096}
	var keys []string
	var values []rawValue
	var raws []rawFeature
	err := eachField(b, func(num, wire, v uint64, body []byte) error {
		switch num {
		case 1:
			if wire == wireBytes {
				l.name = string(body)
			}
		case 2:
			if wire == wireBytes {
				f, err := decodeFeature(body)
				if err != nil {
					return err
				}
				raws = append(raws, f)
			}
		case 3:
			if wire == wireBytes {
				keys = append(keys, string(body))
			}
		case 4:
			if wire == wireBytes {
				val, err := decodeValue(body)
				if err != nil {
					return err
				}
				values = append(values, val)
			}
		case 5:
			if wire == wireVarint {
				l.extent = uint32(v)
			}
		}
		return nil
	})
	if err != nil {
		return l, err
	}
	l.features = make([]feature, 0, len(raws))
	for _, r := range raws {
		f := feature{id: r.id}
		if len(r.tags)%2 != 0 {
			return l, fmt.Errorf("%w: odd number of tags", ErrMalformed)
		}
		for t := 0; t < len(r.tags); t += 2 {
			ki, vi := int(r.tags[t]), int(r.tags[t+1])
			if ki >= len(keys) || vi >= len(values) {
				return l, fmt.Errorf("%w: tag out of range", ErrMalformed)
			}
			val, err := values[vi].parse()
			if err != nil {
				return l, err
			}
			f.props = setProp(f.props, keys[ki], val)
		}
		if f.geom, err = parseGeometry(r.cmds, r.typ); err != nil {
			return l, err
		}
		l.features = append(l.features, f)
	}
	return l, nil
}

// setProp is a Python dict assignment: a repeated key keeps its first place
// and takes the last value.
func setProp(props []Prop, key string, v Value) []Prop {
	for i := range props {
		if props[i].Key == key {
			props[i].Value = v
			return props
		}
	}
	return append(props, Prop{key, v})
}

func decodeFeature(b []byte) (rawFeature, error) {
	var f rawFeature
	err := eachField(b, func(num, wire, v uint64, body []byte) error {
		switch num {
		case 1:
			if wire == wireVarint {
				f.id = v
			}
		case 2:
			var err error
			f.tags, err = appendUint32s(f.tags, wire, v, body)
			return err
		case 3:
			if wire == wireVarint {
				// A proto2 enum keeps an unknown number out of the field, so
				// the type reads as UNKNOWN, which fails the tile below.
				if v <= typePolygon {
					f.typ = v
				} else {
					f.typ = typeUnknown
				}
			}
		case 4:
			var err error
			f.cmds, err = appendUint32s(f.cmds, wire, v, body)
			return err
		}
		return nil
	})
	return f, err
}

// appendUint32s reads a repeated uint32, packed or not: protobuf parsers
// accept both, whatever the schema says.
func appendUint32s(dst []uint32, wire, v uint64, body []byte) ([]uint32, error) {
	switch wire {
	case wireVarint:
		return append(dst, uint32(v)), nil
	case wireBytes:
		for len(body) > 0 {
			x, n := binary.Uvarint(body)
			if n <= 0 {
				return nil, fmt.Errorf("%w: packed varint", ErrMalformed)
			}
			dst = append(dst, uint32(x))
			body = body[n:]
		}
	}
	return dst, nil
}

func decodeValue(b []byte) (rawValue, error) {
	var r rawValue
	err := eachField(b, func(num, wire, v uint64, body []byte) error {
		switch {
		case num == 1 && wire == wireBytes:
			r.s, r.has[1] = string(body), true
		case num == 2 && wire == wireFixed32:
			r.f32, r.has[2] = math.Float32frombits(uint32(v)), true
		case num == 3 && wire == wireFixed64:
			r.f64, r.has[3] = math.Float64frombits(v), true
		case num == 4 && wire == wireVarint:
			r.i64, r.has[4] = int64(v), true
		case num == 5 && wire == wireVarint:
			r.u64, r.has[5] = v, true
		case num == 6 && wire == wireVarint:
			r.s64, r.has[6] = int64(v>>1)^-int64(v&1), true
		case num == 7 && wire == wireVarint:
			r.b, r.has[7] = v != 0, true
		}
		return nil
	})
	return r, err
}

// parse picks the field the Python's parse_value picks: the first set of
// bool, double, float, int, sint, string, uint, in that order.
func (r rawValue) parse() (Value, error) {
	switch {
	case r.has[7]:
		return Value{Kind: kindBool, B: r.b}, nil
	case r.has[3]:
		return Value{Kind: kindFloat, F: r.f64}, nil
	case r.has[2]:
		return Value{Kind: kindFloat, F: float64(r.f32)}, nil
	case r.has[4]:
		return Value{Kind: kindInt, I: r.i64}, nil
	case r.has[6]:
		return Value{Kind: kindInt, I: r.s64}, nil
	case r.has[1]:
		return Value{Kind: kindString, S: r.s}, nil
	case r.has[5]:
		if r.u64 > math.MaxInt64 {
			return Value{Kind: kindBigUint, U: r.u64}, nil
		}
		return Value{Kind: kindInt, I: int64(r.u64)}, nil
	}
	return Value{}, fmt.Errorf("%w: a value with no field set", ErrMalformed)
}

// parseGeometry follows decoder.py's parse_geometry, quirks and all, since
// which features survive an overzoom depends on them:
//
//   - A command integer below 8 (a count of zero) fails: its bin() string is
//     too short for the decoder's slicing, and int() raises.
//   - ClosePath ends a part for every type, and for polygons closes the ring
//     first. A MoveTo after some coordinates ends a part for lines and
//     polygons. Commands other than MoveTo, LineTo and ClosePath are skipped.
//   - Points keep only what follows the last ClosePath.
//   - Polygon rings with zero area are dropped. The first ring's winding,
//     whichever it is, marks exteriors; each ring of the other winding is a
//     hole of the polygon before it.
//   - The last ring of a polygon is not closed when no ClosePath ends it,
//     and its area sign is taken as it stands.
func parseGeometry(cmds []uint32, typ uint64) (geom, error) {
	if typ == typeUnknown {
		return geom{}, fmt.Errorf("%w: unknown geometry type", ErrMalformed)
	}
	var coords []ipt
	var parts [][]ipt
	var x, y int64
	for i := 0; i < len(cmds); {
		c := cmds[i]
		i++
		if c < 8 {
			return geom{}, fmt.Errorf("%w: command with no count", ErrMalformed)
		}
		cmd, count := c&7, int(c>>3)
		switch cmd {
		case 7:
			if typ == typePolygon {
				coords = closeRing(coords)
			}
			parts = append(parts, coords)
			coords = nil
		case 1, 2:
			if len(coords) > 0 && cmd == 1 && typ != typePoint {
				if typ == typePolygon {
					coords = closeRing(coords)
				}
				parts = append(parts, coords)
				coords = nil
			}
			if i+2*count > len(cmds) {
				return geom{}, fmt.Errorf("%w: geometry ends mid-command", ErrMalformed)
			}
			for k := 0; k < count; k++ {
				dx, dy := cmds[i], cmds[i+1]
				i += 2
				x += int64(dx>>1) ^ -int64(dx&1)
				y += int64(dy>>1) ^ -int64(dy&1)
				coords = append(coords, ipt{x, y})
			}
		}
	}
	switch typ {
	case typePoint:
		if len(coords) == 1 {
			return geom{kind: gPoint, pts: coords}, nil
		}
		return geom{kind: gMultiPoint, pts: coords}, nil
	case typeLineString:
		if len(parts) > 0 {
			if len(coords) > 0 {
				parts = append(parts, coords)
			}
			if len(parts) == 1 {
				return geom{kind: gLineString, lines: parts}, nil
			}
			return geom{kind: gMultiLineString, lines: parts}, nil
		}
		return geom{kind: gLineString, lines: [][]ipt{coords}}, nil
	}
	if len(coords) > 0 {
		parts = append(parts, coords)
	}
	var polys [][][]ipt
	var poly [][]ipt
	winding := 0
	for _, ring := range parts {
		a := areaSign(ring)
		if a == 0 {
			continue
		}
		if winding == 0 {
			winding = a
		}
		if a == winding {
			if poly != nil {
				polys = append(polys, poly)
			}
			poly = [][]ipt{ring}
		} else {
			poly = append(poly, ring)
		}
	}
	if poly != nil {
		polys = append(polys, poly)
	}
	if len(polys) == 1 {
		return geom{kind: gPolygon, polys: polys}, nil
	}
	return geom{kind: gMultiPolygon, polys: polys}, nil
}

func closeRing(c []ipt) []ipt {
	if len(c) > 0 && c[0] != c[len(c)-1] {
		c = append(c, c[0])
	}
	return c
}

// areaSign is decoder.py's _area_sign: over the ring as listed, without
// closing it.
func areaSign(r []ipt) int {
	var a float64
	for i := 0; i+1 < len(r); i++ {
		a += float64(r[i][0])*float64(r[i+1][1]) - float64(r[i+1][0])*float64(r[i][1])
	}
	switch {
	case a < 0:
		return -1
	case a > 0:
		return 1
	}
	return 0
}

// eachField calls fn for every field of a message: the varint or fixed value
// in v, or the body of a length-delimited one. Unknown fields and fields of
// an unexpected wire type are passed to fn, which ignores them, as protobuf
// parsers do.
func eachField(b []byte, fn func(num, wire, v uint64, body []byte) error) error {
	for len(b) > 0 {
		key, n := binary.Uvarint(b)
		if n <= 0 {
			return fmt.Errorf("%w: field key", ErrMalformed)
		}
		b = b[n:]
		num, wire := key>>3, key&7
		if num == 0 {
			return fmt.Errorf("%w: field number 0", ErrMalformed)
		}
		var v uint64
		var body []byte
		switch wire {
		case wireVarint:
			v, n = binary.Uvarint(b)
			if n <= 0 {
				return fmt.Errorf("%w: varint", ErrMalformed)
			}
			b = b[n:]
		case wireFixed64:
			if len(b) < 8 {
				return fmt.Errorf("%w: fixed64", ErrMalformed)
			}
			v, b = binary.LittleEndian.Uint64(b), b[8:]
		case wireFixed32:
			if len(b) < 4 {
				return fmt.Errorf("%w: fixed32", ErrMalformed)
			}
			v, b = uint64(binary.LittleEndian.Uint32(b)), b[4:]
		case wireBytes:
			var err error
			body, n, err = lengthDelimited(b)
			if err != nil {
				return err
			}
			b = b[n:]
		default:
			return fmt.Errorf("%w: wire type %d", ErrMalformed, wire)
		}
		if err := fn(num, wire, v, body); err != nil {
			return err
		}
	}
	return nil
}
