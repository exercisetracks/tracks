// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// Busy time by thread for one zoom-in (z10 to z12), from a Chrome trace: the
// main thread against the tile workers, and the top functions on each. Uses
// lib.cjs's machine knobs; tells whether a map change should aim at drawing
// (the main thread, the GPU) or at tile parsing (the workers).
//
//   TRACKS_PERF_VP=3840x2160 TRACKS_PERF_CPU=4 node trace.cjs [qs]
const { resolveSite } = require("./config.cjs");
const { openPage } = require("./lib.cjs");

(async () => {
  const site = await resolveSite();
  const { page, close } = await openPage(process.argv[2] || "", site.regions);
  await page.evaluate(async ([c]) => {
    const map = window.__map, raf = () => new Promise((r) => requestAnimationFrame(r));
    map.jumpTo({ center: c, zoom: 10 });
    await raf(); await raf(); while (!(map.areTilesLoaded() && map.loaded())) await raf();
    await new Promise((r) => setTimeout(r, 1500));
  }, [site.center]);
  const cdp = await page.context().newCDPSession(page);
  const events = [];
  cdp.on("Tracing.dataCollected", (e) => events.push(...e.value));
  const done = new Promise((r) => cdp.once("Tracing.tracingComplete", r));
  await cdp.send("Profiler.enable");
  await cdp.send("Profiler.setSamplingInterval", { interval: 500 });
  await cdp.send("Profiler.start");
  await cdp.send("Tracing.start", { traceConfig: { includedCategories: ["devtools.timeline", "v8.execute", "disabled-by-default-devtools.timeline", "toplevel"] }, transferMode: "ReportEvents" });
  const wall = await page.evaluate(async ([c]) => {
    const map = window.__map, raf = () => new Promise((r) => requestAnimationFrame(r));
    const t0 = performance.now();
    map.jumpTo({ center: c, zoom: 12 });
    await raf(); await raf(); while (!(map.areTilesLoaded() && map.loaded())) await raf();
    return Math.round(performance.now() - t0);
  }, [site.center]);
  await cdp.send("Tracing.end");
  await done;
  // The main thread's JavaScript, by self time, grouped by function.
  const { profile } = await cdp.send("Profiler.stop");
  const self = {}, byId = new Map(profile.nodes.map((n) => [n.id, n]));
  const dt = profile.timeDeltas;
  profile.samples.forEach((id, i) => {
    const f = byId.get(id).callFrame;
    const k = `${f.functionName || "(anon)"} ${(f.url || "").split("/").pop().split("?")[0]}:${f.lineNumber}`;
    self[k] = (self[k] || 0) + (dt[i] || 0) / 1000;
  });
  const top = Object.entries(self).sort((a, b) => b[1] - a[1]).slice(0, 25);
  const names = {};
  for (const e of events) if (e.ph === "M" && e.name === "thread_name") names[`${e.pid}:${e.tid}`] = e.args.name;
  // Top-level tasks only, so nested slices are not counted twice.
  const busy = {};
  for (const e of events) {
    if (e.ph !== "X" || !e.dur || !["RunTask", "ThreadControllerImpl::RunTask"].includes(e.name)) continue;
    const t = names[`${e.pid}:${e.tid}`] || `${e.pid}:${e.tid}`;
    busy[t] = (busy[t] || 0) + e.dur / 1000;
  }
  const rows = Object.entries(busy).filter(([, ms]) => ms > 20).sort((a, b) => b[1] - a[1]);
  const workers = rows.filter(([t]) => /Worker/i.test(t)).reduce((a, [, ms]) => a + ms, 0);
  console.log("wall", wall, "ms");
  for (const [t, ms] of rows) console.log(t.padEnd(36), Math.round(ms));
  console.log("all workers".padEnd(36), Math.round(workers));
  console.log("\nmain thread, self time:");
  for (const [k, ms] of top) console.log(String(Math.round(ms)).padStart(6), k);
  await close();
  process.exit(0);
})();
