// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// Tilted drags frame by frame (audit section 3.4), and what the tile cache
// costs in memory (section 3.5).
//
//   node frames.cjs frames [variant …] [reps=3]   -> results/frames.json
//   node frames.cjs mem    [variant …] [reps=1]   -> results/mem.json
//
// Variants are run.cjs's; frames defaults to `shipped`, mem to the cache
// depths c5 c10 c20 c40 and `shipped`. Tables: report-frames.cjs.
const fs = require("fs");
const { resolveSite } = require("./config.cjs");
const { get, openPage, save } = require("./lib.cjs");
const { VARIANTS } = require("./run.cjs");

const PAGE = `
window.__waitLoaded = async (dwell = 800) => { const map = window.__map, S = window.__stats, raf = () => new Promise((r) => requestAnimationFrame(r));
  const t0 = performance.now(); const ok = () => map.areTilesLoaded() && map.loaded();
  const work = () => S.reloads.length + Object.values(S.loads).reduce((a, b) => a + b, 0);
  for (;;) { await raf(); await raf(); while (!ok()) { if (performance.now() - t0 > 60000) return -1; await raf(); }
    const n = work(); await new Promise((r) => setTimeout(r, dwell));
    if (work() === n && ok()) return performance.now() - t0 - dwell; } };
window.__drag = async (dLon, ms) => { const map = window.__map, S = window.__stats; const r0 = S.reloads.length, w0 = S.resets.reduce((a, r) => a + r.dropped, 0);
  const frames = []; let last = performance.now(), on = true;
  const tick = (t) => { frames.push(t - last); last = t; if (on) requestAnimationFrame(tick); }; requestAnimationFrame(tick);
  const c = map.getCenter(); const done = new Promise((r) => map.once("moveend", r));
  const t0 = performance.now(); map.easeTo({ center: [c.lng + dLon, c.lat], duration: ms, easing: (x) => x }); await done; on = false;
  const tEnd = performance.now(); const settle = await window.__waitLoaded(800);
  frames.shift(); const s = [...frames].sort((a, b) => a - b), q = (p) => s[Math.min(s.length - 1, Math.floor(p * s.length))];
  return { frames: frames.length, mean: +(frames.reduce((a, b) => a + b, 0) / frames.length).toFixed(1), p50: +q(0.5).toFixed(1), p95: +q(0.95).toFixed(1),
    max: +s.at(-1).toFixed(1), over50: frames.filter((f) => f > 50).length, settle: Math.round(settle), reloads: S.reloads.length - r0,
    wiped: S.resets.reduce((a, r) => a + r.dropped, 0) - w0, anim: Math.round(tEnd - t0) }; };`;

// Whole-browser memory: PSS over the browser's process tree, plus GPU memory
// from the DRM fdinfo of those processes (amdgpu: VRAM and GTT, one count per
// client). performance.memory sees only the page's own JS heap, which leaves
// out the workers, the raw tile buffers and the GPU. Linux only.
function procTree(dir) {
  const all = {};
  for (const p of fs.readdirSync("/proc").filter((d) => /^\d+$/.test(d))) {
    try {
      const st = fs.readFileSync(`/proc/${p}/stat`, "utf8");
      all[p] = { ppid: st.slice(st.lastIndexOf(")") + 2).split(" ")[1], cmd: fs.readFileSync(`/proc/${p}/cmdline`, "utf8") };
    } catch {}
  }
  const root = Object.keys(all).find((p) => all[p].cmd.includes(dir) && !all[p].cmd.includes("--type="));
  const out = new Set(root ? [root] : []);
  for (let grew = true; grew; ) {
    grew = false;
    for (const p in all) if (!out.has(p) && out.has(all[p].ppid)) (out.add(p), (grew = true));
  }
  return [...out];
}
function procMem(dir) {
  let pss = 0, rss = 0, vram = 0, gtt = 0, pssMissing = 0;
  const seen = new Set(), pids = procTree(dir);
  for (const p of pids) {
    try { pss += +fs.readFileSync(`/proc/${p}/smaps_rollup`, "utf8").match(/^Pss:\s+(\d+)/m)[1]; } catch { pssMissing++; }
    try { rss += +fs.readFileSync(`/proc/${p}/statm`, "utf8").split(" ")[1] * 4; } catch {}
    try {
      for (const fd of fs.readdirSync(`/proc/${p}/fdinfo`)) {
        let t;
        try { t = fs.readFileSync(`/proc/${p}/fdinfo/${fd}`, "utf8"); } catch { continue; }
        if (!t.includes("drm-driver")) continue;
        const id = t.match(/drm-client-id:\s+(\d+)/)?.[1];
        if (seen.has(id)) continue;
        seen.add(id);
        vram += +(t.match(/drm-total-vram:\s+(\d+)/)?.[1] || 0);
        gtt += +(t.match(/drm-total-gtt:\s+(\d+)/)?.[1] || 0);
      }
    } catch {}
  }
  const mb = (k) => Math.round(k / 1024);
  return { procs: pids.length, pssMB: mb(pss), pssMissing, rssMB: mb(rss), vramMB: mb(vram), gttMB: mb(gtt) };
}

