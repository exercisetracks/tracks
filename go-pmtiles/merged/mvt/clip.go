// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later

package mvt

import (
	"math"
	"sort"
)

// Clipping to the overzoom's box (§5, "Clip box", "Per feature").
//
// The Python intersects each geometry with the box using GEOS. GEOS is a
// general overlay engine, and the box is a rectangle, so this is the
// rectangle-only version of the same operation, written for this one job:
//
//   - Points are kept when they lie in the box, its edge included.
//   - Lines are cut with Liang-Barsky, segment by segment, against the closed
//     box. A segment that runs along the edge is kept, as GEOS keeps it.
//   - Polygons are cut ring by ring into chains that enter and leave through
//     the box's edge, and the chains are joined into rings by walking the
//     edge between them (a Weiler-Atherton walk, specialised to a rectangle).
//     Rings that never leave the box are kept whole; holes among them are put
//     back into whichever result contains them.
//
// The result's dimension is always the input's. Where the Python keeps a
// lower-dimensional result (a line that only touches the box comes out a
// Point; a polygon that only touches it, a LineString) this drops the
// feature: that is the "Go server deviations" section of the spec.
//
// Two things the Python gets from GEOS and this does not do, neither of which
// the goldens contain or MapLibre can show: GEOS nodes linework, so a line
// that crosses itself or another part of its feature, or touches the box edge
// from inside, comes out split at that point; and it removes overlapping
// stretches of a line. Here each part is cut only where it leaves the box.
// The spec's deviations section says so too.

type pt struct{ x, y float64 }

// box is the clip rectangle, closed.
type box struct{ x0, y0, x1, y1 float64 }

func (b box) contains(p pt) bool {
	return p.x >= b.x0 && p.x <= b.x1 && p.y >= b.y0 && p.y <= b.y1
}

// bounds is the bounding box of points.
func bounds(ps []pt) box {
	b := box{math.Inf(1), math.Inf(1), math.Inf(-1), math.Inf(-1)}
	for _, p := range ps {
		b.x0, b.x1 = math.Min(b.x0, p.x), math.Max(b.x1, p.x)
		b.y0, b.y1 = math.Min(b.y0, p.y), math.Max(b.y1, p.y)
	}
	return b
}

func (b box) within(c box) bool {
	return b.x0 >= c.x0 && b.x1 <= c.x1 && b.y0 >= c.y0 && b.y1 <= c.y1
}

func (b box) disjoint(c box) bool {
	return b.x1 < c.x0 || b.x0 > c.x1 || b.y1 < c.y0 || b.y0 > c.y1
}

// clipPoints keeps the points in the box. A MultiPoint's result is what GEOS
// gives for one: each point once, in coordinate order. A single Point is kept
// unclipped by the Python when it intersects the box (mt:225), which is the
// same thing.
func clipPoints(ps []pt, b box) []pt {
	var out []pt
	for _, p := range ps {
		if b.contains(p) {
			out = append(out, p)
		}
	}
	if len(out) < 2 {
		return out
	}
	sort.Slice(out, func(i, j int) bool {
		if out[i].x != out[j].x {
			return out[i].x < out[j].x
		}
		return out[i].y < out[j].y
	})
	n := 1
	for i := 1; i < len(out); i++ {
		if out[i] != out[n-1] {
			out[n] = out[i]
			n++
		}
	}
	return out[:n]
}

// clipSegment is Liang-Barsky against the closed box. ok is false when the
// segment misses the box. A coordinate cut at an edge is set to that edge
// exactly, so the chains of a polygon meet the edge where the walk expects.
func clipSegment(a, c pt, b box) (pt, pt, bool) {
	dx, dy := c.x-a.x, c.y-a.y
	t0, t1 := 0.0, 1.0
	e0, e1 := -1, -1 // which edge set t0 / t1: 0 x0, 1 x1, 2 y0, 3 y1
	clipT := func(p, q float64, edge int) bool {
		if p == 0 {
			return q >= 0
		}
		r := q / p
		if p < 0 {
			if r > t1 {
				return false
			}
			if r > t0 {
				t0, e0 = r, edge
			}
		} else {
			if r < t0 {
				return false
			}
			if r < t1 {
				t1, e1 = r, edge
			}
		}
		return true
	}
	if !clipT(-dx, a.x-b.x0, 0) || !clipT(dx, b.x1-a.x, 1) ||
		!clipT(-dy, a.y-b.y0, 2) || !clipT(dy, b.y1-a.y, 3) {
		return pt{}, pt{}, false
	}
	p, q := a, c
	if e0 >= 0 {
		p = b.snap(pt{a.x + t0*dx, a.y + t0*dy}, e0)
	}
	if e1 >= 0 {
		q = b.snap(pt{a.x + t1*dx, a.y + t1*dy}, e1)
	}
	return p, q, true
}

