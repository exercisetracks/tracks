// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// Where the scenario runs: a centre, and the installed areas the page draws.
//
// Nothing about a real place lives in tracked files. The scenario is written as
// offsets from a centre, and the centre is looked up at run time, first match
// wins:
//
//   1. TRACKS_PERF_CENTER="lon,lat" in the environment;
//   2. frontend/perf/local.json, gitignored: { "center": [lon, lat],
//      "regions": [{ "id", "name", "status", "bbox" }, …] } — either key may be
//      left out;
//   3. the running server's installed areas (GET /api/maps/regions), centre of
//      the first one's bbox.
//
// The regions endpoint needs a sign-in once setup is done, and so does every
// map file. The harness signs in with TRACKS_PERF_TOKEN (a bearer token) or
// TRACKS_PERF_USER and TRACKS_PERF_PASSWORD, and keeps the token only in
// memory: the browser page itself runs signed out and is handed the list
// instead (perf.jsx), and the proxy signs the map files it relays (proxy.cjs).
const fs = require("fs");
const path = require("path");

const APP = process.env.TRACKS_PERF_APP || "http://localhost:4080";
const LOCAL = path.join(__dirname, "local.json");
// Gitignored, like local.json.
const RESULTS = path.join(__dirname, "results");

async function token() {
  if (process.env.TRACKS_PERF_TOKEN) return process.env.TRACKS_PERF_TOKEN;
  const { TRACKS_PERF_USER: username, TRACKS_PERF_PASSWORD: password } = process.env;
  if (!username || !password) return null;
  const r = await fetch(`${APP}/api/auth/login`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ username, password }),
  });
  if (!r.ok) throw new Error(`sign-in as TRACKS_PERF_USER failed: HTTP ${r.status}`);
  return (await r.json()).access_token;
}

// The installed areas, trimmed to what useRegionDownload reads. null when the
// server will not say (signed out, or down), so a centre from elsewhere still runs.
async function serverRegions() {
  try {
    const t = await token();
    const r = await fetch(`${APP}/api/maps/regions`, { headers: t ? { authorization: `Bearer ${t}` } : {} });
    if (!r.ok) return null;
    return (await r.json())
      .filter((g) => g.status === "installed" && Array.isArray(g.bbox))
      .map(({ id, name, status, bbox }) => ({ id, name, status, bbox }));
  } catch {
    return null;
  }
}

function readLocal() {
  if (!fs.existsSync(LOCAL)) return {};
  return JSON.parse(fs.readFileSync(LOCAL, "utf8"));
}

const bboxCentre = ([w, s, e, n]) => [(w + e) / 2, (s + n) / 2];

async function resolveSite() {
  const local = readLocal();
  const env = process.env.TRACKS_PERF_CENTER?.split(",").map(Number);
  let regions = local.regions || (await serverRegions());
  let center = env?.length === 2 && env.every(Number.isFinite) ? env : local.center;
  let from = env ? "TRACKS_PERF_CENTER" : local.center ? "local.json" : null;
  if (!center && regions?.length) {
    center = bboxCentre(regions[0].bbox);
    from = local.regions ? "local.json (first region)" : "server (first installed region)";
  }
  if (!center) {
    throw new Error(
      "No scenario centre. Install an area on the dev stack and give the harness a sign-in " +
        "(TRACKS_PERF_TOKEN, or TRACKS_PERF_USER + TRACKS_PERF_PASSWORD), or set TRACKS_PERF_CENTER=lon,lat, " +
        "or write frontend/perf/local.json. See frontend/perf/README.md.",
    );
  }
  return { center, regions: regions || [], from };
}

module.exports = { APP, RESULTS, resolveSite, bboxCentre, token };
