// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.core.gpx

import com.tracks.core.spec.GPX_COLORS
import com.tracks.core.spec.GPX_CUES
import com.tracks.core.spec.GPX_SYMBOLS
import com.tracks.core.spec.GpxLimits
import com.tracks.core.spec.sportType

/**
 * Read a GPX file whole, and say what it becomes — the phone's port of the
 * server's app/services/gpx_import.py, so a file imported offline makes the
 * same tracks and places the web would. Held to it by
 * spec/fixtures/gpx_import.json (GpxImportFixtureTest); the words a file uses
 * are spec/gpx_import.yaml, and docs/gpx-import.md is the whole of what is
 * read and what is left. Change all of them together.
 *
 * [read] turns the file into a [GpxDocument]; [plan] decides what each part
 * of it becomes. Untrusted XML is read by [Xml], which refuses a DOCTYPE —
 * see its notes for why that makes the file safe to read.
 */
object GpxImport {

    class GpxException(message: String) : Exception(message)

    data class Line(
        val kind: String,          // "trk" | "rte"
        val name: String?, val cmt: String?, val desc: String?, val type: String?,
        val links: List<String>, val color: String?,
        /** `[lng, lat, ele?]` per point. */
        val points: List<List<Double?>>,
    )

    data class Waypoint(
        val lat: Double, val lng: Double, val ele: Double?,
        val name: String?, val cmt: String?, val desc: String?, val sym: String?, val type: String?,
        val links: List<String>, val color: String?, val icon: String?,
    )

    data class GpxDocument(val name: String?, val desc: String?, val lines: List<Line>, val waypoints: List<Waypoint>)

    data class Track(val name: String, val notes: String?, val color: String?, val sport: String, val coords: List<List<Double?>>)

    data class Place(
        val name: String, val notes: String?, val color: String?, val icon: String,
        val lat: Double, val lng: Double, val ele: Double?,
    )

    /** What a file becomes; [collection] is set when more than one thing does. */
    data class Plan(val collection: String?, val tracks: List<Track>, val places: List<Place>, val dropped: Int)

    // ── Reading ──────────────────────────────────────────────────────────────

    /** As the server's: one syntax both accept alike (no "1_000", "NaN", "Infinity"). */
    private val NUMBER = Regex("""[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?""")
    private val HEX = Regex("[0-9a-fA-F]{6}|[0-9a-fA-F]{8}")

    private fun number(value: String?): Double? {
        val v = value?.trim() ?: return null
        if (!NUMBER.matches(v)) return null
        return v.toDoubleOrNull()?.takeIf { it.isFinite() }
    }

    private fun hex(value: String?): String? {
        val v = value?.trim()?.trimStart('#') ?: return null
        if (!HEX.matches(v)) return null
        return "#" + v.takeLast(6).lowercase()
    }

    private fun links(el: XmlElement): List<String> {
        val out = ArrayList<String>()
        for (link in el.children("link")) {
            val href = link.attr("href")?.trim().orEmpty()
            if (href.isNotEmpty()) {
                val text = link.text("text")
                out += if (text != null && text != href) "$text: $href" else href
            }
        }
        el.text("url")?.let { url ->
            val text = el.text("urlname")
            out += if (text != null && text != url) "$text: $url" else url
        }
        return out
    }

    /** (colour, icon) from an item's extensions; the first colour in document order wins. */
    private fun extensions(el: XmlElement): Pair<String?, String?> {
        var color: String? = null
        var icon: String? = null
        for (ext in el.children("extensions")) {
            for (d in ext.iter()) {
                if (color == null && d.name == "DisplayColor") {
                    color = GPX_COLORS[d.allText().trim().lowercase()]
                } else if (color == null && d.name == "color") {
                    color = hex(d.allText())
                } else if (icon == null && d.name == "icon") {
                    icon = d.allText().trim().ifEmpty { null }
                }
            }
        }
        return color to icon
    }

    private fun point(el: XmlElement): List<Double?>? {
        val lat = number(el.attr("lat")) ?: return null
        val lng = number(el.attr("lon")) ?: return null
        if (lat !in -90.0..90.0 || lng !in -180.0..180.0) return null
        return listOf(lng, lat, number(el.text("ele")))
    }

    private fun line(el: XmlElement, kind: String): Line {
        val pts = if (kind == "trk") el.children("trkseg").flatMap { it.children("trkpt") } else el.children("rtept")
        return Line(
            kind = kind, name = el.text("name"), cmt = el.text("cmt"), desc = el.text("desc"),
            type = el.text("type"), links = links(el), color = extensions(el).first,
            points = pts.mapNotNull(::point),
        )
    }

    /** The whole of a GPX file. Throws [GpxException] for anything that is not one. */
    fun read(bytes: ByteArray): GpxDocument {
        val root = try {
            Xml.parse(bytes)
        } catch (e: XmlException) {
            throw GpxException("not a readable GPX file: ${e.message}")
        }
        if (root.name != "gpx") throw GpxException("not a GPX file")
        val meta = root.children("metadata").firstOrNull()
        val lines = ArrayList<Line>()
        val waypoints = ArrayList<Waypoint>()
        for (el in root.elements) {
            when (el.name) {
                "trk", "rte" -> lines += line(el, el.name)
                "wpt" -> {
                    val p = point(el) ?: continue
                    val (color, icon) = extensions(el)
                    waypoints += Waypoint(
                        lat = p[1]!!, lng = p[0]!!, ele = p[2], name = el.text("name"), cmt = el.text("cmt"),
                        desc = el.text("desc"), sym = el.text("sym"), type = el.text("type"),
                        links = links(el), color = color, icon = icon,
                    )
                }
            }
        }
        // GPX 1.1 keeps the file's name in <metadata>; 1.0 put it on the root.
        return GpxDocument(
            name = meta?.text("name") ?: root.text("name"),
            desc = meta?.text("desc") ?: root.text("desc"),
            lines = lines, waypoints = waypoints,
        )
    }

