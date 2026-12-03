// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// The 31-step scenario of docs/map-performance-audit.md section 3.1, against the
// map as shipped (or a variant, below), with results in results/.
//
//   node run.cjs [variant …] [reps=3] [delay=0] [rate=0] [tag=…] [nowarm] [nomemo] [print] [log]
//
// Variants default to `shipped`. Repeats are interleaved (every variant once,
// then every variant again), so a slow minute on the machine does not land on
// one variant. Unless `nowarm`, one unrecorded warm-up run goes first and the
// proxy then answers repeated tile URLs from memory: the runs compare what the
// browser does, not how warm the server was. `log` keeps each step's raw
// request log (URL, status, If-None-Match, memo hit) in the result, for
// telling apart what the per-step summaries count alike. Tables: report.cjs.
const { resolveSite } = require("./config.cjs");
const { get, openPage, summarize, save } = require("./lib.cjs");

const VARIANTS = {
  shipped: ["as shipped", ""],
  // F9, not acted on: the landcover overview cut again for every tile z8-13.
  noov: ["without basemap_overview", "overview=0"],
  // What the idle prefetch costs the steps after it (useTilePrefetch).
  noprefetch: ["without the idle prefetch", "prefetch=0"],
  // Plan phase 7: each of the big-screen measures left out (README).
  noahead: ["without zoom-ahead", "ahead=0"],
  nodynres: ["without dynamic resolution", "dynres=0"],
  noempty: ["with empty overlays drawn", "empty=0"],
  before7: ["as before phase 7", "ahead=0&dynres=0&empty=0"],
  // Overrides of the shipped worker count and cache depth, for re-running the
  // sweeps of sections 3.3 and 3.5 (another machine, a MapLibre upgrade).
  ...Object.fromEntries([1, 2, 4, 6, 8].map((n) => [`w${n}`, [`${n} workers`, `workers=${n}`]])),
  ...Object.fromEntries([5, 10, 20, 40].map((n) => [`c${n}`, [`${n}-level tile cache`, `cacheLevels=${n}`]])),
};

// One screen's width in degrees of longitude at z15, 1600 px wide. Mercator,
// so it holds at any latitude; the scenario's other offsets are its multiples.
const W15 = 0.0355;

// Offsets from the centre [lon, lat]. A "screen" is the viewport's width.
function scenario([lon, lat]) {
  const C = [lon, lat];
  const east = (n) => [lon + n * W15, lat];
  const T = [lon, lat + 0.1]; // fresh ground north of the centre, for the tilt
  const W0 = [lon, lat - 0.1088]; // fresh ground south of it, for the wander
  return [
    ["open at z10", { center: C, zoom: 10 }],
    ["zoom in z12", { center: C, zoom: 12 }],
    ["zoom in z13", { center: C, zoom: 13 }],
    ["zoom in z14", { center: C, zoom: 14 }],
    ["zoom in z15 (city)", { center: C, zoom: 15 }],
    ["pan away 1", { center: east(1), zoom: 15 }],
    ["pan away 2", { center: east(2), zoom: 15 }],
    ["pan away 3", { center: east(3), zoom: 15 }],
    ["zoom out z13", { center: east(3), zoom: 13 }],
    ["zoom out z11", { center: east(3), zoom: 11 }],
    ["zoom out z9", { center: east(3), zoom: 9 }],
    ["BACK to city z15", { center: C, zoom: 15 }],
    ["out again z9", { center: C, zoom: 9 }],
    ["BACK again z15", { center: C, zoom: 15 }],
    // Tilted: three eased pans of half a screen at z13 (300 ms each).
    ["tilt 60 at z13", { center: T, zoom: 13, pitch: 60 }],
    ["tilted pan 1", { center: [T[0] + 2 * W15, T[1]] }, "ease"],
    ["tilted pan 2", { center: [T[0] + 4 * W15, T[1]] }, "ease"],
    ["tilted pan 3", { center: [T[0] + 6 * W15, T[1]] }, "ease"],
    ["untilt", { pitch: 0 }],
    // Wander: eight steps east of 1.25 screens each at z14 (0.089 degrees, about
    // 2.5 W15), then straight back.
    ...Array.from({ length: 9 }, (_, k) => [k ? `wander ${k}` : "wander start z14", { center: [W0[0] + k * 0.089, W0[1]], zoom: 14, pitch: 0 }]),
    ["BACK to wander start", { center: W0, zoom: 14 }],
    ["tab back (visibility)", null, "visible"],
  ];
}

