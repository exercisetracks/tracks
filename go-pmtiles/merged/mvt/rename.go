// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later

// Package mvt is the vector-tile work of the merged tile: renaming a tile's
// layers without decoding it, and cutting a tile down to one of its children
// (overzoom.go). Its rules are the Python's, as written down in
// docs/merged-tiles-spec.md §3 and §5; the section numbers in comments here
// are that file's.
//
// The protobuf is read and written by hand. The vector-tile schema is seven
// small messages, and a generated decoder would materialise every feature of
// a layer that only needs its name changed, which is the whole cost the
// rename path exists to avoid.
package mvt

import (
	"encoding/binary"
	"errors"
	"fmt"
	"unicode/utf8"
)

// ErrMalformed is a tile whose protobuf cannot be read. The Python raises on
// the same tiles, and the request is a 500 there and here.
var ErrMalformed = errors.New("malformed vector tile")

const (
	wireVarint  = 0
	wireFixed64 = 1
	wireBytes   = 2
	wireFixed32 = 5
)

// AppendRenamed appends tile to dst with prefix put in front of every layer's
// name, and every other byte as it was (§3).
//
// It walks the Tile message field by field, exactly as rename_layers does
// (mt:159-197): every top-level field must be length-delimited; a field other
// than `layers` is re-emitted with a fresh key and length; inside a layer,
// length-delimited fields get a fresh key and length, and varint and fixed
// fields are copied as their raw bytes. For a tile written with minimal
// varints, which every encoder writes, that leaves each layer byte-identical
// apart from its name, and the goldens' layer_sha256 holds this to it.
//
// With no prefix the tile is appended untouched and not even parsed, as there
// (mt:161-162): the basemaps' bytes go through whatever they are.
func AppendRenamed(dst, tile []byte, prefix string) ([]byte, error) {
	return AppendRenamedWithout(dst, tile, prefix, nil)
}

// AppendRenamedWithout is AppendRenamed, leaving out each layer for which
// drop is true. drop is given the layer's name and its message as they are
// in tile, before the rename. A layer whose name cannot be read is never
// left out, and goes on to be renamed or refused as AppendRenamed would; the
// layers kept are byte for byte what AppendRenamed writes. A nil drop leaves
// out nothing, at no cost.
func AppendRenamedWithout(dst, tile []byte, prefix string, drop func(name, layer []byte) bool) ([]byte, error) {
	if prefix == "" && drop == nil {
		return append(dst, tile...), nil
	}
	i := 0
	for i < len(tile) {
		key, n := uvarint(tile[i:])
		if n <= 0 {
			return nil, fmt.Errorf("%w: tile field key", ErrMalformed)
		}
		i += n
		number, wire := key>>3, key&7
		if wire != wireBytes {
			return nil, fmt.Errorf("%w: unexpected wire type %d in a tile", ErrMalformed, wire)
		}
		payload, n, err := lengthDelimited(tile[i:])
		if err != nil {
			return nil, err
		}
		i += n
		if number != 3 {
			dst = appendField(dst, number, payload)
			continue
		}
		if drop != nil {
			if name, ok := layerName(payload); ok && drop(name, payload) {
				continue
			}
		}
		layer := payload
		if prefix != "" {
			if layer, err = renameLayer(payload, prefix); err != nil {
				return nil, err
			}
		}
		dst = appendField(dst, 3, layer)
	}
	return dst, nil
}

func renameLayer(payload []byte, prefix string) ([]byte, error) {
	out := make([]byte, 0, len(payload)+len(prefix)+4)
	j := 0
	for j < len(payload) {
		key, n := uvarint(payload[j:])
		if n <= 0 {
			return nil, fmt.Errorf("%w: layer field key", ErrMalformed)
		}
		start := j
		j += n
		switch key & 7 {
		case wireBytes:
			body, m, err := lengthDelimited(payload[j:])
			if err != nil {
				return nil, err
			}
			j += m
			if key>>3 == 1 {
				// The Python decodes the name as UTF-8 before prefixing it,
				// so a name that is not UTF-8 fails the tile there too.
				if !utf8.Valid(body) {
					return nil, fmt.Errorf("%w: layer name is not UTF-8", ErrMalformed)
				}
				name := make([]byte, 0, len(prefix)+len(body))
				body = append(append(name, prefix...), body...)
			}
			out = appendUvarint(out, key)
			out = appendUvarint(out, uint64(len(body)))
			out = append(out, body...)
		case wireVarint:
			_, m := uvarint(payload[j:])
			if m <= 0 {
				return nil, fmt.Errorf("%w: layer varint", ErrMalformed)
			}
			j += m
			out = append(out, payload[start:j]...)
		default:
			// Fixed64 is 8 bytes; anything else is taken as 4, as the Python
			// does (mt:193). Groups (3, 4) never appear in a vector tile.
			size := 4
			if key&7 == wireFixed64 {
				size = 8
			}
			if j+size > len(payload) {
				return nil, fmt.Errorf("%w: truncated fixed field", ErrMalformed)
			}
			j += size
			out = append(out, payload[start:j]...)
		}
	}
	return out, nil
}

func appendField(dst []byte, number uint64, payload []byte) []byte {
	dst = appendUvarint(dst, number<<3|wireBytes)
	dst = appendUvarint(dst, uint64(len(payload)))
	return append(dst, payload...)
}

func lengthDelimited(b []byte) ([]byte, int, error) {
	length, n := uvarint(b)
	if n <= 0 || length > uint64(len(b)-n) {
		return nil, 0, fmt.Errorf("%w: truncated length-delimited field", ErrMalformed)
	}
	end := n + int(length)
	return b[n:end], end, nil
}

// uvarint reads a varint, with n <= 0 when there is none (binary.Uvarint).
func uvarint(b []byte) (uint64, int) { return binary.Uvarint(b) }

func appendUvarint(dst []byte, v uint64) []byte {
	for v >= 0x80 {
		dst = append(dst, byte(v)|0x80)
		v >>= 7
	}
	return append(dst, byte(v))
}
