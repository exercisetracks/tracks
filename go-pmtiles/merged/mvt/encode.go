// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later

package mvt

import (
	"encoding/binary"
	"fmt"
	"math"
)

// The encoder is mapbox-vector-tile's encode with y_coord_down and extents
// 4096 (§5, "Re-encode"), field for field. Fields are written in field-number
// order, as Python's protobuf serialises them, so a layer whose geometry
// comes out the same comes out byte for byte the same.

const outExtent = 4096

type outKind uint8

const (
	outPoint outKind = iota
	outLine
	outPolygon
)

type outFeature struct {
	id    uint64
	props []Prop
	kind  outKind
	pts   []pt      // outPoint
	lines [][]pt    // outLine
	polys []polygon // outPolygon
}

type outLayer struct {
	name     string
	features []outFeature
}

// valueKey is the identity the Python's per-layer value dict gives a value:
// numbers by numeric value, so 1 and 1.0 are one entry and whichever comes
// first decides its type (Suspected bugs, 7); strings by text. Booleans have
// a dict of their own (§5, "Properties").
type valueKey struct {
	kind uint8 // 0 string, 1 integral number, 2 other float
	s    string
	i    int64
	bits uint64
}

func keyOf(v Value) (valueKey, bool) {
	switch v.Kind {
	case kindString:
		return valueKey{kind: 0, s: v.S}, true
	case kindInt:
		return valueKey{kind: 1, i: v.I}, true
	case kindFloat:
		if math.IsNaN(v.F) {
			// NaN != NaN, so Python's dict never finds an earlier one.
			return valueKey{}, false
		}
		if v.F == math.Trunc(v.F) && v.F >= -(1<<63) && v.F < 1<<63 {
			return valueKey{kind: 1, i: int64(v.F)}, true
		}
		return valueKey{kind: 2, bits: math.Float64bits(v.F)}, true
	}
	return valueKey{}, false
}

type layerEncoder struct {
	keys     []string
	keyIdx   map[string]uint32
	values   [][]byte // encoded Value messages
	valueIdx map[valueKey]uint32
	boolIdx  [2]int64 // index+1 of false/true, 0 when unseen
	features []byte
	geomBuf  []uint32
	tagBuf   []uint32
}

// encodeTile appends a Tile of layers to dst.
func encodeTile(dst []byte, layers []outLayer) ([]byte, error) {
	seen := map[string]bool{}
	for _, l := range layers {
		if l.name == "" {
			return nil, fmt.Errorf("%w: a layer name can not be empty", ErrMalformed)
		}
		if seen[l.name] {
			return nil, fmt.Errorf("%w: layer %q twice", ErrMalformed, l.name)
		}
		seen[l.name] = true
		body, err := encodeLayer(l)
		if err != nil {
			return nil, err
		}
		dst = appendField(dst, 3, body)
	}
	return dst, nil
}

func encodeLayer(l outLayer) ([]byte, error) {
	e := &layerEncoder{keyIdx: map[string]uint32{}, valueIdx: map[valueKey]uint32{}}
	for i := range l.features {
		if err := e.addFeature(&l.features[i]); err != nil {
			return nil, err
		}
	}
	var out []byte
	out = appendField(out, 1, []byte(l.name))
	out = append(out, e.features...)
	for _, k := range e.keys {
		out = appendField(out, 3, []byte(k))
	}
	for _, v := range e.values {
		out = appendField(out, 4, v)
	}
	out = appendUvarint(out, 5<<3|wireVarint)
	out = appendUvarint(out, outExtent)
	out = appendUvarint(out, 15<<3|wireVarint)
	out = appendUvarint(out, 2)
	return out, nil
}

func (e *layerEncoder) addFeature(f *outFeature) error {
	geom := e.encodeGeometry(f)
	if len(geom) == 0 {
		// Nothing left after rounding: the Python does not write the
		// feature, but still writes its layer.
		return nil
	}
	tags := e.tagBuf[:0]
	for _, p := range f.props {
		ki, ok := e.keyIdx[p.Key]
		if !ok {
			ki = uint32(len(e.keys))
			e.keys = append(e.keys, p.Key)
			e.keyIdx[p.Key] = ki
		}
		vi, err := e.valueIndex(p.Value)
		if err != nil {
			return err
		}
		tags = append(tags, ki, vi)
	}
	e.tagBuf = tags

	var body []byte
	body = appendUvarint(body, 1<<3|wireVarint)
	body = appendUvarint(body, f.id)
	if len(tags) > 0 {
		body = appendPacked(body, 2, tags)
	}
	typ := uint64(typePoint)
	switch f.kind {
	case outLine:
		typ = typeLineString
	case outPolygon:
		typ = typePolygon
	}
	body = appendUvarint(body, 3<<3|wireVarint)
	body = appendUvarint(body, typ)
	body = appendPacked(body, 4, geom)
	e.features = appendField(e.features, 2, body)
	return nil
}

