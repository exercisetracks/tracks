// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// A refused merged tile means "check the tile versions now".
//
// The Go tile server answers a merged tile requested under a version it no
// longer holds with a 409 (docs/merged-tiles-spec.md, "Go server deviations",
// 3), and MapLibre leaves that tile blank. Before this, it stayed blank until
// the version watcher's next poll: 10 s while an area builds, 5 minutes when
// the map is idle. Now each 409 asks the watcher to look at once, and the
// refused tiles are retried after the look, under whatever version it found.
//
// The retry is needed even when the look finds nothing new. A tile requested
// under the old version just before the watcher moved on comes back 409
// after the move: the versions have not changed since, but the tile still has
// to be fetched again under the new one.
//
// A burst of 409s (a whole screen of tiles) is one check. Checks are at least
// RECHECK_MIN_MS apart, and the gap doubles, up to RECHECK_MAX_MS, after each
// check that found no change, so a disagreement the check cannot settle (a
// server whose version mapping differs from the browser's) costs a request
// every few minutes, not every few seconds. A check that finds a change sets
// the gap back to the minimum.

export const RECHECK_MIN_MS = 5000;
export const RECHECK_MAX_MS = 300_000;

/**
 * A throttled recheck.
 *
 * - `check()` looks at the versions and reloads what changed. It resolves to
 *   whether anything changed.
 * - `retry(tiles)` is then given every tile poked since the last retry.
 *
 * `poke(tile)` asks for a check: at once when the last one started at least
 * the current gap ago, else at the end of the gap. A poke while a check runs
 * only adds its tile, which that check's retry then takes: MapLibre marks a
 * tile errored before it reports the error, so the retry finds it errored.
 */
export function createStaleTileRecheck({
  check,
  retry,
  minMs = RECHECK_MIN_MS,
  maxMs = RECHECK_MAX_MS,
  now = () => Date.now(),
  setTimer = (fn, ms) => setTimeout(fn, ms),
  clearTimer = (t) => clearTimeout(t),
}) {
  let tiles = new Map();
  let lastStart = -Infinity;
  let gap = minMs;
  let timer = null;
  let running = false;
  let disposed = false;

  async function run() {
    running = true;
    lastStart = now();
    let changed = false;
    try {
      changed = !!(await check());
    } catch { /* a failed check is one that found nothing */ }
    running = false;
    if (disposed) return;
    gap = changed ? minMs : Math.min(gap * 2, maxMs);
    const batch = [...tiles.values()];
    tiles = new Map();
    if (batch.length) {
      try { retry(batch); } catch { /* the map went away */ }
    }
  }

  function poke(tile) {
    if (disposed) return;
    if (tile) tiles.set(`${tile.sourceId}:${tile.z}/${tile.x}/${tile.y}`, tile);
    if (running || timer !== null) return;
    const wait = lastStart + gap - now();
    if (wait <= 0) {
      run();
      return;
    }
    timer = setTimer(() => {
      timer = null;
      if (!disposed) run();
    }, wait);
  }

  function dispose() {
    disposed = true;
    if (timer !== null) clearTimer(timer);
    timer = null;
    tiles = new Map();
  }

  return { poke, dispose };
}
