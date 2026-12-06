// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// Everything the map fetches carries the sign-in.
//
// The server now serves tiles, glyphs and the icon sheet only to a signed-in
// request (Caddy asks /auth/check before every tile), because which areas a
// server has tiles for says roughly where its people live. MapLibre fetches
// all of them itself, and an <img> cannot send a header at all, so a request
// that misses the header here is a blank map, a legend without icons, or a
// place without its symbol — and nothing in the page says why.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { TOKEN_KEY } from "../api/client";
import { webTransformRequest } from "../pages/maps/hooks/useMapInit";
import { miniMapRequest } from "../components/map/MapLibreMap";
import { waitForTilesHealthy } from "../pages/maps/hooks/regionDownloadUtils";

const ORIGIN = "https://tracks.example";
const SIGNED_IN = { Authorization: "Bearer a.b.c" };

beforeEach(() => localStorage.setItem(TOKEN_KEY, "a.b.c"));
afterEach(() => {
  localStorage.removeItem(TOKEN_KEY);
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("the maps page's requests", () => {
  it("send the sign-in with a vector tile", () => {
    const r = webTransformRequest("/api/tiles/master_overlay/9/88/180.mvt", "Tile", ORIGIN);
    expect(r.url).toBe(`pmt://${ORIGIN}/api/tiles/master_overlay/9/88/180.mvt`);
    expect(r.headers).toEqual(SIGNED_IN);
  });

  it("send it with a glyph range and a raster tile", () => {
    for (const [url, type] of [
      ["/api/fonts/Noto Sans Regular/0-255.pbf", "Glyphs"],
      ["/api/tiles/planet_dem_z7/3/1/2.webp", "Tile"],
    ]) {
      const r = webTransformRequest(url, type, ORIGIN);
      expect(r.url).toBe(ORIGIN + url);
      expect(r.headers).toEqual(SIGNED_IN);
    }
  });

  it("send it with the icon sheet, whose URL is absolute", () => {
    // webStyle makes the sprite URL absolute, and the transform once passed
    // over anything not root-relative: the sheet went unsigned.
    const url = `${ORIGIN}/api/sprite/usgs@2x.png?v=1a2b`;
    const r = webTransformRequest(url, "SpriteImage", ORIGIN);
    expect(r.url).toBe(url);
    expect(r.headers).toEqual(SIGNED_IN);
  });

  it("send nothing to any other origin", () => {
    expect(webTransformRequest("https://elsewhere.example/api/tiles/x.mvt", "Tile", ORIGIN)).toBeUndefined();
    expect(webTransformRequest("https://elsewhere.example/x.png", "Image", ORIGIN)).toBeUndefined();
  });

  it("are still made when signed out, for the server to refuse", () => {
    localStorage.removeItem(TOKEN_KEY);
    const r = webTransformRequest("/api/tiles/basemap/0/0/0.mvt", "Tile", ORIGIN);
    expect(r.headers).toEqual({});
  });
});

describe("the small maps' requests", () => {
  it("send the sign-in to this server and nothing elsewhere", () => {
    const r = miniMapRequest("/api/tiles/basemap/4/2/5.mvt", ORIGIN);
    expect(r).toEqual({ url: `${ORIGIN}/api/tiles/basemap/4/2/5.mvt`, headers: SIGNED_IN });
    expect(miniMapRequest("https://elsewhere.example/a.png", ORIGIN)).toBeUndefined();
  });
});

describe("the map files fetched beside MapLibre", () => {
  const ok = (body) => ({ ok: true, status: 200, json: async () => body, blob: async () => new Blob(["png"]) });

  it("ask for the icon sheet's version signed in", async () => {
    vi.resetModules(); // the version is fetched once per page
    const fetch = vi.fn(async () => ok({ version: "1a2b" }));
    vi.stubGlobal("fetch", fetch);
    const { spriteVersion } = await import("../pages/maps/utils/sprite");
    expect(await spriteVersion()).toBe("1a2b");
    expect(fetch.mock.calls[0][1].headers).toEqual(SIGNED_IN);
  });

  it("fetch the sheet's manifest and image signed in", async () => {
    const fetch = vi.fn(async () => ok({ peak: { x: 0, y: 0, width: 8, height: 8, pixelRatio: 2 } }));
    vi.stubGlobal("fetch", fetch);
    // jsdom has no blob: URLs and loads no images: these stand in, the image
    // loading as soon as it is given a source.
    const saved = { create: URL.createObjectURL, revoke: URL.revokeObjectURL };
    URL.createObjectURL = vi.fn(() => "blob:sheet");
    URL.revokeObjectURL = vi.fn();
    vi.stubGlobal("Image", class {
      set src(v) { this._src = v; queueMicrotask(() => this.onload?.()); }
      get src() { return this._src; }
    });
    try {
      const { fetchSpriteManifest, fetchSpriteImage } = await import("../pages/maps/utils/sprite");

      expect(await fetchSpriteManifest("1a2b", "@2x")).toHaveProperty("peak");
      const img = await fetchSpriteImage("1a2b", "@2x");

      expect(fetch.mock.calls.map(([u]) => u)).toEqual([
        "/api/sprite/usgs@2x.json?v=1a2b", "/api/sprite/usgs@2x.png?v=1a2b"]);
      for (const [, init] of fetch.mock.calls) expect(init.headers).toEqual(SIGNED_IN);
      // Drawn from the signed-in response, never fetched by its own src.
      expect(img.src).toBe("blob:sheet");
      expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:sheet");
    } finally {
      URL.createObjectURL = saved.create;
      URL.revokeObjectURL = saved.revoke;
    }
  });

  it("refuse an image the server would not serve", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: false, status: 401 })));
    const { fetchSpriteImage } = await import("../pages/maps/utils/sprite");
    await expect(fetchSpriteImage(null, "")).rejects.toThrow(/401/);
  });

  it("check the tile server is back signed in", async () => {
    // Unsigned, the check was refused every time and waited out its timeout
    // after each area install.
    const fetch = vi.fn(async () => ({ ok: true }));
    vi.stubGlobal("fetch", fetch);
    expect(await waitForTilesHealthy(() => true, 1000)).toBe(true);
    expect(fetch.mock.calls[0][1].headers).toEqual(SIGNED_IN);
  });
});
