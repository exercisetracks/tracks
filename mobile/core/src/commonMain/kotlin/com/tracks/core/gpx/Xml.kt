// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.core.gpx

/**
 * A small, strict XML reader: enough of XML for a GPX file, and nothing that
 * makes untrusted XML dangerous.
 *
 * ## Why not a library
 *
 * commonMain has none, and GPX needs little: elements, attributes, text,
 * CDATA, comments, the five predefined entities and character references.
 * What it leaves out is the point. **There is no DTD support at all** — a
 * document with a DOCTYPE is refused (as the server's importer refuses it,
 * app/services/gpx_import.py), so no entity can be declared, external or the
 * nested internal kind that expands a few kilobytes into gigabytes. An
 * undeclared entity is an error, as it is to the server's ElementTree.
 *
 * ## Why strict
 *
 * The server refuses malformed XML; a reader that guessed its way through a
 * file the server refused would make tracks from it on the phone that the web
 * could not. So a mismatched or unclosed tag, a bare `&` or `<`, or text after
 * the root is an error here too.
 *
 * Read into a tree rather than streamed: a GPX file is read once, whole, and
 * the importer looks at an item's children in any order.
 */
internal class XmlElement(
    /** The name without its namespace prefix: `gpxx:DisplayColor` is `DisplayColor`. */
    val name: String,
    val attributes: Map<String, String>,
) {
    val children = ArrayList<Any>()   // XmlElement or String

    val elements: List<XmlElement> get() = children.filterIsInstance<XmlElement>()

    fun children(name: String): List<XmlElement> = elements.filter { it.name == name }

    fun attr(name: String): String? = attributes[name]

    /** Every piece of text inside, in order, as ElementTree's itertext(). */
    fun allText(): String = buildString { appendText(this) }

    private fun appendText(out: StringBuilder) {
        for (c in children) if (c is String) out.append(c) else (c as XmlElement).appendText(out)
    }

    /** A direct child's whole text, trimmed; null when absent or empty. */
    fun text(name: String): String? =
        elements.firstOrNull { it.name == name }?.allText()?.trim()?.ifEmpty { null }

    /** This element and everything under it, in document order. */
    fun iter(): Sequence<XmlElement> = sequence {
        yield(this@XmlElement)
        for (e in elements) yieldAll(e.iter())
    }
}

internal class XmlException(message: String) : Exception(message)

internal object Xml {

    /** The root element of [bytes], decoded as their byte order mark or declaration says. */
    fun parse(bytes: ByteArray): XmlElement = parse(decode(bytes))

    fun parse(source: String): XmlElement {
        // XML reads every line ending as \n, in text and CDATA alike.
        val s = source.removePrefix("\uFEFF").replace("\r\n", "\n").replace('\r', '\n')
        if (s.contains("<!DOCTYPE", ignoreCase = true)) throw XmlException("a DOCTYPE is not read")
        return Parser(s).document()
    }

    private class Parser(val s: String) {
        var i = 0
        val stack = ArrayList<XmlElement>()
        // The open elements' full names, prefix and all, to check end tags against.
        val qnames = ArrayList<String>()
        var root: XmlElement? = null

        fun document(): XmlElement {
            val text = StringBuilder()
            while (i < s.length) {
                val c = s[i]
                if (c == '<') {
                    flush(text)
                    markup()
                } else if (c == '&') {
                    text.append(entity())
                } else {
                    text.append(c); i++
                }
            }
            flush(text)
            if (stack.isNotEmpty()) throw XmlException("<${stack.last().name}> is not closed")
            return root ?: throw XmlException("no root element")
        }

        private fun flush(text: StringBuilder) {
            if (text.isEmpty()) return
            val t = text.toString()
            text.clear()
            if (stack.isEmpty()) {
                if (t.isNotBlank()) throw XmlException("text outside the root element")
            } else {
                stack.last().children += t
            }
        }

