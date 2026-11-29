// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later

package mvt

import (
	"fmt"
)

// Buffer is how far past the tile edge an overzoomed tile keeps geometry, in
// tile units (mt:76): wider than any line or label halo drawn from it.
const Buffer = 256

// AppendOverzoom appends the child of tile that is dz zooms below it, at
// offset (cx, cy) among its children, with prefix on its layer names (§5).
// Geometry is scaled to the child's grid and clipped to the child plus
// Buffer; properties and ids are kept, so a route's feat_key still drives its
// hover. A tile with nothing left in the child appends nothing.
func AppendOverzoom(dst, tile []byte, prefix string, dz, cx, cy int) ([]byte, error) {
	layers, err := decode(tile)
	if err != nil {
		return nil, err
	}
	scale := float64(int64(1) << dz)
	clip := box{-Buffer, -Buffer, outExtent + Buffer, outExtent + Buffer}
	offX, offY := -float64(cx*outExtent), -float64(cy*outExtent)
	var out []outLayer
	for _, l := range layers {
		if l.extent == 0 {
			// 4096 / 0 is a ZeroDivisionError in the Python.
			return nil, fmt.Errorf("%w: layer %q has extent 0", ErrMalformed, l.name)
		}
		k := float64(outExtent) / float64(l.extent) * scale
		tf := func(p ipt) pt { return pt{k*float64(p[0]) + offX, k*float64(p[1]) + offY} }
		var feats []outFeature
		for i := range l.features {
			f := &l.features[i]
			of, ok := cut(f.geom, tf, clip)
			if !ok {
				continue
			}
			of.id, of.props = f.id, f.props
			feats = append(feats, of)
		}
		if len(feats) > 0 {
			out = append(out, outLayer{name: prefix + l.name, features: feats})
		}
	}
	if len(out) == 0 {
		return dst, nil
	}
	return encodeTile(dst, out)
}

// cut transforms and clips one feature's geometry. ok is false when the
// feature is dropped: shapely could not build it (mt:218-221), or nothing of
// its own dimension is left in the box.
func cut(g geom, tf func(ipt) pt, clip box) (outFeature, bool) {
	switch g.kind {
	case gPoint, gMultiPoint:
		ps := make([]pt, len(g.pts))
		for i, p := range g.pts {
			ps[i] = tf(p)
		}
		if g.kind == gPoint {
			if !clip.contains(ps[0]) {
				return outFeature{}, false
			}
		} else if ps = clipPoints(ps, clip); len(ps) == 0 {
			return outFeature{}, false
		}
		return outFeature{kind: outPoint, pts: ps}, true

	case gLineString, gMultiLineString:
		var pieces [][]pt
		for _, line := range g.lines {
			// shapely refuses a line of one point, and a multi-line with an
			// empty part; a single line of none is empty, which is dropped
			// all the same.
			if len(line) < 2 {
				return outFeature{}, false
			}
		}
		for _, line := range g.lines {
			ps := make([]pt, len(line))
			for i, p := range line {
				ps[i] = tf(p)
			}
			pieces = append(pieces, clipLine(ps, clip)...)
		}
		if len(pieces) == 0 {
			return outFeature{}, false
		}
		return outFeature{kind: outLine, lines: pieces}, true

	default:
		var polys []polygon
		for _, poly := range g.polys {
			for _, r := range poly {
				if len(r) < 3 {
					return outFeature{}, false
				}
			}
		}
		for _, poly := range g.polys {
			rings := make([][]pt, len(poly))
			for i, r := range poly {
				if len(r) > 1 && r[0] == r[len(r)-1] {
					r = r[:len(r)-1]
				}
				ps := make([]pt, len(r))
				for j, p := range r {
					ps[j] = tf(p)
				}
				rings[i] = ps
			}
			polys = append(polys, clipPolygon(rings, clip)...)
		}
		if len(polys) == 0 {
			return outFeature{}, false
		}
		return outFeature{kind: outPolygon, polys: polys}, true
	}
}
