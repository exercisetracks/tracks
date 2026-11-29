// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// Medians over repeated runs of run.cjs, read from results/res-<key>-<n>.json.
//
//   node report.cjs shipped [noov …]   per-step table for each, then a summary
//   node report.cjs -s shipped …       the summary only
//   node report.cjs --md shipped=Label the audit's two markdown tables (3.2)
//
// <key> is the variant plus any tag= given to run.cjs.
const fs = require("fs");
const path = require("path");
// config.cjs, not lib.cjs: lib starts the proxy, and a report needs no server.
const { RESULTS } = require("./config.cjs");

const GEO = ["activity_preview", "custom_tracks", "saved_places", "activity_tracks", "regions", "regions-union", "publicland_labels", "smoke_plumes", "wildfire_points", "wildfire_perimeters"];
const med = (a) => {
  const b = [...a].sort((x, y) => x - y);
  return b.length ? b[Math.floor((b.length - 1) / 2)] : 0;
};
const row = (r) => {
  const L = r.loads, H = r.hits;
  return {
    step: r.step, first: r.tFirst, last: r.tLast, rel: r.reloads, wiped: r.dropped,
    mL: L.tiles || 0, mH: H.tiles || 0, ovL: L.basemap_overview || 0, demL: (L.dem || 0) + (L.dem_overview || 0),
    geo: Object.entries(L).filter(([k]) => GEO.includes(k)).reduce((a, [, v]) => a + v, 0),
    startTiles: r.startup?.loads.tiles || 0,
    net: r.net.n, kb: r.net.kb, s404: r.net.s404, s409: r.net.s409 || 0, dupes: r.net.dupes || 0, rever: r.net.reversioned || 0, unv: r.net.unversioned || 0,
  };
};

function load(key) {
  const files = fs.existsSync(RESULTS) ? fs.readdirSync(RESULTS).filter((f) => new RegExp(`^res-${key}-\\d+\\.json$`).test(f)) : [];
  if (!files.length) throw new Error(`no results for ${key} in ${RESULTS}`);
  const runs = files.map((f) => JSON.parse(fs.readFileSync(path.join(RESULTS, f))));
  const rows = runs[0].rows.map((r, i) => {
    const rs = runs.map((u) => row(u.rows[i]));
    const o = { step: r.step, n: rs.length };
    for (const k of Object.keys(rs[0])) if (k !== "step") o[k] = med(rs.map((x) => x[k]));
    o.firstAll = rs.map((x) => x.first);
    return o;
  });
  // Totals are sums of the step medians, as the audit's tables were made.
  const total = (k) => rows.reduce((a, r) => a + r[k], 0);
  const totals = Object.fromEntries(["first", "last", "rel", "wiped", "mL", "net", "s404", "s409"].map((k) => [k, total(k)]));
  return { name: runs[0].name, qs: runs[0].qs, info: runs[0].info, n: runs.length, rows, totals };
}

function table(key) {
  const v = load(key);
  console.log(`\n### ${v.name} [${v.qs || "as shipped"}] ${JSON.stringify(v.info)} runs=${v.n} (medians)`);
  console.log("step".padEnd(22), "scrn", " done", "rel", "wiped", "mergedL/H", "ovL", "demL", "geoL", " net", "  kb", "404", "dup", " screen (all runs)");
  for (const r of v.rows)
    console.log(r.step.padEnd(22), String(r.first).padStart(5), String(r.last).padStart(5), String(r.rel).padStart(3), String(r.wiped).padStart(5),
      `${r.mL}/${r.mH}`.padStart(9), String(r.ovL).padStart(3), String(r.demL).padStart(4), String(r.geo).padStart(4), String(r.net).padStart(4),
      String(r.kb).padStart(5), String(r.s404).padStart(3), String(r.dupes).padStart(3), " ", r.firstAll.join(","));
}