        private fun markup() {
            when {
                s.startsWith("<!--", i) -> i = until("-->", i + 4)
                s.startsWith("<![CDATA[", i) -> {
                    val end = s.indexOf("]]>", i + 9).takeIf { it >= 0 } ?: throw XmlException("unclosed CDATA")
                    if (stack.isEmpty()) throw XmlException("CDATA outside the root element")
                    stack.last().children += s.substring(i + 9, end)
                    i = end + 3
                }
                s.startsWith("<?", i) -> i = until("?>", i + 2)
                s.startsWith("</", i) -> endTag()
                else -> startTag()
            }
        }

        private fun until(marker: String, from: Int): Int {
            val end = s.indexOf(marker, from)
            if (end < 0) throw XmlException("unclosed $marker")
            return end + marker.length
        }

        private fun name(): String {
            val start = i
            while (i < s.length && !s[i].isWhitespace() && s[i] != '/' && s[i] != '>' && s[i] != '=') i++
            if (i == start) throw XmlException("a tag with no name")
            return s.substring(start, i)
        }

        private fun skipSpace() { while (i < s.length && s[i].isWhitespace()) i++ }

        private fun startTag() {
            i++ // <
            val qname = name()
            val attrs = LinkedHashMap<String, String>()
            while (true) {
                skipSpace()
                if (i >= s.length) throw XmlException("unclosed <$qname>")
                if (s.startsWith("/>", i)) { i += 2; open(qname, attrs, selfClosing = true); return }
                if (s[i] == '>') { i++; open(qname, attrs, selfClosing = false); return }
                val key = name()
                skipSpace()
                if (i >= s.length || s[i] != '=') throw XmlException("attribute $key has no value")
                i++
                skipSpace()
                val quote = s.getOrNull(i)
                if (quote != '"' && quote != '\'') throw XmlException("attribute $key is not quoted")
                i++
                val value = StringBuilder()
                while (true) {
                    if (i >= s.length) throw XmlException("unclosed attribute $key")
                    val c = s[i]
                    when {
                        c == quote -> { i++; break }
                        c == '<' -> throw XmlException("< in attribute $key")
                        c == '&' -> value.append(entity())
                        // Attribute-value normalisation: a line break or tab is a space.
                        c == '\n' || c == '\t' -> { value.append(' '); i++ }
                        else -> { value.append(c); i++ }
                    }
                }
                // Namespace declarations say nothing a GPX reader needs.
                if (key != "xmlns" && !key.startsWith("xmlns:")) attrs[key.substringAfter(':')] = value.toString()
            }
        }

        private fun open(qname: String, attrs: Map<String, String>, selfClosing: Boolean) {
            val el = XmlElement(qname.substringAfter(':'), attrs)
            if (stack.isEmpty()) {
                if (root != null) throw XmlException("a second root element")
                root = el
            } else {
                stack.last().children += el
            }
            if (!selfClosing) { stack += el; qnames += qname }
        }

        private fun endTag() {
            i += 2
            val qname = name()
            skipSpace()
            if (i >= s.length || s[i] != '>') throw XmlException("unclosed </$qname>")
            i++
            if (qnames.isEmpty() || qnames.last() != qname) throw XmlException("</$qname> closes nothing open")
            qnames.removeAt(qnames.lastIndex)
            stack.removeAt(stack.lastIndex)
        }

        /** An entity or character reference at `&`, decoded. */
        private fun entity(): String {
            val end = s.indexOf(';', i)
            if (end < 0 || end - i > 12) throw XmlException("a bare &")
            val ref = s.substring(i + 1, end)
            i = end + 1
            return when {
                ref == "lt" -> "<"
                ref == "gt" -> ">"
                ref == "amp" -> "&"
                ref == "quot" -> "\""
                ref == "apos" -> "'"
                ref.startsWith("#x") -> codePoint(ref.substring(2).toIntOrNull(16))
                ref.startsWith("#") -> codePoint(ref.substring(1).toIntOrNull())
                else -> throw XmlException("undefined entity &$ref;")
            }
        }