    // ── Planning ─────────────────────────────────────────────────────────────

    private val NOT_WORD = Regex("[^a-z0-9]+")

    private fun word(value: String?): String = NOT_WORD.replace(value.orEmpty().lowercase(), " ").trim()

    /** A file's symbol as a place icon: the whole word, else without its first word. */
    fun iconFor(symbol: String?): String? {
        val key = word(symbol)
        if (key.isEmpty()) return null
        GPX_SYMBOLS[key]?.let { return it }
        val space = key.indexOf(' ')
        return if (space >= 0) GPX_SYMBOLS[key.substring(space + 1)] else null
    }

    private fun isCue(w: Waypoint) = word(w.sym) in GPX_CUES || word(w.type) in GPX_CUES

    private val BREAK = Regex("(?i)<br\\s*/?>|</p\\s*>")
    private val TAG = Regex("<[^>]+>")
    private val GAP = Regex("\n{3,}")

    /** Plain text from a description, which apps often write as HTML. */
    private fun clean(text: String?): String? {
        if (text.isNullOrEmpty()) return null
        var t = BREAK.replace(text, "\n")
        t = TAG.replace(t, "")
        t = t.split("\n").joinToString("\n") { it.trim() }
        return GAP.replace(t, "\n\n").trim().ifEmpty { null }
    }

    private fun notes(name: String, desc: String?, cmt: String?, links: List<String>): String? {
        val parts = ArrayList<String>()
        for (t in listOf(clean(desc), clean(cmt))) {
            if (t != null && t != name && t !in parts) parts += t
        }
        for (link in links) if (link !in parts) parts += link
        return takeCodePoints(parts.joinToString("\n\n"), GpxLimits.NOTES).trim().ifEmpty { null }
    }

    private fun name(value: String?): String? =
        takeCodePoints(value.orEmpty().trim(), GpxLimits.NAME).trim().ifEmpty { null }

    /**
     * The first [n] characters as Python counts them — code points, so an
     * emoji is one, where String.take would count its two UTF-16 halves and
     * could cut between them.
     */
    private fun takeCodePoints(s: String, n: Int): String {
        var count = 0
        var i = 0
        while (i < s.length && count < n) {
            i += if (s[i].isHighSurrogate() && i + 1 < s.length && s[i + 1].isLowSurrogate()) 2 else 1
            count++
        }
        return s.substring(0, i)
    }

    private fun sport(type: String?): String {
        // The activity classifier already reads the words apps write here.
        val s = if (type != null) sportType(type) else "other"
        return if (s == "other") "hiking" else s
    }

    /** The file name without folders or extension, as a name for what has none. */
    fun baseName(filename: String?): String {
        var stem = filename.orEmpty().replace('\\', '/').trimEnd('/').substringAfterLast('/')
        if ('.' in stem) stem = stem.substringBeforeLast('.')
        return name(stem) ?: "Imported"
    }

    /**
     * What the document becomes. Tracks are the `<trk>` lines with two points
     * or more — its routes only when it has none, since a file with both
     * usually holds one way twice. Waypoints are places, except a line's turn
     * cues. A file of one point is a place. More than one thing comes in as a
     * collection named for the file. Throws [GpxException] when nothing does.
     */
    fun plan(doc: GpxDocument, filename: String? = null): Plan {
        val label = name(doc.name) ?: baseName(filename)
        val lines = doc.lines.filter { it.kind == "trk" && it.points.size >= 2 }
            .ifEmpty { doc.lines.filter { it.kind == "rte" && it.points.size >= 2 } }
        val wpts = doc.waypoints.filter { !(lines.isNotEmpty() && isCue(it)) }

        val tracks = lines.mapIndexed { i, ln ->
            val only = lines.size == 1
            val name = name(ln.name) ?: if (only) label else "$label ${i + 1}"
            var notes = notes(name, ln.desc, ln.cmt, ln.links)
            if (notes == null && only) notes = notes(name, doc.desc, null, emptyList())
            Track(name, notes, ln.color, sport(ln.type), ln.points)
        }.toMutableList()

        val places = wpts.mapIndexed { i, w ->
            val name = name(w.name) ?: if (wpts.size == 1) label else "$label ${i + 1}"
            Place(
                name = name, notes = notes(name, w.desc, w.cmt, w.links), color = w.color,
                icon = iconFor(w.sym) ?: iconFor(w.icon) ?: "marker",
                lat = w.lat, lng = w.lng, ele = w.ele,
            )
        }.toMutableList()

        if (tracks.isEmpty() && places.isEmpty()) {
            val ln = doc.lines.firstOrNull { it.points.isNotEmpty() }
                ?: throw GpxException("there are no tracks or places in it")
            val p = ln.points.first()
            val name = name(ln.name) ?: label
            places += Place(name, notes(name, ln.desc, ln.cmt, ln.links), ln.color, "marker", p[1]!!, p[0]!!, p[2])
        }

        val dropped = maxOf(0, tracks.size - GpxLimits.TRACKS) + maxOf(0, places.size - GpxLimits.PLACES)
        val keptTracks = tracks.take(GpxLimits.TRACKS)
        val keptPlaces = places.take(GpxLimits.PLACES)
        val collection = if (keptTracks.size + keptPlaces.size > 1) label else null
        return Plan(collection, keptTracks, keptPlaces, dropped)
    }
}