func (b box) snap(p pt, edge int) pt {
	switch edge {
	case 0:
		p.x = b.x0
	case 1:
		p.x = b.x1
	case 2:
		p.y = b.y0
	case 3:
		p.y = b.y1
	}
	p.x = math.Min(math.Max(p.x, b.x0), b.x1)
	p.y = math.Min(math.Max(p.y, b.y0), b.y1)
	return p
}

// clipLine cuts a line into the pieces of it inside the box. A piece is at
// least two distinct points; a line that only touches the box gives none.
func clipLine(line []pt, b box) [][]pt {
	lb := bounds(line)
	if lb.disjoint(b) {
		return nil
	}
	if lb.within(b) {
		if hasLength(line) {
			return [][]pt{line}
		}
		return nil
	}
	var out [][]pt
	var cur []pt
	flush := func() {
		if hasLength(cur) {
			out = append(out, cur)
		}
		cur = nil
	}
	for i := 0; i+1 < len(line); i++ {
		p, q, ok := clipSegment(line[i], line[i+1], b)
		if !ok {
			flush()
			continue
		}
		if len(cur) == 0 || cur[len(cur)-1] != p {
			flush()
			cur = append(cur, p)
		}
		cur = append(cur, q)
		if q != line[i+1] {
			flush() // left the box
		}
	}
	flush()
	return out
}

func hasLength(line []pt) bool {
	for i := 1; i < len(line); i++ {
		if line[i] != line[0] {
			return true
		}
	}
	return false
}

// polygon is an exterior ring and its holes, each without a closing point.
type polygon [][]pt

// signedArea is the shoelace sum of a ring without a closing point: positive
// for the orientation the encoder gives exteriors (§5, "Winding").
func signedArea(r []pt) float64 {
	var a float64
	for i := range r {
		j := i + 1
		if j == len(r) {
			j = 0
		}
		a += r[i].x*r[j].y - r[j].x*r[i].y
	}
	return a / 2
}

func reversed(r []pt) []pt {
	out := make([]pt, len(r))
	for i, p := range r {
		out[len(r)-1-i] = p
	}
	return out
}

// chain is a stretch of a ring inside the box, from the edge to the edge.
type chain struct {
	pts        []pt
	start, end float64 // positions of its ends along the box's edge
	used       bool
}

// clipPolygon intersects a polygon with the box, giving the polygons of the
// area they share. Rings are oriented first, exterior positive and holes
// negative, so the polygon's inside is always on a ring's left.
func clipPolygon(rings [][]pt, b box) []polygon {
	ext := rings[0]
	eb := bounds(ext)
	if eb.disjoint(b) {
		return nil
	}
	oriented := make([][]pt, len(rings))
	for i, p := range rings {
		if a := signedArea(p); (i == 0) != (a > 0) && a != 0 {
			p = reversed(p)
		}
		oriented[i] = p
	}
	if eb.within(b) {
		return []polygon{polygon(oriented)}
	}

	var chains []*chain
	var closedExt [][]pt // rings that never leave the box
	var closedHoles [][]pt
	for i, r := range oriented {
		cs, whole := cutRing(r, b)
		if whole != nil {
			if i == 0 {
				closedExt = append(closedExt, whole)
			} else {
				closedHoles = append(closedHoles, whole)
			}
			continue
		}
		chains = append(chains, cs...)
	}

	var exteriors [][]pt
	exteriors = append(exteriors, closedExt...)
	if len(chains) == 0 {
		// Nothing crosses the edge, so the edge is wholly inside the polygon
		// or wholly outside it; if inside, the box itself is an exterior.
		if len(closedExt) == 0 && boxInside(oriented, b) {
			exteriors = append(exteriors, b.ring())
		}
	} else {
		exteriors = append(exteriors, walk(chains, b)...)
	}

	var out []polygon
	for _, e := range exteriors {
		if signedArea(e) > 0 {
			out = append(out, polygon{e})
		}
	}
	for _, h := range closedHoles {
		if signedArea(h) == 0 {
			continue
		}
		for i := range out {
			if ringContainsRing(out[i][0], h) {
				out[i] = append(out[i], h)
				break
			}
		}
	}
	return out
}

