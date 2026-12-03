// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// What the drivers share: the browser, the page, the step timer, the request
// summary. Requiring it starts the proxy.
const fs = require("fs");
const os = require("os");
const path = require("path");
const http = require("http");
const { chromium } = require("playwright");
const { PORT } = require("./proxy.cjs");
const { RESULTS } = require("./config.cjs");

// Headless, but on the real GPU. Without these flags headless Chromium draws in
// software (SwiftShader) and every frame time means nothing.
const GPU = ["--use-gl=angle", "--use-angle=gl-egl", "--ignore-gpu-blocklist", "--enable-gpu"];
// The machine being imitated. By default the dev machine's own browser at
// 1600x1000. TRACKS_PERF_VP=3840x2160 and TRACKS_PERF_DPR set the screen
// (a 4K monitor is usually 1 or 1.5); TRACKS_PERF_CPU=4 slows the page and its
// workers fourfold through Chrome's own throttling, for a low-power laptop.
// The GPU cannot be slowed this way: fill cost shows as frame time at higher
// pixel counts instead.
const [vw, vh] = (process.env.TRACKS_PERF_VP || "1600x1000").split("x").map(Number);
const VIEWPORT = { width: vw, height: vh };
const DPR = +(process.env.TRACKS_PERF_DPR || 1);
const CPU = +(process.env.TRACKS_PERF_CPU || 1);

// GET on the proxy's own endpoints.
const get = (p) =>
  new Promise((ok, no) =>
    http
      .get({ host: "127.0.0.1", port: PORT, path: p }, (r) => {
        let b = "";
        r.on("data", (c) => (b += c));
        r.on("end", () => ok(JSON.parse(b)));
      })
      .on("error", no),
  );

// A new profile, so every run starts with an empty HTTP cache.
async function openPage(qs = "", regions = [], { args = [] } = {}) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "tracks-perf-"));
  const ctx = await chromium.launchPersistentContext(dir, { headless: true, args: [...GPU, ...args], viewport: VIEWPORT, deviceScaleFactor: DPR });
  const page = ctx.pages()[0] || (await ctx.newPage());
  if (CPU > 1) await (await ctx.newCDPSession(page)).send("Emulation.setCPUThrottlingRate", { rate: CPU });
  const errs = [];
  page.on("pageerror", (e) => errs.push(String(e).slice(0, 200)));
  // The page runs signed out; it is handed the installed areas (perf.jsx).
  await page.addInitScript((r) => (window.__perfRegions = r), regions);
  const t0 = Date.now();
  await page.goto(`http://localhost:${PORT}/perf/perf.html${qs ? "?" + qs : ""}`);
  await page.waitForFunction(() => window.__ready === true && window.__map, null, { timeout: 90000 });
  await page.evaluate(STEP);
  return {
    page, dir, errs, t0,
    close: async () => {
      await ctx.close();
      fs.rmSync(dir, { recursive: true, force: true });
    },
  };
}