async function runVariant(name, qs, site, { delay = 0, rate = 0, cache = true, keepLog = false } = {}) {
  await get(`/__mode?cache=${cache ? 1 : 0}&delay=${delay}&rate=${rate}`);
  await get("/__log?clear=1");
  const { page, errs, t0, close } = await openPage(qs, site.regions);
  const info = await page.evaluate(() => ({ ...window.__info, opt: window.__opt }));
  const rows = [];
  const init = await page.evaluate(([d]) => window.__step(null, d), [1500]);
  // The counters start with the map, before the step timer, so the first
  // screen's own parses are read from the totals: with every tile requested
  // once, tiles > 12 here means the first screen was parsed again from the
  // browser's cache, which the proxy cannot see.
  const startup = await page.evaluate(() => ({ loads: { ...window.__stats.loads }, reloads: window.__stats.reloads.filter((r) => r.inView).map((r) => r.id),
    causes: [...new Set(window.__stats.updLayers.map((u) => u.source))] }));
  const net = async () => {
    const log = await get("/__log?clear=1");
    return keepLog ? { net: summarize(log), log } : { net: summarize(log) };
  };
  rows.push({ step: "initial load (US z4)", ...init, startup, msSinceNav: Date.now() - t0, ...(await net()) });
  for (const [label, cam, how] of scenario(site.center)) {
    const r = await page.evaluate(([c, d, h]) => window.__step(c, d, h), [cam, 1000, how || "jump"]);
    rows.push({ step: label, ...r, ...(await net()) });
  }
  await close();
  return { name, qs, info, rows, errs };
}

const fmt = (o) => Object.entries(o).map(([k, v]) => `${k.replace("basemap_overview", "ov")}:${v}`).join(" ");
function print(res) {
  console.log(`\n### ${res.name}  [${res.qs || "as shipped"}]  ${JSON.stringify(res.info)}`);
  console.log("step".padEnd(24), "screen".padStart(6), "done".padStart(6), "rel", "wiped", "tile loads".padEnd(34), "mem hits".padEnd(22), "net n/kb/404/dup");
  for (const r of res.rows) {
    const n = r.net;
    console.log(r.step.padEnd(24), String(r.tFirst).padStart(6), String(r.tLast).padStart(6), String(r.reloads).padStart(3), String(r.dropped).padStart(5),
      fmt(r.loads).padEnd(34), fmt(r.hits).padEnd(22), `${n.n}/${n.kb}/${n.s404}/${n.dupes}${n.unversioned ? " unv:" + n.unversioned : ""}`,
      r.causes.length ? "<- " + r.causes.slice(0, 3).join(",") : "");
  }
  const tot = res.rows.reduce((a, r) => ({ first: a.first + r.tFirst, last: a.last + r.tLast, n: a.n + r.net.n }), { first: 0, last: 0, n: 0 });
  console.log("TOTAL".padEnd(24), String(tot.first).padStart(6), String(tot.last).padStart(6), "   requests:", tot.n);
  if (res.errs.length) console.log("page errors:", res.errs.slice(0, 3));
}

module.exports = { runVariant, scenario, print, VARIANTS };

if (require.main === module) {
  (async () => {
    const args = process.argv.slice(2);
    const opt = (k, d) => args.find((a) => a.startsWith(k + "="))?.slice(k.length + 1) ?? d;
    const reps = +opt("reps", 1), delay = +opt("delay", 0), rate = +opt("rate", 0), tag = opt("tag", "");
    const memo = !args.includes("nomemo");
    const keepLog = args.includes("log");
    const which = args.filter((a) => !a.includes("=") && !["nowarm", "nomemo", "print", "log"].includes(a));
    if (!which.length) which.push("shipped");
    for (const k of which) if (!VARIANTS[k]) throw new Error(`unknown variant ${k}; one of ${Object.keys(VARIANTS).join(" ")}`);
    const site = await resolveSite();
    console.error(`centre from ${site.from}; ${site.regions.length} installed area(s)`);
    if (!args.includes("nowarm")) {
      await runVariant("warm-up", "", site, { delay, rate, cache: memo });
      console.error("warm-up done");
    }
    for (let rep = 1; rep <= reps; rep++)
      for (const k of which) {
        const [name, qs] = VARIANTS[k];
        // A source edit under frontend/ makes Vite reload the page mid-run, which
        // destroys the page's counters: that run is worthless, so it is redone.
        let r;
        for (let tries = 1; ; tries++) {
          try {
            r = await runVariant(name, qs, site, { delay, rate, cache: memo, keepLog });
            break;
          } catch (e) {
            if (tries >= 3 || !/context was destroyed|navigat/i.test(String(e))) throw e;
            console.error(`run ${k} ${rep}: the page reloaded (a source edit, through Vite?); discarded, running it again`);
          }
        }
        // The centre and areas stay out of the results: they are personal, and
        // nothing in the tables needs them.
        save(`res-${k}${tag}-${rep}.json`, r);
        if (args.includes("print")) print(r);
        console.error(new Date().toISOString().slice(11, 19), "done", k, tag, rep, r.errs.length ? r.errs : "");
      }
    process.exit(0);
  })().catch((e) => {
    console.error(e.message || e);
    process.exit(1);
  });
}