// cutRing splits a ring into chains inside the box. If the ring never
// leaves the box it is returned whole instead.
//
// A stretch of the ring lying along the box's edge is kept when the
// polygon's inside is on the box's side of it, and dropped when it is on the
// outside: then the polygon only touches the box there, and the touch has no
// area to keep.
func cutRing(r []pt, b box) ([]*chain, []pt) {
	n := len(r)
	var chains []*chain
	var cur []pt
	broken := false
	flush := func() {
		if len(cur) >= 2 {
			chains = append(chains, &chain{pts: cur})
		}
		cur = nil
	}
	for i := 0; i < n; i++ {
		a, c := r[i], r[(i+1)%n]
		p, q, ok := clipSegment(a, c, b)
		if ok && p != q && b.onEdgeFacingOut(p, q) {
			ok = false
		}
		if !ok || (p == q && a != c) {
			// The edge leaves the box, or only touches it.
			broken = true
			flush()
			continue
		}
		if p == q {
			continue // a repeated vertex
		}
		if p != a {
			// Entered the box partway along this edge.
			broken = true
			flush()
		}
		if len(cur) > 0 && cur[len(cur)-1] != p {
			broken = true
			flush()
		}
		if len(cur) == 0 {
			cur = append(cur, p)
		}
		cur = append(cur, q)
		if q != c {
			// Left the box partway along it.
			broken = true
			flush()
		}
	}
	if !broken {
		if len(cur) > 0 && cur[len(cur)-1] == cur[0] {
			cur = cur[:len(cur)-1]
		}
		if len(cur) < 3 {
			return nil, nil
		}
		return nil, cur
	}
	flush()
	// The ring is a cycle: the last chain runs on into the first when they
	// meet inside the box.
	if len(chains) >= 2 {
		first, last := chains[0], chains[len(chains)-1]
		if last.pts[len(last.pts)-1] == first.pts[0] && !b.onEdge(first.pts[0]) {
			first.pts = append(last.pts, first.pts[1:]...)
			chains = chains[:len(chains)-1]
		}
	}
	for _, c := range chains {
		c.start = b.position(c.pts[0])
		c.end = b.position(c.pts[len(c.pts)-1])
	}
	return chains, nil
}

// walk joins chains into rings. From where a chain leaves the box, the edge
// is followed in the direction that keeps the box's inside on the left (the
// exteriors' direction) to the next place a chain enters, taking the corners
// on the way.
func walk(chains []*chain, b box) [][]pt {
	sorted := append([]*chain(nil), chains...)
	sort.SliceStable(sorted, func(i, j int) bool { return sorted[i].start < sorted[j].start })
	next := func(from float64) *chain {
		for _, c := range sorted {
			if !c.used && c.start >= from {
				return c
			}
		}
		for _, c := range sorted {
			if !c.used {
				return c
			}
		}
		return nil
	}
	per := b.perimeter()
	var rings [][]pt
	for _, start := range sorted {
		if start.used {
			continue
		}
		start.used = true
		ring := append([]pt(nil), start.pts...)
		cur := start
		for guard := 0; guard <= len(chains); guard++ {
			// The start chain is the way home, and counts as unused for it.
			start.used = false
			nc := next(cur.end)
			start.used = true
			if nc == nil {
				break
			}
			ring = b.appendCorners(ring, cur.end, nc.start, per)
			if nc == start {
				break
			}
			nc.used = true
			ring = appendDistinct(ring, nc.pts...)
			cur = nc
		}
		if len(ring) > 1 && ring[len(ring)-1] == ring[0] {
			ring = ring[:len(ring)-1]
		}
		if len(ring) >= 3 {
			rings = append(rings, ring)
		}
	}
	return rings
}

func appendDistinct(ring []pt, ps ...pt) []pt {
	for _, p := range ps {
		if len(ring) == 0 || ring[len(ring)-1] != p {
			ring = append(ring, p)
		}
	}
	return ring
}

func (b box) perimeter() float64 { return 2 * ((b.x1 - b.x0) + (b.y1 - b.y0)) }

// position is how far along the edge a point on it is, starting at (x0, y0)
// and going along y = y0 first: the direction with the box's inside on the
// left in these coordinates, which is the exteriors' orientation.
func (b box) position(p pt) float64 {
	w, h := b.x1-b.x0, b.y1-b.y0
	switch {
	case p.y == b.y0:
		return p.x - b.x0
	case p.x == b.x1:
		return w + (p.y - b.y0)
	case p.y == b.y1:
		return w + h + (b.x1 - p.x)
	case p.x == b.x0:
		return 2*w + h + (b.y1 - p.y)
	}
	// Not on the edge (it always is, the cuts are snapped to it): take the
	// nearest side.
	d := []float64{p.y - b.y0, b.x1 - p.x, b.y1 - p.y, p.x - b.x0}
	m := 0
	for i := range d {
		if d[i] < d[m] {
			m = i
		}
	}
	switch m {
	case 0:
		return p.x - b.x0
	case 1:
		return w + (p.y - b.y0)
	case 2:
		return w + h + (b.x1 - p.x)
	}
	return 2*w + h + (b.y1 - p.y)
}

