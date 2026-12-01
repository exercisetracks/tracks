// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
import { useEffect, useState, useRef } from "react";
import maplibregl from "../../../lib/maplibre";
import "maplibre-gl/dist/maplibre-gl.css";
import { api } from "../../../api/client";
import { buildStyle, MERGED_SOURCE } from "../style";
import { buildSourceUrl, buildDemSources } from "../style/sources";
import { buildHillshade, hillshadeBeforeId } from "../style/layers/hillshade";
import { packRegions } from "../style/layers/publiclands";
import { spriteBase, spriteVersion } from "../utils/sprite";
import { installMissingTrailLogo } from "../trailBadge";
import { MAX_PITCH } from "./use3D";
import { setTileVersions, versionedTileUrl } from "../tileVersions";
import { withLayerToggles } from "./useLayerToggles";
import { fetchRegions } from "./useRegionDownload";
import { installedTrailFilters } from "../style/layers/trails";

const PMT_PROTOCOL = "pmt";

async function pmtHandler(params, abortController) {
  const url = params.url.slice(PMT_PROTOCOL.length + 3);
  const options = {};
  if (params.method) options.method = params.method;
  if (params.headers) options.headers = params.headers;
  if (params.credentials) options.credentials = params.credentials;
  if (abortController) options.signal = abortController.signal;
  const response = await fetch(url, options);
  if (response.status === 204) {
    throw new Error("no tile");
  }
  if (!response.ok) {
    // `status` mirrors MapLibre's AJAXError, so the 409 recheck
    // (staleTileRecheck.js) can read it without parsing the message.
    const err = new Error(`HTTP ${response.status}`);
    err.status = response.status;
    err.url = url;
    throw err;
  }
  const buffer = await response.arrayBuffer();
  return {
    data: buffer,
    cacheControl: response.headers.get("Cache-Control"),
    expires: response.headers.get("Expires"),
  };
}

const WORKER_PROTOCOL_CODE = `
self.addProtocol('${PMT_PROTOCOL}', async (params, abortController) => {
  const url = params.url.slice(${PMT_PROTOCOL.length + 3});
  const options = {};
  if (params.method) options.method = params.method;
  if (params.headers) options.headers = params.headers;
  if (params.credentials) options.credentials = params.credentials;
  if (abortController) options.signal = abortController.signal;
  const response = await fetch(url, options);
  if (response.status === 204) {
    throw new Error('no tile');
  }
  if (!response.ok) {
    throw new Error('HTTP ' + response.status);
  }
  const buffer = await response.arrayBuffer();
  return { data: buffer, cacheControl: response.headers.get('Cache-Control'), expires: response.headers.get('Expires') };
});
`;

/**
 * The planning style as the browser loads it.
 *
 * - One vector source for every archive (mergeSources): a tile on screen is
 *   one request, not four.
 * - The sprite as an absolute URL. MapLibre 6 refuses a relative one ("must
 *   be absolute") and carries on without it, so from the upgrade on the web map
 *   had no icons at all -- no peaks, no POIs, no vegetation patterns -- and a
 *   saved place's symbol (binoculars for a viewpoint) fell back to something
 *   else, while the phone, whose served style is made absolute by the backend,
 *   drew them. Glyph URLs are resolved differently and work relative.
 * - The sprite by its version (utils/sprite.js), so a cached manifest is only
 *   ever paired with the image it was built with.
 * - The tiles by their version (`tileVersion`, what /api/tiles/version
 *   answers), when it is known before the map is made. Built unversioned, the
 *   style's first screen was fetched twice: once at the bare URL, which the
 *   server marks no-cache with no ETag and so is downloaded in full on every
 *   page load, then again when refreshTiles re-pointed the source at `?v=` on
 *   `load` -- a source reload, and ~0.9 MB a load at z4, a whole screen on a
 *   z12 deep link (docs/map-performance-audit.md, F7). The URLs come from
 *   buildSourceUrl, the function refreshTiles compares against, so its first
 *   check finds nothing to change; it stays for the changes after load.
 *   Where the server has a per-cell manifest (`tileVersion.cells`), the
 *   `?v=merged` in the template is only the fallback: transformRequest puts
 *   each tile's own version over it, and the template is never moved again
 *   (webTransformRequest). useMapInit hands the same answer to tileVersions
 *   before the map is made, so refreshTiles' first diff is against it and
 *   finds nothing either.
 * - The DEM and its hillshade when the version says the archive exists, put
 *   where ensureDemSource would put them, so they too are fetched once and
 *   ensureDemSource finds them already there. Without a version (the endpoint
 *   failed or was slow), the style is what it always was and refreshTiles does
 *   it all after load.
 * - The overlay's public lands filtered to the installed packs' regions
 *   (`tileVersion.publiclands`), so where a pack draws a region the overlay
 *   does not draw it again. Those filters are on the merged source, where a
 *   setFilter after load would reload it whole; carried here, refreshTiles
 *   (applyPackRegions) finds them already set. Without a version, no region
 *   is filtered, and refreshTiles sets them once it has one.
 */
