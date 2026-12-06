// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// Logging reverse proxy in front of the dev stack's Caddy, for the map harness.
// Everything the browser does not answer from its own cache reaches here, so
// the log is the network as the page sees it: URL, status, time, bytes.
//
// It also has two modes, set over GET /__mode:
//   cache=1  answer a tile URL it has already seen from memory. After one
//            warm-up run, variants then compare what the browser does rather
//            than how warm the server's own caches happened to be.
//   delay=N  hold every tile response N ms, for a slower network.
//   rate=K   and pass tile responses through one link of K kB/s, in the
//            order they are ready: each waits for the bytes ahead of it, as
//            on a bottleneck link (a tether, rural DSL). With delay standing
//            in for the round trip, delay=150 rate=1250 is about 150 ms RTT
//            and 10 Mbit/s down. Done here rather than by Chromium's network
//            throttling because tiles are fetched from MapLibre's workers,
//            which page-level emulation is not certain to reach; the proxy
//            sees every tile request whoever makes it.
// GET /__log returns the log since the last ?clear=1.
//
// HTTP/1.1 on purpose, like Caddy on port 80: the browser keeps six
// connections to it, as it does to a real install without TLS.
//
// Started by requiring it (run.cjs, frames.cjs and cold.cjs do), or alone with
// `node proxy.cjs` to browse through it.
const http = require("http");
const net = require("net");
const { APP, token } = require("./config.cjs");

const PORT = +(process.env.TRACKS_PERF_PORT || 4090);
const up = new URL(APP);
const UP = { host: up.hostname === "localhost" ? "127.0.0.1" : up.hostname, port: +(up.port || 80) };
const HOST = up.host;
const agent = new http.Agent({ keepAlive: true, maxSockets: 64 });
let log = [];
const mode = { cache: false, delay: 0, rate: 0 };
// When the modelled link is next free, in ms (rate=).
let linkFree = 0;
const memo = new Map();
// The server serves map files (tiles, glyphs, the sprite, the style) only to
// a signed-in request, and the page runs signed out: the harness's token stays
// in this process (config.cjs). So what the page asks of /api/ is signed here,
// with the harness's token when it has one. Without one every tile is refused
// and a run measures nothing but 401s.
const signedIn = token().catch(() => null);

const server = http.createServer((req, res) => {
  const u = new URL(req.url, "http://x");
  if (u.pathname === "/__log") {
    const out = log;
    if (u.searchParams.has("clear")) log = [];
    res.setHeader("content-type", "application/json");
    return res.end(JSON.stringify(out));
  }
  if (u.pathname === "/__mode") {
    const q = u.searchParams;
    if (q.has("cache")) mode.cache = q.get("cache") === "1";
    if (q.has("delay")) mode.delay = +q.get("delay");
    if (q.has("rate")) mode.rate = +q.get("rate");
    if (q.has("flush")) memo.clear();
    res.setHeader("content-type", "application/json");
    return res.end(JSON.stringify({ ...mode, memo: memo.size }));
  }
  const t0 = Date.now();
  const isTile = req.url.startsWith("/api/tiles/");
  const rec = { t: t0, url: req.url, inm: !!req.headers["if-none-match"] };
  const finish = (status, bytes, fromMemo) => {
    Object.assign(rec, { status, ms: Date.now() - t0, bytes, memo: !!fromMemo });
    if (req.url.startsWith("/api/")) log.push(rec);
  };
  // The round trip (delay), then the body's turn on the link (rate).
  const later = (fn, bytes = 0) => {
    if (!isTile || (!mode.delay && !mode.rate)) return fn();
    const ready = Date.now() + mode.delay;
    let at = ready;
    if (mode.rate) {
      linkFree = Math.max(linkFree, ready) + bytes / mode.rate;
      at = linkFree;
    }
    setTimeout(fn, Math.max(0, at - Date.now()));
  };
  const cacheable = isTile && mode.cache && req.method === "GET";
  if (cacheable && memo.has(req.url)) {
    const m = memo.get(req.url);
    return later(() => {
      res.writeHead(m.status, m.headers);
      res.end(m.body);
      finish(m.status, m.body.length, true);
    }, m.body.length);
  }
  signedIn.then((t) => {
    const sent = { ...req.headers, host: HOST };
    if (t && req.url.startsWith("/api/") && !sent.authorization) sent.authorization = `Bearer ${t}`;
    const p = http.request({ ...UP, method: req.method, path: req.url, headers: sent, agent }, (r) => {
      const chunks = [];
      r.on("data", (c) => chunks.push(c));
      r.on("end", () => {
        const body = Buffer.concat(chunks);
        const headers = { ...r.headers };
        delete headers["transfer-encoding"];
        headers["content-length"] = body.length;
        if (cacheable && [200, 204, 404].includes(r.statusCode)) memo.set(req.url, { status: r.statusCode, headers, body });
        later(() => {
          res.writeHead(r.statusCode, headers);
          res.end(body);
          finish(r.statusCode, body.length, false);
        }, body.length);
      });
    });
    p.on("error", (e) => {
      res.writeHead(502);
      res.end(String(e));
      finish(502, 0);
    });
    req.pipe(p);
  });
});

// Vite's HMR websocket, passed straight through.
server.on("upgrade", (req, sock, head) => {
  const upSock = net.connect(UP.port, UP.host, () => {
    const lines = Object.entries({ ...req.headers, host: HOST }).map(([k, v]) => `${k}: ${v}`);
    upSock.write(`${req.method} ${req.url} HTTP/1.1\r\n${lines.join("\r\n")}\r\n\r\n`);
    upSock.write(head);
    sock.pipe(upSock);
    upSock.pipe(sock);
  });
  upSock.on("error", () => sock.destroy());
  sock.on("error", () => upSock.destroy());
});
server.keepAliveTimeout = 60000;
// Loopback only: it relays to the dev stack without any check of its own.
server.listen(PORT, "127.0.0.1", () => console.error(`proxy on 127.0.0.1:${PORT} -> ${APP}`));

module.exports = { PORT };
