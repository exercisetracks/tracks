// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later

package main

import (
	"bytes"
	"os"
	"testing"
)

// The backend image builds go-pmtiles' command from its own copy of this
// module's go.mod and go.sum (backend/go-pmtiles/go.mod says why it has to be
// a copy). Without this, an update made here would leave the backend's
// extracts, and the all-in-one image's tile server, on the versions it was
// made to replace, and nothing would say so.
func TestTheBackendBuildsGoPmtilesFromTheseVersions(t *testing.T) {
	const copyDir = "../../backend/go-pmtiles/"
	for _, f := range []struct {
		name      string
		ownHeader bool // the copy keeps its own comment and module line
	}{
		{"go.mod", true},
		{"go.sum", false},
	} {
		ours, err := os.ReadFile(f.name)
		if err != nil {
			t.Fatal(err)
		}
		theirs, err := os.ReadFile(copyDir + f.name)
		if err != nil {
			t.Fatal(err)
		}
		if f.ownHeader {
			ours, theirs = belowModuleLine(t, ours), belowModuleLine(t, theirs)
		}
		if !bytes.Equal(ours, theirs) {
			t.Errorf("backend/go-pmtiles/%s is not this module's %s: copy it there "+
				"(for go.mod, everything below the module line)", f.name, f.name)
		}
	}
}

func belowModuleLine(t *testing.T, mod []byte) []byte {
	t.Helper()
	i := bytes.Index(mod, []byte("\nmodule "))
	if i < 0 {
		t.Fatal("go.mod has no module line")
	}
	end := bytes.IndexByte(mod[i+1:], '\n')
	if end < 0 {
		t.Fatal("go.mod ends at its module line")
	}
	return mod[i+1+end+1:]
}