export function webStyle(origin = window.location.origin, spriteVersion = null, tileVersion = null) {
  const style = buildStyle("", { merged: true, packRegions: packRegions(tileVersion) });
  const sprite = new URL(spriteBase(spriteVersion), origin).href;
  if (!tileVersion) return { ...style, sprite };

  const sources = { ...style.sources };
  let layers = style.layers;
  // basemap_overview reads the merged tiles too (mergeSources), so it is
  // versioned by the same URL, and refreshTiles treats the two alike.
  const mergedUrl = buildSourceUrl(MERGED_SOURCE, tileVersion.merged);
  for (const id of [MERGED_SOURCE, "basemap_overview"]) {
    if (sources[id]) sources[id] = { ...sources[id], tiles: [mergedUrl] };
  }
  // The same rule and the same definitions as ensureDemSource: only once the
  // regional archive exists, the overview by its own version.
  if (tileVersion.master_dem) {
    Object.assign(sources, buildDemSources(tileVersion.master_dem, tileVersion.planet_dem_z7));
    const at = layers.findIndex((l) => l.id === hillshadeBeforeId(layers));
    const relief = buildHillshade().filter((l) => !layers.some((x) => x.id === l.id));
    layers = at < 0 ? [...layers, ...relief] : [...layers.slice(0, at), ...relief, ...layers.slice(at)];
  }
  return { ...style, sources, layers, sprite };
}

/**
 * The style the map is made with: webStyle, with the layer choices saved in
 * this browser already written into it (withLayerToggles). Set after load
 * instead, they reloaded the merged source and parsed the first screen twice
 * (docs/map-performance-audit.md, F2); written here, applyInitial finds
 * nothing to change on a normal start.
 *
 * The basemap trails masked by the installed areas (`regions`, the regions
 * list) likewise. useRegionDownload wrote that mask with setFilter once the
 * list arrived after load, and every trails_* layer reads the merged source:
 * 8 setFilters, one reload, and the first screen's 12 tiles parsed 24 times.
 * Without a list (it failed or was slow), the trails are unmasked as before
 * and useRegionDownload masks them when its own list comes.
 */
export function firstStyle(origin = window.location.origin, spriteVersion = null, tileVersion = null, regions = null) {
  const style = withLayerToggles(webStyle(origin, spriteVersion, tileVersion));
  if (!Array.isArray(regions)) return style;
  const filters = installedTrailFilters(regions);
  return { ...style, layers: style.layers.map((l) => (l.id in filters ? { ...l, filter: filters[l.id] } : l)) };
}

// Long enough for a server that is merely busy, short enough that a hung
// endpoint costs the first screen little more than the double fetch it saves.
const TILE_VERSION_WAIT_MS = 1500;

/**
 * The tile versions for the first style, or null to build it unversioned as
 * before: on a failed request, an answer that is not a version map, or no
 * answer within TILE_VERSION_WAIT_MS. Fetched alongside the sprite's version,
 * which the map already waits for, so on a healthy server it adds no wait.
 */
export function firstTileVersion(fetchVersion = api.getTileVersion, waitMs = TILE_VERSION_WAIT_MS) {
  return answerWithin(fetchVersion, waitMs, (v) => (v && typeof v === "object" ? v : null));
}

/**
 * The regions list for the first style's trail mask (firstStyle), or null to
 * build it unmasked: on a failed request, an answer that is not a list, or no
 * answer within the same wait as the tile version, alongside which it is
 * fetched. It is the request useRegionDownload makes at the same moment
 * (fetchRegions shares it), so the mask costs the page no request of its own.
 */
export function firstRegions(fetchList = fetchRegions, waitMs = TILE_VERSION_WAIT_MS) {
  return answerWithin(fetchList, waitMs, (r) => (Array.isArray(r) ? r : null));
}

// What `fetch` answers, through `accept`, or null on a failure or after waitMs.
function answerWithin(fetch, waitMs, accept) {
  let timer;
  const timeout = new Promise((resolve) => { timer = setTimeout(() => resolve(null), waitMs); });
  const answer = Promise.resolve()
    .then(fetch)
    .then(accept)
    .catch(() => null);
  return Promise.race([answer, timeout]).finally(() => clearTimeout(timer));
}

