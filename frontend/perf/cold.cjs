// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// Cold tiles end to end (audit section 3.6): zoom z11 to z15 on ground nothing
// has fetched yet, with the proxy passing every request through, so the
// server's time to make each merged tile is in the log.
//
//   node cold.cjs [variant …] [slot=0]
//
// For each variant, one point inside the first installed area and one outside
// every area. A point is cold once: the server's caches keep its tiles after
// that, so a re-run needs another slot= (each slot is a different pair).
// Points inside come from the area's bbox, or near the centre if there is no
// area; the outside point steps across the lower 48 until it leaves every bbox.
const { resolveSite } = require("./config.cjs");
const { get, openPage, save } = require("./lib.cjs");
const { VARIANTS } = require("./run.cjs");

const inside = (bbox, [x, y]) => x >= bbox[0] && x <= bbox[2] && y >= bbox[1] && y <= bbox[3];

function points(site, slot, n) {
  const out = [];
  for (let i = 0; i < n; i++) {
    const k = slot * n + i;
    // A low-discrepancy walk over the box's inner part, so slots do not repeat.
    const fx = 0.2 + 0.6 * ((k * 0.618034) % 1), fy = 0.2 + 0.6 * ((k * 0.414214) % 1);
    const b = site.regions[0]?.bbox;
    const inArea = b ? [b[0] + fx * (b[2] - b[0]), b[1] + fy * (b[3] - b[1])] : [site.center[0] + (fx - 0.5) * 0.3, site.center[1] + (fy - 0.5) * 0.3];
    let outside;
    for (let j = k; !outside || site.regions.some((r) => inside(r.bbox, outside)); j++)
      outside = [-122 + ((j * 7.3) % 46), 31 + ((j * 3.7) % 16)];
    out.push({ inArea, outside });
  }
  return out;
}

async function run(key, where, center, site) {
  const [name, qs] = VARIANTS[key];
  await get("/__mode?cache=0&delay=0&rate=0");
  const { page, close } = await openPage(qs, site.regions);
  await page.evaluate(() => window.__step(null, 1500, "jump"));
  await get("/__log?clear=1");
  const rows = [];
  for (const z of [11, 12, 13, 14, 15]) {
    const r = await page.evaluate(([c, zz]) => window.__step({ center: c, zoom: zz }, 1000, "jump"), [center, z]);
    const log = await get("/__log?clear=1");
    const ms = log.filter((e) => e.url.includes("/merged/")).map((e) => e.ms).sort((a, b) => a - b);
    rows.push({
      z, first: r.tFirst, last: r.tLast, reloads: r.reloads, merged: ms.length, srvMed: ms[Math.floor(ms.length / 2)] || 0, srvMax: ms.at(-1) || 0,
      all: log.filter((e) => e.url.startsWith("/api/tiles/")).length, s404: log.filter((e) => e.status === 404).length,
    });
  }
  await close();
  return { name: `${name}, ${where}`, qs, rows };
}

(async () => {
  const args = process.argv.slice(2);
  const slot = +(args.find((a) => a.startsWith("slot="))?.slice(5) || 0);
  let keys = args.filter((a) => !a.includes("="));
  if (!keys.length) keys = ["shipped"];
  const site = await resolveSite();
  const pts = points(site, slot, keys.length);
  const out = [];
  for (const [i, k] of keys.entries()) {
    out.push(await run(k, "in an area", pts[i].inArea, site));
    out.push(await run(k, "outside the areas", pts[i].outside, site));
  }
  // Results carry no coordinates: the points are derived from personal ones.
  save(`cold-${slot}.json`, out);
  for (const o of out) {
    console.log(`\n${o.name}`);
    console.log("z  screen done rel merged srvMed srvMax tiles 404");
    for (const r of o.rows)
      console.log(String(r.z).padEnd(3), String(r.first).padStart(6), String(r.last).padStart(5), String(r.reloads).padStart(3), String(r.merged).padStart(6),
        String(r.srvMed).padStart(6), String(r.srvMax).padStart(6), String(r.all).padStart(5), String(r.s404).padStart(3));
  }
  process.exit(0);
})().catch((e) => {
  console.error(e.message || e);
  process.exit(1);
});