async function open(qs, site) {
  const o = await openPage(qs, site.regions, { args: ["--enable-precise-memory-info"] });
  await o.page.evaluate(PAGE);
  return o;
}

// Three 1.5 s drags at z13 and 60 degrees, on ground north of the centre: east,
// east again, then back west across both.
async function tilted(key, site) {
  const [name, qs] = VARIANTS[key];
  const { page, close } = await open(qs, site);
  await page.evaluate(() => window.__waitLoaded(1000));
  const [lon, lat] = site.center;
  // A block, not an expression: jumpTo returns the map, which cannot cross back.
  await page.evaluate(([c]) => { window.__map.jumpTo({ center: c, zoom: 13, pitch: 60, bearing: 20 }); }, [[lon, lat + 0.1]]);
  await page.evaluate(() => window.__waitLoaded(1500));
  const drags = [];
  for (const d of [0.05, 0.05, -0.1]) drags.push(await page.evaluate(([dl]) => window.__drag(dl, 1500), [d]));
  await close();
  return { key, name, qs, drags };
}

// Ten screens of new ground at each of z10, z12 and z14, west to east on a line
// just south of the centre, then the centre at four zooms; memory before and after.
async function memory(key, site) {
  const [name, qs] = VARIANTS[key];
  const { page, dir, close } = await open(qs, site);
  await page.evaluate(() => window.__waitLoaded(800));
  await new Promise((r) => setTimeout(r, 1500));
  const before = procMem(dir);
  const out = await page.evaluate(async ([lon, lat]) => {
    const map = window.__map;
    const visit = async (cam) => { map.jumpTo(cam); await window.__waitLoaded(300); };
    const step = { 10: 0.35, 12: 0.35, 14: 0.09 };
    for (const z of [10, 12, 14]) for (let k = 0; k < 10; k++) await visit({ center: [lon - 0.4765 + k * step[z], lat - 0.0588], zoom: z });
    for (const z of [15, 13, 11, 9]) await visit({ center: [lon, lat], zoom: z });
    await new Promise((r) => setTimeout(r, 1500));
    const caches = {};
    for (const [id, tm] of Object.entries(map.style.tileManagers)) caches[id] = `${tm._outOfViewCache.order.length}/${tm._outOfViewCache.max}`;
    return { heapMB: Math.round(performance.memory.usedJSHeapSize / 1048576), caches };
  }, site.center);
  await new Promise((r) => setTimeout(r, 1500));
  const after = procMem(dir);
  await close();
  return { key, name, qs, ...out, before, after };
}

(async () => {
  const args = process.argv.slice(2);
  const part = args[0] === "mem" ? "mem" : "frames";
  const reps = +(args.find((a) => a.startsWith("reps="))?.slice(5) || (part === "mem" ? 1 : 3));
  let keys = args.slice(1).filter((a) => !a.includes("="));
  if (!keys.length) keys = part === "mem" ? ["c5", "c10", "c20", "c40", "shipped"] : ["shipped"];
  for (const k of keys) if (!VARIANTS[k]) throw new Error(`unknown variant ${k}`);
  const site = await resolveSite();
  await get("/__mode?cache=1&delay=0&rate=0");
  const results = [];
  for (let r = 0; r < reps; r++)
    for (const k of keys) {
      results.push(await (part === "mem" ? memory : tilted)(k, site));
      console.error(new Date().toISOString().slice(11, 19), part, k, r + 1);
    }
  console.error("wrote", save(`${part}.json`, results));
  process.exit(0);
})().catch((e) => {
  console.error(e.message || e);
  process.exit(1);
});
