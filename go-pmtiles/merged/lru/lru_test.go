// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later

package lru

import "testing"

// TestTheCacheNeverHoldsMoreThanItsBound: the tile and directory caches are
// the server's memory bound, so a cache that let its cost drift past its
// maximum would be an unbounded one under a crawler walking the grid.
func TestTheCacheNeverHoldsMoreThanItsBound(t *testing.T) {
	c := New[int, int](16 * 100)
	for i := 0; i < 10000; i++ {
		c.Add(i, i, 7)
		if c.Cost() > 16*100 {
			t.Fatalf("cost %d after %d adds, bound %d", c.Cost(), i+1, 16*100)
		}
	}
	if _, ok := c.Get(9999); !ok {
		t.Error("the newest entry was evicted")
	}
	if _, ok := c.Get(0); ok {
		t.Error("the oldest entry survived 10000 adds")
	}
}

// TestACacheOfSizeZeroHoldsNothing: -tile-cache-mb 0 is how cold tiles are
// measured, so it must really cache nothing.
func TestACacheOfSizeZeroHoldsNothing(t *testing.T) {
	c := New[int, int](0)
	c.Add(1, 1, 1)
	if _, ok := c.Get(1); ok || c.Cost() != 0 {
		t.Error("a zero-sized cache kept an entry")
	}
}