// The step groups the audit's tables average.
function groups(v) {
  const R = v.rows, f = (re) => R.filter((r) => re.test(r.step)), one = (s) => R.find((r) => r.step === s);
  return {
    zi: f(/^zoom in/), pa: f(/^pan away/), zo: f(/^zoom out/), tp: f(/^tilted pan/), wa: f(/^wander \d/),
    init: R[0], bc: one("BACK to city z15"), bc2: one("BACK again z15"), ws: one("BACK to wander start"), tilt: one("tilt 60 at z13"),
  };
}
const mean = (a, k) => Math.round(a.reduce((s, r) => s + r[k], 0) / Math.max(1, a.length));
// Screen and done differ by more than 15 ms: show both.
const sd = (f, l) => (Math.abs(f - l) < 15 ? `${f}` : `${f} / ${l}`);

function summary(keys) {
  console.log("\n### summary, medians (ms screen/done)");
  const H = ["zoomIn", "pan15", "zoomOut", "BACK", "BACK2", "tilt60", "tiltPan", "wander", "wBACK", "wBACKmem", "total s", "reloads", "mLoads", "net", "404", "init n/dup/parsed"];
  console.log("variant".padEnd(30), H.map((h) => h.padStart(10)).join(""));
  for (const k of keys) {
    const v = load(k), g = groups(v), T = v.totals;
    const cells = [
      sd(mean(g.zi, "first"), mean(g.zi, "last")), mean(g.pa, "last"), sd(mean(g.zo, "first"), mean(g.zo, "last")),
      sd(g.bc.first, g.bc.last), sd(g.bc2.first, g.bc2.last), sd(g.tilt.first, g.tilt.last), sd(mean(g.tp, "first"), mean(g.tp, "last")),
      mean(g.wa, "last"), g.ws.last, `${g.ws.mH}/${g.ws.mL + g.ws.mH}`, (T.last / 1000).toFixed(1), T.rel, T.mL, T.net, T.s404,
      `${g.init.net}/${g.init.dupes}/${g.init.startTiles}`,
    ];
    console.log(`${v.name.slice(0, 22)} (${v.n})`.padEnd(30), cells.map((c) => String(c).padStart(10)).join(""));
  }
}

function markdown(pairs) {
  const T = [], W = [];
  for (const [k, label = k] of pairs) {
    const v = load(k), g = groups(v), tot = v.totals;
    if (v.n < 3) console.error(`${label}: only ${v.n} run(s)`);
    T.push(`| ${label} | ${sd(mean(g.zi, "first"), mean(g.zi, "last"))} | ${mean(g.pa, "last")} | ${sd(mean(g.zo, "first"), mean(g.zo, "last"))} | ${sd(g.bc.first, g.bc.last)} | ${sd(g.tilt.first, g.tilt.last)} | ${sd(mean(g.tp, "first"), mean(g.tp, "last"))} | ${mean(g.wa, "last")} | ${g.ws.last} | ${(tot.last / 1000).toFixed(1)} s |`);
    W.push(`| ${label} | ${tot.rel} | ${g.tilt.wiped + g.tp.reduce((a, r) => a + r.wiped, 0)} / ${tot.wiped} | ${tot.mL} | ${g.bc.mH} of ${g.bc.mH + g.bc.mL} | ${g.ws.mH} of ${g.ws.mH + g.ws.mL} | ${tot.net} | ${tot.s404} |`);
  }
  console.log("| Variant | Zoom in | Pan at z15 | Zoom out | Back to the city | Tilt to 60° | Tilted pan | Wander at z14 | Back to wander start | All 31 steps |");
  console.log("|---|---|---|---|---|---|---|---|---|---|");
  console.log(T.join("\n"));
  console.log("\n| Variant | Reloads | Tiles dropped (3D / all) | Merged tiles parsed | City return from memory | Wander return from memory | Requests | 404s |");
  console.log("|---|---|---|---|---|---|---|---|");
  console.log(W.join("\n"));
}

module.exports = { load, table, summary, markdown };

if (require.main === module) {
  const args = process.argv.slice(2);
  const keys = args.filter((a) => !a.startsWith("-"));
  if (args.includes("--md")) markdown(keys.map((a) => a.split("=")));
  else {
    if (!args.includes("-s")) keys.forEach(table);
    summary(keys);
  }
}