        private fun codePoint(cp: Int?): String {
            if (cp == null || cp == 0 || cp > 0x10FFFF || cp in 0xD800..0xDFFF) throw XmlException("a bad character reference")
            if (cp < 0x10000) return cp.toChar().toString()
            val v = cp - 0x10000
            return charArrayOf((0xD800 + (v shr 10)).toChar(), (0xDC00 + (v and 0x3FF)).toChar()).concatToString()
        }
    }

    // ── Bytes to text ────────────────────────────────────────────────────────

    private val ENCODING = Regex("""^<\?xml[^>]*\bencoding\s*=\s*["']([A-Za-z0-9._-]+)["']""")

    /**
     * Text from bytes, as an XML parser decodes them: a byte order mark first,
     * then the declaration's encoding, else UTF-8. UTF-8, UTF-16 (with its
     * mark), Latin-1 and Windows-1252 are read — what GPX files are written
     * in. Malformed UTF-8 is an error, as it is to the server, rather than
     * replacement characters in somebody's place names.
     */
    fun decode(bytes: ByteArray): String {
        fun b(k: Int) = bytes.getOrNull(k)?.toInt()?.and(0xFF)
        if (b(0) == 0xFF && b(1) == 0xFE) return utf16(bytes, 2, littleEndian = true)
        if (b(0) == 0xFE && b(1) == 0xFF) return utf16(bytes, 2, littleEndian = false)
        if (b(0) == 0xEF && b(1) == 0xBB && b(2) == 0xBF) return utf8(bytes.copyOfRange(3, bytes.size))
        val head = CharArray(minOf(bytes.size, 200)) { (bytes[it].toInt() and 0xFF).toChar() }.concatToString()
        return when (ENCODING.find(head)?.groupValues?.get(1)?.lowercase()) {
            null, "utf-8", "utf8", "us-ascii", "ascii" -> utf8(bytes)
            "iso-8859-1", "latin1", "latin-1", "iso8859-1", "l1" ->
                CharArray(bytes.size) { (bytes[it].toInt() and 0xFF).toChar() }.concatToString()
            "windows-1252", "cp1252" -> CharArray(bytes.size) { cp1252(bytes[it].toInt() and 0xFF) }.concatToString()
            else -> throw XmlException("an encoding this does not read")
        }
    }

    private fun utf8(bytes: ByteArray): String = try {
        bytes.decodeToString(throwOnInvalidSequence = true)
    } catch (e: CharacterCodingException) {
        throw XmlException("not valid UTF-8")
    }

    private fun utf16(bytes: ByteArray, from: Int, littleEndian: Boolean): String {
        if ((bytes.size - from) % 2 != 0) throw XmlException("not valid UTF-16")
        val n = (bytes.size - from) / 2
        return CharArray(n) {
            val a = bytes[from + it * 2].toInt() and 0xFF
            val c = bytes[from + it * 2 + 1].toInt() and 0xFF
            (if (littleEndian) (c shl 8) or a else (a shl 8) or c).toChar()
        }.concatToString()
    }

    /** Windows-1252 is Latin-1 but for 0x80–0x9F, where it keeps typographic marks. */
    private fun cp1252(b: Int): Char =
        if (b in 0x80..0x9F) CP1252_HIGH[b - 0x80] else b.toChar()

    private val CP1252_HIGH = charArrayOf(
        '€', '\u0081', '‚', 'ƒ', '„', '…', '†', '‡',
        'ˆ', '‰', 'Š', '‹', 'Œ', '\u008D', 'Ž', '\u008F',
        '\u0090', '‘', '’', '“', '”', '•', '–', '—',
        '˜', '™', 'š', '›', 'œ', '\u009D', 'ž', 'Ÿ',
    )
}