/**
 * The map's transformRequest. Root-relative `/api/` URLs are made absolute,
 * because the workers that fetch tiles have no page to resolve them against;
 * vector tiles go through the pmt protocol, whose handler turns a 204 into "no
 * tile" rather than an error.
 *
 * Merged tiles also get their own version here (tileVersions.versionedTileUrl),
 * not in the source's URL template: the template is one string for every tile,
 * so a version in it changes every tile's URL at once, and setTiles reloads the
 * whole source (docs/map-performance-audit.md, F5). With the version applied
 * per request, the template never has to change while a manifest exists, and a
 * change reloads only the tiles whose cells moved (refreshTiles). The prefetch
 * builds its URLs through this same function (useTilePrefetch), so it fetches
 * exactly what MapLibre will ask for.
 */
export function webTransformRequest(url, resourceType, origin = window.location.origin) {
  if (!url.startsWith("/api/")) return undefined;
  if (resourceType === "Tile" && url.includes(".mvt")) {
    return { url: `${PMT_PROTOCOL}://${origin}${versionedTileUrl(url)}` };
  }
  return { url: origin + url };
}

/**
 * How many zoom levels' worth of tiles MapLibre keeps in memory: 20 where the
 * browser reports 8 GB or more, 10 elsewhere (MapLibre's default is 5).
 *
 * At five, the cache held 75 merged tiles at 1600x1000, and eight screens of
 * wandering at z14 had evicted the start: coming back took 78 ms and every
 * tile again. Ten brought it back from memory in 17 ms; twenty holds about the
 * last 25 screens of new ground (docs/map-performance-audit.md, F8 and
 * section 3.5). The cost is memory, about 0.3 GB more than the default for
 * ten and 0.6 GB for twenty once full, so the deeper cache is kept to machines
 * that say they have it. Only Chromium reports `deviceMemory` (and caps it at
 * 8); Firefox and Safari get 10. An evicted tile is still in the HTTP cache,
 * so the shallower depth costs a parse, not a download.
 */
export function tileCacheZoomLevels(deviceMemory) {
  return deviceMemory >= 8 ? 20 : 10;
}

