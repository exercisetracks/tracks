// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// Tables for frames.cjs: results/frames.json (tilted drags, medians per drag)
// and results/mem.json (memory by cache depth).
const fs = require("fs");
const path = require("path");
// config.cjs, not lib.cjs: lib starts the proxy, and a report needs no server.
const { RESULTS } = require("./config.cjs");

const med = (a) => {
  const b = [...a].sort((x, y) => x - y);
  return b.length ? b[Math.floor((b.length - 1) / 2)] : 0;
};
const read = (f) => (fs.existsSync(path.join(RESULTS, f)) ? JSON.parse(fs.readFileSync(path.join(RESULTS, f))) : null);

const F = read("frames.json");
if (F) {
  const by = {};
  for (const r of F) (by[r.name] ||= []).push(...r.drags);
  console.log("variant".padEnd(20), "drags frames  mean   p50   p95   max >50ms settle reloads wiped");
  for (const [n, d] of Object.entries(by))
    console.log(n.padEnd(20), String(d.length).padStart(5), `${Math.min(...d.map((x) => x.frames))}-${Math.max(...d.map((x) => x.frames))}`.padStart(6),
      ...["mean", "p50", "p95", "max"].map((k) => String(med(d.map((x) => x[k]))).padStart(5)),
      String(med(d.map((x) => x.over50))).padStart(5), String(med(d.map((x) => x.settle))).padStart(6),
      String(med(d.map((x) => x.reloads))).padStart(7), String(med(d.map((x) => x.wiped))).padStart(5),
      "  settle, all:", d.map((x) => x.settle).join(","));
}
const M = read("mem.json");
if (M) {
  console.log("\nvariant".padEnd(21), "heapMB  pss(before→after)  vram  gtt  caches");
  for (const m of M)
    console.log(m.name.padEnd(20), String(m.heapMB).padStart(6), `${m.before.pssMB}→${m.after.pssMB}`.padStart(18),
      `${m.before.vramMB}→${m.after.vramMB}`.padStart(10), `${m.before.gttMB}→${m.after.gttMB}`.padStart(9),
      " procs", m.after.procs, "pssMissing", m.after.pssMissing, JSON.stringify(m.caches));
}
if (!F && !M) console.log(`nothing in ${RESULTS}; run frames.cjs first`);