func (e *layerEncoder) valueIndex(v Value) (uint32, error) {
	if v.Kind == kindBool {
		b := 0
		if v.B {
			b = 1
		}
		if e.boolIdx[b] == 0 {
			e.values = append(e.values, encodeValue(v))
			e.boolIdx[b] = int64(len(e.values))
		}
		return uint32(e.boolIdx[b] - 1), nil
	}
	if v.Kind == kindBigUint {
		// Python's int_value is an int64, and setting it to more raises.
		return 0, fmt.Errorf("%w: integer value %d out of range", ErrMalformed, v.U)
	}
	k, dedup := keyOf(v)
	if dedup {
		if i, ok := e.valueIdx[k]; ok {
			return i, nil
		}
	}
	i := uint32(len(e.values))
	e.values = append(e.values, encodeValue(v))
	if dedup {
		e.valueIdx[k] = i
	}
	return i, nil
}

func encodeValue(v Value) []byte {
	var b []byte
	switch v.Kind {
	case kindString:
		b = appendField(b, 1, []byte(v.S))
	case kindFloat:
		b = appendUvarint(b, 3<<3|wireFixed64)
		b = binary.LittleEndian.AppendUint64(b, math.Float64bits(v.F))
	case kindInt:
		b = appendUvarint(b, 4<<3|wireVarint)
		b = appendUvarint(b, uint64(v.I))
	case kindBool:
		b = appendUvarint(b, 7<<3|wireVarint)
		if v.B {
			b = append(b, 1)
		} else {
			b = append(b, 0)
		}
	}
	return b
}

func appendPacked(dst []byte, num uint64, vs []uint32) []byte {
	n := 0
	for _, v := range vs {
		n += uvarintLen(uint64(v))
	}
	dst = appendUvarint(dst, num<<3|wireBytes)
	dst = appendUvarint(dst, uint64(n))
	for _, v := range vs {
		dst = appendUvarint(dst, uint64(v))
	}
	return dst
}

func uvarintLen(v uint64) int {
	n := 1
	for v >= 0x80 {
		v >>= 7
		n++
	}
	return n
}

// round is Python's round(): half to even. Only vertices the clip made can
// be fractional (§5, "Rounding").
func round(f float64) int64 { return int64(math.RoundToEven(f)) }

func zigzag(v int64) uint32 { return uint32((v << 1) ^ (v >> 63)) }

const (
	cmdMoveTo    = 1
	cmdLineTo    = 2
	cmdClosePath = 7
)

func command(id, count int) uint32 { return uint32(count<<3 | id) }

// geomWriter is GeometryEncoder: one cursor across a feature's parts.
type geomWriter struct {
	out          []uint32
	lastX, lastY int64
}

// arc is encode_arc: a MoveTo and a LineTo of every point that moves, or
// nothing if none does.
func (w *geomWriter) arc(ps [][2]int64) bool {
	if len(ps) == 0 {
		return false
	}
	start := len(w.out)
	x, y := ps[0][0], ps[0][1]
	w.out = append(w.out, command(cmdMoveTo, 1), zigzag(x-w.lastX), zigzag(y-w.lastY), 0)
	lx, ly := x, y
	pairs := 0
	for _, p := range ps[1:] {
		dx, dy := p[0]-lx, p[1]-ly
		if dx == 0 && dy == 0 {
			continue
		}
		w.out = append(w.out, zigzag(dx), zigzag(dy))
		lx, ly = p[0], p[1]
		pairs++
	}
	if pairs == 0 {
		w.out = w.out[:start]
		return false
	}
	w.out[start+3] = command(cmdLineTo, pairs)
	w.lastX, w.lastY = lx, ly
	return true
}

func (w *geomWriter) ring(ps [][2]int64) bool {
	if !w.arc(ps) {
		return false
	}
	w.out = append(w.out, command(cmdClosePath, 1))
	return true
}

func roundAll(ps []pt) [][2]int64 {
	out := make([][2]int64, len(ps))
	for i, p := range ps {
		out[i] = [2]int64{round(p.x), round(p.y)}
	}
	return out
}

func intArea(r [][2]int64) int64 {
	var a int64
	for i := range r {
		j := (i + 1) % len(r)
		a += r[i][0]*r[j][1] - r[j][0]*r[i][1]
	}
	return a
}

func reverseInts(r [][2]int64) {
	for i, j := 0, len(r)-1; i < j; i, j = i+1, j-1 {
		r[i], r[j] = r[j], r[i]
	}
}

func (e *layerEncoder) encodeGeometry(f *outFeature) []uint32 {
	w := geomWriter{out: e.geomBuf[:0]}
	switch f.kind {
	case outPoint:
		w.out = append(w.out, command(cmdMoveTo, len(f.pts)))
		var lx, ly int64
		for _, p := range f.pts {
			x, y := round(p.x), round(p.y)
			w.out = append(w.out, zigzag(x-lx), zigzag(y-ly))
			lx, ly = x, y
		}
	case outLine:
		for _, l := range f.lines {
			w.arc(roundAll(l))
		}
	case outPolygon:
		// enforce_polygon_winding_order: round, then orient the exterior
		// positive and the holes negative (shapely.orient, sign 1.0). Then
		// encode_polygon: without its exterior a polygon writes nothing.
		for _, poly := range f.polys {
			for i, r := range poly {
				ri := roundAll(r)
				a := intArea(ri)
				if (i == 0 && a < 0) || (i > 0 && a > 0) {
					reverseInts(ri)
				}
				if !w.ring(ri) && i == 0 {
					break
				}
			}
		}
	}
	e.geomBuf = w.out
	return w.out
}