export function useMapInit(containerRef) {
  const [map, setMap] = useState(null);
  const [ready, setReady] = useState(false);
  const [error, setError] = useState(null);
  const loadedRef = useRef(false);

  useEffect(() => {
    if (!containerRef.current) return;
    let instance = null;
    let safetyTimer = null;
    let cancelled = false;

    maplibregl.addProtocol(PMT_PROTOCOL, pmtHandler);
    const blob = new Blob([WORKER_PROTOCOL_CODE], { type: "application/javascript" });
    const workerUrl = URL.createObjectURL(blob);
    maplibregl.importScriptInWorkers(workerUrl).finally(() => {
      URL.revokeObjectURL(workerUrl);
    });

    // The sprite's version before the map: the style names the sheet by it,
    // and MapLibre fetches the sheet the moment the map is built. A
    // version-less sheet is what left a stale half in the browser cache.
    // The tiles' version alongside it, for the same reason (webStyle).
    // And the installed areas, for the trail mask (firstStyle).
    Promise.all([spriteVersion(), firstTileVersion(), firstRegions()]).then(([version, tileVersion, regions]) => {
      if (cancelled || !containerRef.current) return;
      // Before the map exists, so its first tile request already carries its
      // own version. Cleared when there is no manifest, so a map mounted after
      // one that had it does not request under a manifest it never fetched.
      setTileVersions(tileVersion);
      instance = new maplibregl.Map({
        container: containerRef.current,
        style: firstStyle(window.location.origin, version, tileVersion, regions),
        center: [-98.5, 39.8],
        zoom: 4,
        minZoom: 1,
        maxZoom: 17,
        // This is a US-focused app that never pans across the antimeridian, so we
        // don't need MapLibre to render the wrapped-around duplicate world copies it
        // draws by default at low zoom — dropping them cuts tile requests and draw
        // calls at the global overview for free.
        renderWorldCopies: false,
        // No symbol fade animation. Collision detection is disabled style-wide
        // (withStablePlacement in style/index.js), so the only time a symbol
        // appears/disappears is when the underlying tile data changes across a
        // zoom level — and the paper-map feel we want is for it to just BE there,
        // not shimmer in over 300ms while placement settles.
        fadeDuration: 0,
        // A draw-distance limit: past 60° the view reaches the horizon, where the
        // terrain tile fan explodes and a laptop on battery could barely move the
        // map. Kept in sync with MAX_PITCH in use3D.js and the phone's.
        maxPitch: MAX_PITCH,
        // No maxTileCacheSize override: MapLibre's default cache is sized
        // dynamically from the current viewport's tile count, which is exactly
        // what we want in 3D — at high tilt the visible-tile set balloons, and a
        // fixed cap smaller than that set thrashed (evict → refetch) as you panned,
        // making distant terrain flash between rendered and blank. Letting it
        // auto-size keeps the tilted horizon resident.
        // maxTileCacheZoomLevels deepens that dynamic size rather than fixing
        // it (tileCacheZoomLevels).
        maxTileCacheZoomLevels: tileCacheZoomLevels(navigator.deviceMemory),
        // Abort in-flight tile requests for zoom levels the camera is flying past
        // (MapLibre's default). Keeping them alive (false) floods the tile worker
        // and network with tiles that are already stale before they arrive, which
        // is exactly the churn that made fast zoom stutter — the destination level
        // loads sooner when the doomed intermediate requests get out of its way.
        cancelPendingTileRequestsWhileZooming: true,
        // Don't re-download tiles we already hold just because an HTTP expiry
        // lapsed. The basemap/overlay/DEM archives only change on a region merge
        // (handled explicitly via the ?v=mtime cache-bust), so honouring per-tile
        // expiry only buys pointless refetches that slow re-visited zoom levels.
        refreshExpiredTiles: false,
        attributionControl: false,
        transformRequest: (url, resourceType) => webTransformRequest(url, resourceType),
      });

      // Small distance scale bar (imperial — US hiking app, feet elevations).
      instance.addControl(
        new maplibregl.ScaleControl({ maxWidth: 110, unit: "imperial" }),
        "bottom-left",
      );
      // Re-home it to the bottom-CENTER, clear of the corner button stacks that were
      // covering it. Its corner container is anchored bottom-left, so moving the
      // element under the map container lets `left:50%` center it on the full width.
      const scaleEl = instance.getContainer().querySelector(".maplibregl-ctrl-scale");
      if (scaleEl) {
        const scaleWrap = document.createElement("div");
        Object.assign(scaleWrap.style, {
          position: "absolute", left: "50%", bottom: "8px",
          transform: "translateX(-50%)", zIndex: "1", pointerEvents: "none",
        });
        scaleWrap.appendChild(scaleEl);
        instance.getContainer().appendChild(scaleWrap);
        // Hide the flat scale bar once the camera tilts into 3D: a single bar isn't
        // meaningful across a pitched perspective, and MapLibre re-solves its width
        // every frame there — which is the "jitter" seen while panning tilted.
        const syncScaleVis = () => {
          scaleWrap.style.display = instance.getPitch() > 5 ? "none" : "";
        };
        instance.on("pitch", syncScaleVis);
        syncScaleVis();
      }

      // Generate long-trail emblem badges on demand the first time the route-icon
      // layer asks for them (keyed off the trail name; see trailLogos.js).
      instance.on("styleimagemissing", (e) => installMissingTrailLogo(instance, e.id));

      instance.on("load", () => {
        loadedRef.current = true;
        setReady(true);
        setError(null);
        instance.setSky({
          "sky-color": "#a8d8f0",
          "horizon-color": "#f4e8d1",
          "fog-color": "#dce8f2",
          "fog-ground-blend": 0.5,
          "horizon-fog-blend": 0.6,
          "sky-horizon-blend": 0.2,
          "atmosphere-blend": 0.8,
        });
      });
      // Dev-only handle for debugging / automated screenshots. Guarded so it
      // never appears in production builds.
      if (import.meta.env.DEV) {
        window.__mapDebug = instance;
      }
      instance.on("error", (e) => {
        if (loadedRef.current) return;
        // A 409 is a tile asked for under a version that has just moved; the
        // version recheck in useRegionDownload fetches it again, so it is not
        // a reason to tell the user the map failed.
        if (e?.error?.status === 409) return;
        const msg = e?.error?.message || e?.error || "Map tile loading error";
        setError(msg);
      });

      safetyTimer = setTimeout(() => {
        if (!loadedRef.current) {
          setReady(true);
          setError("Map data not available. Download an area to get started.");
        }
      }, 8000);

      setMap(instance);
    });

    return () => {
      cancelled = true;
      clearTimeout(safetyTimer);
      instance?.remove();
      setMap(null);
      setReady(false);
      setError(null);
    };
  }, []);

  return { map, ready, error };
}
