// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.map

/**
 * GPX 1.1 for one track or one place, for handing to another app.
 *
 * Written by hand rather than through an XML library: two element shapes, and
 * the only thing that can go wrong is an unescaped name. Everything Tracks
 * knows about the item goes out in the forms other apps read, and that the
 * importer (core gpx/GpxImport) reads back, so an export imports as the same
 * thing: the notes as `<desc>`, a track's sport as `<type>` and its colour as
 * gpx_style's line colour, a place's symbol as `<sym>` and its colour as
 * OsmAnd's. The web writes the same (frontend utils/gpx.js, mapItems.js).
 */
object Gpx {
    private const val HEAD = """<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="Tracks" xmlns="http://www.topografix.com/GPX/1/1" xmlns:gpx_style="http://www.topografix.com/GPX/gpx_style/0/2" xmlns:osmand="https://osmand.net">
"""

    /** `#RRGGBB` as six hex digits, or null when it is not a colour. */
    private fun hex6(color: String?): String? =
        color?.trim()?.removePrefix("#")?.takeIf { Regex("[0-9a-fA-F]{6}").matches(it) }?.lowercase()

    /** `[lng, lat, ele?]` per vertex, as the track stores its line. */
    fun track(
        name: String,
        line: List<List<Double?>>,
        notes: String? = null,
        sport: String? = null,
        color: String? = null,
    ): String = buildString {
        append(HEAD)
        append("  <trk>\n    <name>").append(escape(name)).append("</name>\n")
        notes?.takeIf { it.isNotBlank() }?.let { append("    <desc>").append(escape(it)).append("</desc>\n") }
        sport?.takeIf { it.isNotBlank() }?.let { append("    <type>").append(escape(it)).append("</type>\n") }
        hex6(color)?.let {
            append("    <extensions><gpx_style:line><gpx_style:color>").append(it)
            append("</gpx_style:color></gpx_style:line></extensions>\n")
        }
        append("    <trkseg>\n")
        for (p in line) {
            val lng = p.getOrNull(0) ?: continue
            val lat = p.getOrNull(1) ?: continue
            append("      <trkpt lat=\"").append(lat).append("\" lon=\"").append(lng).append("\">")
            p.getOrNull(2)?.let { append("<ele>").append(it).append("</ele>") }
            append("</trkpt>\n")
        }
        append("    </trkseg>\n  </trk>\n</gpx>\n")
    }

    fun place(
        name: String,
        lat: Double,
        lng: Double,
        ele: Double?,
        notes: String? = null,
        icon: String? = null,
        color: String? = null,
    ): String = buildString {
        append(HEAD)
        append("  <wpt lat=\"").append(lat).append("\" lon=\"").append(lng).append("\">")
        ele?.let { append("<ele>").append(it).append("</ele>") }
        append("<name>").append(escape(name)).append("</name>")
        notes?.takeIf { it.isNotBlank() }?.let { append("<desc>").append(escape(it)).append("</desc>") }
        // The plain dot is no symbol at all.
        icon?.takeIf { it.isNotBlank() && it != "marker" }?.let { append("<sym>").append(escape(it)).append("</sym>") }
        hex6(color)?.let { append("<extensions><osmand:color>#").append(it).append("</osmand:color></extensions>") }
        append("</wpt>\n</gpx>\n")
    }

    /** A file name for the system save dialog. */
    fun fileName(name: String): String =
        name.replace(Regex("[^A-Za-z0-9 ._-]"), "").trim().ifEmpty { "track" } + ".gpx"

    private fun escape(s: String) = s
        .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        .replace("\"", "&quot;").replace("'", "&apos;")
}
