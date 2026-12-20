// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// Escape XML-special characters so a route name containing & < > " ' (e.g.
// "Smith & Jones Trail") produces valid GPX rather than a malformed file Garmin
// and other tools reject. Coordinates are numeric, so only text needs escaping.
function _xmlEscape(s) {
  return String(s).replace(/[<>&'"]/g, (c) => (
    { "<": "&lt;", ">": "&gt;", "&": "&amp;", "'": "&apos;", '"': "&quot;" }[c]
  ));
}

const NAMESPACES = 'xmlns="http://www.topografix.com/GPX/1/1" xmlns:gpx_style="http://www.topografix.com/GPX/gpx_style/0/2" xmlns:osmand="https://osmand.net"';

/** Six lower-case hex digits from "#RRGGBB", or null when it is not a colour. */
export const hex6 = (c) => (/^#?[0-9a-f]{6}$/i.test(String(c ?? "").trim()) ? String(c).trim().replace("#", "").toLowerCase() : null);

/**
 * A track as GPX 1.1, with what Tracks knows about it in the forms other apps
 * read and the importer (backend services/gpx_import.py) reads back: notes as
 * <desc>, the sport as <type>, the colour as gpx_style's line colour. The
 * phone writes the same (Gpx.kt).
 */
export function formatGpx(geojson, name = "Route", { notes = null, sport = null, color = null } = {}) {
  const coords = geojson?.features?.[0]?.geometry?.coordinates;
  if (!coords) return "";

  const trkpts = coords
    .map((c) => {
      const ele = c[2] != null ? `<ele>${c[2].toFixed(1)}</ele>` : "";
      return `<trkpt lat="${c[1]}" lon="${c[0]}">${ele}</trkpt>`;
    })
    .join("\n");
  const hex = hex6(color);
  const meta = [
    notes ? `\n    <desc>${_xmlEscape(notes)}</desc>` : "",
    sport ? `\n    <type>${_xmlEscape(sport)}</type>` : "",
    hex ? `\n    <extensions><gpx_style:line><gpx_style:color>${hex}</gpx_style:color></gpx_style:line></extensions>` : "",
  ].join("");

  return `<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="Tracks"
     ${NAMESPACES}>
  <trk>
    <name>${_xmlEscape(name)}</name>${meta}
    <trkseg>
${trkpts}
    </trkseg>
  </trk>
</gpx>`;
}

export { NAMESPACES as GPX_NAMESPACES };
