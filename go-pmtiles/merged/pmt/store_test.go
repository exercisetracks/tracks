// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later

package pmt

import "testing"

// TestAnMtimeJustBelowASecondIsVersionedAsPythonRoundsIt: the backend's
// version is int(st_mtime), and CPython builds st_mtime as the double
// sec + nsec*1e-9, which near 1.7e9 has a resolution of about 240 ns. An
// mtime that close below a whole second becomes the next second there;
// truncating the seconds here would then disagree with every `v` the
// backend hands out for that file, and each tile would be refused as stale.
func TestAnMtimeJustBelowASecondIsVersionedAsPythonRoundsIt(t *testing.T) {
	for _, c := range []struct {
		nsec int64
		want int64
	}{
		{0, 1700000000},
		{999999700, 1700000000},
		{999999999, 1700000001}, // int(1700000000 + 999999999 * 1e-9) in CPython
	} {
		id := Identity{Present: true, MtimeSec: 1700000000, MtimeNsec: c.nsec}
		if got := id.PythonMtime(); got != c.want {
			t.Errorf("nsec %d: %d, want %d", c.nsec, got, c.want)
		}
	}
	if got := (Identity{}).PythonMtime(); got != 0 {
		t.Errorf("a missing archive: %d, want 0", got)
	}
}
