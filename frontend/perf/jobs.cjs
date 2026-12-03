// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// Where the tile work goes, by source: for one zoom-in, how many tile jobs
// each source ran and how long they took from request to loaded (which, on a
// busy page, includes waiting for a worker). Uses lib.cjs's machine knobs.
//
//   TRACKS_PERF_VP=3840x2160 TRACKS_PERF_CPU=4 node jobs.cjs [qs] [to=12]
//
// From z10 to `to` (12 by default; 11 is the one step zoom-ahead covers).
// Before the zoom it waits for the page to go quiet, zoom-ahead included:
// until no tile manager's out-of-view cache has changed size for 3 s, since
// zoom-ahead loads into those and runs no job the counters see.
const { resolveSite } = require("./config.cjs");
const { openPage } = require("./lib.cjs");

(async () => {
  const site = await resolveSite();
  const args = process.argv.slice(2);
  const qs = args.find((a) => !a.startsWith("to=")) || "";
  const to = +(args.find((a) => a.startsWith("to="))?.slice(3) || 12);
  const { page, close } = await openPage(qs, site.regions);
  const out = await page.evaluate(async ([c, to]) => {
    const S = window.__stats, map = window.__map;
    const raf = () => new Promise((r) => requestAnimationFrame(r));
    const settle = async () => { await raf(); await raf(); while (!(map.areTilesLoaded() && map.loaded())) await raf(); await new Promise((r) => setTimeout(r, 1500)); };
    const cached = () => Object.values(map.style.tileManagers).reduce((n, tm) => n + (tm._outOfViewCache?.order?.length || 0), 0);
    const quiet = async () => { let last = -1, since = performance.now(); for (;;) { await new Promise((r) => setTimeout(r, 250)); const n = cached(); if (n !== last) { last = n; since = performance.now(); } else if (performance.now() - since > 3000) return n; } };
    map.jumpTo({ center: c, zoom: 10 }); await settle();
    const q0 = performance.now();
    const ahead = await quiet();
    const fillMs = Math.round(performance.now() - q0 - 3000);
    const n0 = S.ends.length, t0 = performance.now();
    map.jumpTo({ center: c, zoom: to });
    await raf(); await raf();
    while (!(map.areTilesLoaded() && map.loaded())) await raf();
    const screen = Math.round(performance.now() - t0);
    await settle();
    const by = {};
    for (const e of S.ends.slice(n0)) { const b = (by[e.id] ||= { n: 0, ms: 0, max: 0 }); b.n++; b.ms += e.t1 - e.t0; b.max = Math.max(b.max, e.t1 - e.t0); }
    for (const b of Object.values(by)) { b.mean = Math.round(b.ms / b.n); b.ms = Math.round(b.ms); b.max = Math.round(b.max); }
    const ends = S.ends.slice(n0).map((e) => e.t1);
    return { to, screen, fillMs, cachedBefore: ahead, jobs: ends.length, wall: ends.length ? Math.round(Math.max(...ends) - t0) : 0, by };
  }, [site.center, to]);
  console.log(JSON.stringify(out, null, 1));
  await close();
  process.exit(0);
})();
