// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
import { useState, useEffect } from "react";
import { api } from "../../../api/client";

// Owns the map-data "setup" status that feeds the single download/error toast.
// Two independent sources are folded together here:
//   • Global downloads (basemap overview + DEM) — polled from the backend every
//     4s while one is running and once a minute otherwise (a steady 4 s poll on
//     an idle map counted against a reverse proxy's request limit). Fully
//     self-contained (no map, own state).
//   • Region downloads/merges — passed in from useRegionDownload's `regions`
//     list (this hook only buckets them; it does not own that data).
// Returns the pre-bucketed arrays the toast renders plus `showToast`, so the
// derived-filter noise stays out of the component body.
// What the progress pill says. The map is set up once the basemap and
// terrain are in; the long-trail overview is built after them, from a crawl of
// the whole world's trails that takes an hour or more, and the map works
// without it. Called "Setting up map data", it read as a map still not ready
// long after it was.
// Contours traced again at startup (missing, or an update that starts them a
// zoom earlier) are the same: the map is drawn meanwhile.
const OPTIONAL = { routes: "Adding long trails", contours: "Adding contours" };

export function progressLabel(globalActive, regionMerging) {
  const required = globalActive.filter((d) => !OPTIONAL[d.id]);
  if (required.length) return "Setting up map data";
  if (globalActive.length) return OPTIONAL[globalActive[0].id];
  if (regionMerging.length) return "Merging map tiles…";
  return "Setting up map data";
}

export function useDownloadStatus(regions) {
  const [globalDownloads, setGlobalDownloads] = useState([]);

  // Poll global download status (basemap overview + DEM).
  useEffect(() => {
    let active = true;
    let timeout;
    let downloads = [];
    async function poll() {
      if (!active) return;
      try {
        const data = await api.getGlobalDownloads();
        downloads = data.downloads || [];
        if (active) setGlobalDownloads(downloads);
      } catch {}
      const running = downloads.some((d) => d.status === "downloading");
      if (active) timeout = setTimeout(poll, running ? 4000 : 60_000);
    }
    poll();
    return () => { active = false; clearTimeout(timeout); };
  }, []);

  const regionDownloading = regions.filter(
    (r) => r.status === "downloading" || r.status === "downloading_dem" || r.status === "queued"
  );
  const regionMerging = regions.filter((r) => r.status === "merging");
  const globalActive  = globalDownloads.filter((d) => d.status === "downloading");
  const globalErrored = globalDownloads.filter((d) => d.status === "error");

  const showToast =
    regionDownloading.length > 0 || regionMerging.length > 0 ||
    globalActive.length > 0 || globalErrored.length > 0;

  return { regionDownloading, regionMerging, globalActive, globalErrored, showToast };
}
