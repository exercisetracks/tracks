// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later

// Package lru is a least-recently-used cache bounded by a cost (bytes,
// usually) rather than by a count of entries.
//
// Both caches in this server hold things of very different sizes: a merged
// tile is anything from a few hundred bytes to a few hundred kilobytes, and a
// PMTiles leaf directory from a handful of entries to tens of thousands. A
// count bound would either waste memory on small entries or blow through it on
// big ones, so every entry carries its cost and the bound is on the sum.
//
// The cache is split into shards, each with its own lock, so that requests on
// every core do not queue on one mutex just to look something up. A shard's
// lock is held only for the map and list operations, never while a value is
// being made: callers build on a miss and Add afterwards, so two requests for
// the same missing key may both build it. That is deliberate. Building is pure
// (the same inputs give the same bytes), and a per-key wait would add a lock
// on the hot path to save work that only happens when two browsers ask for the
// same cold tile in the same few milliseconds.
package lru

import (
	"hash/maphash"
	"sync"
)

const shardCount = 16

// Cache maps K to V, evicting the least recently used entries of a shard once
// the shard's entries cost more than its share of the bound.
type Cache[K comparable, V any] struct {
	seed   maphash.Seed
	shards [shardCount]shard[K, V]
}

type shard[K comparable, V any] struct {
	mu    sync.Mutex
	items map[K]*entry[K, V]
	// head is the most recently used entry, tail the least. A hand-rolled
	// list rather than container/list keeps V unboxed.
	head, tail *entry[K, V]
	cost, max  int64
}

type entry[K comparable, V any] struct {
	key        K
	value      V
	cost       int64
	prev, next *entry[K, V]
}

// New is a cache holding at most maxCost in total. A maxCost of zero or less
// makes a cache that holds nothing, which is how a cold run is measured.
func New[K comparable, V any](maxCost int64) *Cache[K, V] {
	c := &Cache[K, V]{seed: maphash.MakeSeed()}
	per := maxCost / shardCount
	if maxCost > 0 && per == 0 {
		per = 1
	}
	for i := range c.shards {
		c.shards[i].items = make(map[K]*entry[K, V])
		c.shards[i].max = per
	}
	return c
}

func (c *Cache[K, V]) shard(k K) *shard[K, V] {
	return &c.shards[maphash.Comparable(c.seed, k)%shardCount]
}

// Get returns the value for k and marks it recently used.
func (c *Cache[K, V]) Get(k K) (V, bool) {
	s := c.shard(k)
	s.mu.Lock()
	defer s.mu.Unlock()
	e, ok := s.items[k]
	if !ok {
		var zero V
		return zero, false
	}
	s.moveToFront(e)
	return e.value, true
}

// Add stores v under k at the given cost, evicting older entries to make
// room. An entry that alone costs more than a shard may hold is not stored:
// it would only evict everything else and then itself.
func (c *Cache[K, V]) Add(k K, v V, cost int64) {
	s := c.shard(k)
	if cost > s.max {
		return
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if e, ok := s.items[k]; ok {
		s.cost += cost - e.cost
		e.value, e.cost = v, cost
		s.moveToFront(e)
	} else {
		e := &entry[K, V]{key: k, value: v, cost: cost}
		s.items[k] = e
		s.pushFront(e)
		s.cost += cost
	}
	for s.cost > s.max && s.tail != nil {
		old := s.tail
		s.unlink(old)
		delete(s.items, old.key)
		s.cost -= old.cost
	}
}

// Cost is the total cost of what is held now, for tests and logging.
func (c *Cache[K, V]) Cost() int64 {
	var n int64
	for i := range c.shards {
		s := &c.shards[i]
		s.mu.Lock()
		n += s.cost
		s.mu.Unlock()
	}
	return n
}

func (s *shard[K, V]) pushFront(e *entry[K, V]) {
	e.prev, e.next = nil, s.head
	if s.head != nil {
		s.head.prev = e
	}
	s.head = e
	if s.tail == nil {
		s.tail = e
	}
}

func (s *shard[K, V]) unlink(e *entry[K, V]) {
	if e.prev != nil {
		e.prev.next = e.next
	} else {
		s.head = e.next
	}
	if e.next != nil {
		e.next.prev = e.prev
	} else {
		s.tail = e.prev
	}
	e.prev, e.next = nil, nil
}

func (s *shard[K, V]) moveToFront(e *entry[K, V]) {
	if s.head == e {
		return
	}
	s.unlink(e)
	s.pushFront(e)
}
