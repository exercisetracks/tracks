// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later

package mvt

import (
	"encoding/binary"
	"errors"
	"slices"
)

// errNo ends a walk early with the answer "no". A field that will not parse
// ends it the same way: these scans answer a question, they never fail.
var errNo = errors.New("no")

// EveryFeatureTagged says whether layer (a Tile.Layer message, as on the
// wire) has a feature, and every feature in it has key set to a plain string
// that listed accepts. It reads the keys, the values and each feature's tags,
// and steps over the geometry without decoding it: a walk over the bytes, with
// no feature built.
//
// A feature's last tag for key is the one that counts, because a reader
// builds a feature's properties as a map and a later tag replaces an earlier
// one (MapLibre's vector-tile-js does, and so did the Python decoder). A
// plain string is a Value message holding string_value and nothing else; if
// it repeats the field, the last one counts, as for any protobuf reader.
//
// It answers "no" whenever it is unsure: a feature without key, a value of
// any other kind, an index past the keys or the values, tags that are not
// packed (vector-tile-js cannot read those), anything malformed. A caller
// leaves something out only on "yes", so a doubt costs bytes, never a
// feature.
func EveryFeatureTagged(layer []byte, key string, listed func(value []byte) bool) bool {
	// Keys and values follow the features on the wire, so they are counted
	// first, in a walk of their own. A writer may list the same key twice,
	// so every index that holds it counts.
	var keyAt []uint64
	var nKeys, nValues uint64
	err := eachField(layer, func(num, wire, _ uint64, body []byte) error {
		switch num {
		case 3:
			if wire != wireBytes {
				return errNo
			}
			if string(body) == key {
				keyAt = append(keyAt, nKeys)
			}
			nKeys++
		case 4:
			if wire != wireBytes {
				return errNo
			}
			nValues++
		}
		return nil
	})
	if err != nil || len(keyAt) == 0 {
		return false
	}
	// The values some feature's tag points at: only those are read.
	used := make([]bool, nValues)
	features := 0
	err = eachField(layer, func(num, wire, _ uint64, body []byte) error {
		if num != 2 {
			return nil
		}
		if wire != wireBytes {
			return errNo
		}
		features++
		v, ok := lastTag(body, keyAt, nKeys, nValues)
		if !ok {
			return errNo
		}
		used[v] = true
		return nil
	})
	if err != nil || features == 0 {
		return false
	}
	var i uint64
	err = eachField(layer, func(num, _, _ uint64, body []byte) error {
		if num != 4 {
			return nil
		}
		if used[i] {
			if s, ok := plainString(body); !ok || !listed(s) {
				return errNo
			}
		}
		i++
		return nil
	})
	return err == nil
}

// lastTag is the value index of the feature's last tag whose key index is in
// keyAt. ok is false when there is none, when the tags are not packed, and
// when any tag is odd: a key without a value, or an index out of range.
func lastTag(feature []byte, keyAt []uint64, nKeys, nValues uint64) (v uint64, ok bool) {
	err := eachField(feature, func(num, wire, _ uint64, body []byte) error {
		if num != 2 {
			return nil
		}
		if wire != wireBytes {
			return errNo
		}
		for len(body) > 0 {
			k, n := binary.Uvarint(body)
			if n <= 0 {
				return errNo
			}
			body = body[n:]
			val, m := binary.Uvarint(body)
			if m <= 0 {
				return errNo
			}
			body = body[m:]
			if k >= nKeys || val >= nValues {
				return errNo
			}
			if slices.Contains(keyAt, k) {
				v, ok = val, true
			}
		}
		return nil
	})
	return v, ok && err == nil
}

// plainString is the string a Value message holds, when every field in it is
// a string_value.
func plainString(value []byte) ([]byte, bool) {
	var s []byte
	found := false
	err := eachField(value, func(num, wire, _ uint64, body []byte) error {
		if num != 1 || wire != wireBytes {
			return errNo
		}
		s, found = body, true
		return nil
	})
	return s, found && err == nil
}

// layerName is the name a reader takes from a Layer message: its last name
// field. ok is false when it has none, or the message does not parse.
func layerName(layer []byte) (name []byte, ok bool) {
	err := eachField(layer, func(num, wire, _ uint64, body []byte) error {
		if num != 1 {
			return nil
		}
		if wire != wireBytes {
			return errNo
		}
		name, ok = body, true
		return nil
	})
	return name, ok && err == nil
}