func (b box) corners() [4]pt {
	return [4]pt{{b.x0, b.y0}, {b.x1, b.y0}, {b.x1, b.y1}, {b.x0, b.y1}}
}

func (b box) ring() []pt { c := b.corners(); return c[:] }

// appendCorners appends the corners passed going from position `from` to
// position `to` along the edge, then nothing else: the next chain supplies
// its own first point.
func (b box) appendCorners(ring []pt, from, to, per float64) []pt {
	w, h := b.x1-b.x0, b.y1-b.y0
	pos := [4]float64{0, w, w + h, 2*w + h}
	cs := b.corners()
	dist := to - from
	if dist < 0 {
		dist += per
	}
	// Corners in walking order after `from`.
	type cp struct {
		d float64
		p pt
	}
	var passed []cp
	for i := range cs {
		d := pos[i] - from
		if d <= 0 {
			d += per
		}
		if d < dist {
			passed = append(passed, cp{d, cs[i]})
		}
	}
	sort.Slice(passed, func(i, j int) bool { return passed[i].d < passed[j].d })
	for _, c := range passed {
		ring = appendDistinct(ring, c.p)
	}
	return ring
}

func (b box) onEdge(p pt) bool {
	return p.x == b.x0 || p.x == b.x1 || p.y == b.y0 || p.y == b.y1
}

// onEdgeFacingOut is a segment lying along one side of the box with the
// polygon's inside (its left) outside the box.
func (b box) onEdgeFacingOut(p, q pt) bool {
	dx, dy := q.x-p.x, q.y-p.y
	switch {
	case p.x == b.x0 && q.x == b.x0:
		return dy > 0
	case p.x == b.x1 && q.x == b.x1:
		return dy < 0
	case p.y == b.y0 && q.y == b.y0:
		return dx < 0
	case p.y == b.y1 && q.y == b.y1:
		return dx > 0
	}
	return false
}

// boxInside says whether the box lies inside the polygon, given that no ring
// crosses its edge: a corner, or failing that a side's midpoint, not on any
// ring decides it.
func boxInside(rings [][]pt, b box) bool {
	c := b.corners()
	tests := []pt{c[0], c[1], c[2], c[3],
		{(b.x0 + b.x1) / 2, b.y0}, {b.x1, (b.y0 + b.y1) / 2},
		{(b.x0 + b.x1) / 2, b.y1}, {b.x0, (b.y0 + b.y1) / 2}}
	for _, p := range tests {
		in, on := pointInRing(p, rings[0])
		if on {
			continue
		}
		if !in {
			return false
		}
		inHole := false
		edge := false
		for _, h := range rings[1:] {
			hin, hon := pointInRing(p, h)
			if hon {
				edge = true
				break
			}
			if hin {
				inHole = true
			}
		}
		if edge {
			continue
		}
		return !inHole
	}
	return false
}

// pointInRing is the even-odd test, with points on the ring reported apart.
func pointInRing(p pt, r []pt) (in, on bool) {
	n := len(r)
	for i := 0; i < n; i++ {
		a, c := r[i], r[(i+1)%n]
		if onSegment(p, a, c) {
			return false, true
		}
		if (a.y > p.y) != (c.y > p.y) {
			x := a.x + (p.y-a.y)*(c.x-a.x)/(c.y-a.y)
			if p.x < x {
				in = !in
			}
		}
	}
	return in, false
}

func onSegment(p, a, c pt) bool {
	cross := (c.x-a.x)*(p.y-a.y) - (c.y-a.y)*(p.x-a.x)
	if cross != 0 {
		return false
	}
	return p.x >= math.Min(a.x, c.x) && p.x <= math.Max(a.x, c.x) &&
		p.y >= math.Min(a.y, c.y) && p.y <= math.Max(a.y, c.y)
}

// ringContainsRing says whether hole h lies in ring r, by the first of its
// points that is not on r.
func ringContainsRing(r, h []pt) bool {
	for _, p := range h {
		in, on := pointInRing(p, r)
		if !on {
			return in
		}
	}
	return false
}