// One step, timed in the page from the camera move:
//   tFirst ("screen"): until every tile in view is loaded and drawn;
//   tLast  ("done"):   until the last tile job the move started has finished,
//                      re-parses included.
// After the screen is complete it waits `dwell` ms, up to eight times, until no
// tile job or reload has started in that time, so late work is counted.
const STEP = `(() => {
  const S = window.__stats, map = window.__map;
  window.__step = async (cam, dwell, how) => {
    const sum = (o) => Object.values(o).reduce((a, b) => a + b, 0);
    const snap = () => ({ rel: S.reloads.length, res: S.resets.length, dropped: S.resets.reduce((a, r) => a + r.dropped, 0),
      upd: S.updLayers.length, loads: { ...S.loads }, hits: { ...S.hits }, errors: { ...S.errors } });
    const raf = () => new Promise((r) => requestAnimationFrame(() => r()));
    const loadedNow = () => map.areTilesLoaded() && map.loaded();
    const waitLoaded = async () => { const t = performance.now(); await raf(); await raf();
      while (!loadedNow()) { if (performance.now() - t > 60000) return false; await raf(); } return true; };
    const b = snap();
    const t0 = performance.now();
    if (how === "ease") { const done = new Promise((r) => map.once("moveend", r)); map.easeTo({ ...cam, duration: 300 }); await done; }
    else if (how === "visible") document.dispatchEvent(new Event("visibilitychange"));
    else if (cam) map.jumpTo(cam);
    await waitLoaded();
    const tFirst = performance.now() - t0;
    for (let i = 0; i < 8; i++) {
      const n0 = sum(S.loads), r0 = S.reloads.length;
      await new Promise((r) => setTimeout(r, dwell));
      if (sum(S.loads) === n0 && S.reloads.length === r0 && loadedNow()) break;
      await waitLoaded();
    }
    const ends = S.ends.filter((e) => e.t0 >= t0).map((e) => e.t1);
    const tLast = ends.length ? Math.max(...ends) - t0 : tFirst;
    const a = snap();
    const d = (k) => { const o = {}; for (const id of new Set([...Object.keys(a[k]), ...Object.keys(b[k])])) {
      const v = (a[k][id] || 0) - (b[k][id] || 0); if (v) o[id] = v; } return o; };
    const relBy = {}; for (const r of S.reloads.slice(b.rel)) relBy[r.id] = (relBy[r.id] || 0) + 1;
    return { tFirst: Math.round(tFirst), tLast: Math.round(Math.max(tLast, tFirst)), reloads: a.rel - b.rel, relBy, resets: a.res - b.res,
      dropped: a.dropped - b.dropped, loads: d("loads"), hits: d("hits"), errors: d("errors"),
      causes: [...new Set(S.updLayers.slice(b.upd).map((u) => u.id))] };
  };
})()`;

// What one step asked of the network. `dupes` counts tile requests for a URL
// already requested in the same step, `reversioned` tiles fetched both bare and
// with ?v= (the first screen fetched twice, audit F7).
function summarize(log) {
  // /api/tiles/version is counted in n, as the audit counted it, but it is a
  // poll rather than a tile, so it is left out of the repeats.
  const tiles = log.filter((e) => e.url.startsWith("/api/tiles/"));
  const real = tiles.filter((e) => !e.url.startsWith("/api/tiles/version"));
  const kind = (u) => (u.includes("/merged/") ? "merged" : u.includes("master_dem") ? "dem" : u.includes("planet_dem") ? "demov" : "other");
  const byKind = {};
  for (const e of tiles) byKind[kind(e.url)] = (byKind[kind(e.url)] || 0) + 1;
  const seen = new Set();
  const dupeUrls = [];
  for (const e of real) (seen.has(e.url) ? dupeUrls.push(e.url) : seen.add(e.url));
  const bare = new Map();
  for (const e of real) {
    const p = e.url.split("?")[0];
    bare.set(p, (bare.get(p) || new Set()).add(e.url.includes("v=") ? "v" : "bare"));
  }
  return {
    n: tiles.length,

    kb: Math.round(tiles.reduce((a, e) => a + e.bytes, 0) / 1024),
    unversioned: tiles.filter((e) => e.url.includes("/merged/") && !e.url.includes("v=")).length,
    dupes: dupeUrls.length,
    dupeUrls: dupeUrls.slice(0, 20),
    reversioned: [...bare.values()].filter((s) => s.size > 1).length,
    s404: tiles.filter((e) => e.status === 404).length,
    // A stale per-cell version answered 409 and rechecked (staleTileRecheck.js).
    s409: tiles.filter((e) => e.status === 409).length,
    byKind,
    other: log.length - tiles.length,
  };
}

function save(name, data) {
  fs.mkdirSync(RESULTS, { recursive: true });
  const file = path.join(RESULTS, name);
  fs.writeFileSync(file, JSON.stringify(data, null, 1));
  return file;
}

module.exports = { GPU, VIEWPORT, DPR, CPU, RESULTS, get, openPage, summarize, save };
