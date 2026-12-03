// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.core.nav

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * A night map made from the day one, for a car screen after dark
 * (docs/android-auto-plan.md, "A night map").
 *
 * A car host asks for a dark map at night, and Google's review requires one
 * (MR-1): a white map in a dark cabin is glare, not a style choice. The
 * server builds one style, the day one; this derives the night one from it
 * on the phone, so it needs no server change and works offline from the
 * cached copy.
 *
 * Inverting every colour does not work. It would make the roads, white in
 * the day style, darker than the land around them, and night maps keep
 * roads lighter than the ground. So each paint property is mapped by what it
 * draws:
 *
 * - **Areas** (land, water, woods, the background, text halos): inverted and
 *   compressed into the dark end, so the cream land becomes near-black and
 *   woods and water stay a shade lighter than it.
 * - **Lines and points** (roads, rail, contours, POI dots): kept in order
 *   but darkened, so a white road is a mid grey over black land, and a
 *   casing stays darker or lighter than its fill as it was by day.
 * - **Text**: inverted, so dark labels read light on the dark ground.
 * - **Hillshade**: the shadows stay; the highlight sinks into the ground
 *   instead of glowing.
 *
 * Saturation is lowered throughout: bright colours at night pull the eye
 * off the road. A night style built on the server, by hand, would still be
 * better; this is the fallback that makes the car usable after dark today.
 */
object NightStyle {

    private val json = Json { ignoreUnknownKeys = true }

    private enum class Role { Area, Line, Text, Keep }

    /** The night version of [styleJson]; the input unchanged if it is not a style. */
    fun from(styleJson: String): String {
        val root = runCatching { json.parseToJsonElement(styleJson).jsonObject }.getOrNull() ?: return styleJson
        val layers = root["layers"] as? JsonArray ?: return styleJson
        val dark = JsonArray(layers.map { layer -> (layer as? JsonObject)?.let(::layer) ?: layer })
        return JsonObject(root + ("layers" to dark)).toString()
    }

    private fun layer(layer: JsonObject): JsonObject {
        val type = (layer["type"] as? JsonPrimitive)?.content
        val paint = layer["paint"] as? JsonObject
        val newPaint = buildMap {
            paint?.forEach { (key, value) ->
                put(key, roleOf(type, key)?.let { recolour(value, it) } ?: value)
            }
            if (type == "raster") {
                // Imagery cannot be recoloured; it can be dimmed.
                if (paint?.containsKey("raster-brightness-max") != true) put("raster-brightness-max", JsonPrimitive(RASTER_BRIGHTNESS))
                if (paint?.containsKey("raster-saturation") != true) put("raster-saturation", JsonPrimitive(RASTER_SATURATION))
            }
        }
        if (paint == null && newPaint.isEmpty()) return layer
        return JsonObject(layer + ("paint" to JsonObject(newPaint)))
    }

    private fun roleOf(type: String?, key: String): Role? = when {
        !key.endsWith("-color") -> null
        key == "hillshade-highlight-color" -> Role.Area
        key.startsWith("hillshade-") -> Role.Keep
        key == "text-color" -> Role.Text
        key == "text-halo-color" || key == "icon-halo-color" || key == "circle-stroke-color" -> Role.Area
        type == "background" || type == "fill" || type == "fill-extrusion" -> Role.Area
        else -> Role.Line
    }

    /** Every colour string in [value], however deep in an expression or a stops function. */
    private fun recolour(value: JsonElement, role: Role): JsonElement = when {
        role == Role.Keep -> value
        value is JsonPrimitive && value.isString -> parse(value.content)?.let { JsonPrimitive(night(it, role).css()) } ?: value
        value is JsonArray -> JsonArray(value.map { recolour(it, role) })
        value is JsonObject -> JsonObject(value.mapValues { recolour(it.value, role) })
        else -> value
    }

    private fun night(c: Rgba, role: Role): Rgba {
        val (h, s, l) = c.hsl()
        val (s2, l2) = when (role) {
            Role.Area -> s * AREA_SATURATION to AREA_FLOOR + (1 - l) * AREA_RANGE
            Role.Line -> s * LINE_SATURATION to LINE_FLOOR + l * LINE_RANGE
            Role.Text -> s * LINE_SATURATION to TEXT_TOP - l * TEXT_RANGE
            Role.Keep -> s to l
        }
        return Rgba.fromHsl(h, s2.coerceIn(0.0, 1.0), l2.coerceIn(0.0, 1.0), c.a)
    }

    // ── Colours ──────────────────────────────────────────────────────────────

    internal data class Rgba(val r: Int, val g: Int, val b: Int, val a: Double = 1.0) {
        fun css(): String =
            if (a >= 1.0) "#" + listOf(r, g, b).joinToString("") { it.toString(16).padStart(2, '0') }
            else "rgba($r,$g,$b,${(a * 1000).roundToInt() / 1000.0})"

        /** Hue in degrees, saturation and lightness 0–1. */
        fun hsl(): Triple<Double, Double, Double> {
            val rf = r / 255.0
            val gf = g / 255.0
            val bf = b / 255.0
            val hi = max(rf, max(gf, bf))
            val lo = min(rf, min(gf, bf))
            val l = (hi + lo) / 2
            if (hi == lo) return Triple(0.0, 0.0, l)
            val d = hi - lo
            val s = if (l > 0.5) d / (2 - hi - lo) else d / (hi + lo)
            val h = when (hi) {
                rf -> ((gf - bf) / d + (if (gf < bf) 6 else 0))
                gf -> ((bf - rf) / d + 2)
                else -> ((rf - gf) / d + 4)
            } * 60
            return Triple(h, s, l)
        }

        companion object {
            fun fromHsl(h: Double, s: Double, l: Double, a: Double): Rgba {
                val c = (1 - abs(2 * l - 1)) * s
                val hp = (h / 60) % 6
                val x = c * (1 - abs(hp % 2 - 1))
                val (r1, g1, b1) = when {
                    hp < 1 -> Triple(c, x, 0.0)
                    hp < 2 -> Triple(x, c, 0.0)
                    hp < 3 -> Triple(0.0, c, x)
                    hp < 4 -> Triple(0.0, x, c)
                    hp < 5 -> Triple(x, 0.0, c)
                    else -> Triple(c, 0.0, x)
                }
                val m = l - c / 2
                fun ch(v: Double) = ((v + m) * 255).roundToInt().coerceIn(0, 255)
                return Rgba(ch(r1), ch(g1), ch(b1), a)
            }
        }
    }

    /**
     * The colour forms a MapLibre style uses: `#rgb`, `#rrggbb`, `#rrggbbaa`,
     * `rgb()`, `rgba()`, `hsl()`, `hsla()` and the few names styles write.
     * Anything else (a match label such as "forest", a property name) is not
     * a colour and is left alone.
     */
    internal fun parse(s: String): Rgba? {
        val t = s.trim().lowercase()
        NAMED[t]?.let { return it }
        if (t.startsWith("#")) {
            val hex = t.drop(1)
            if (!hex.all { it in '0'..'9' || it in 'a'..'f' }) return null
            return when (hex.length) {
                3 -> Rgba(hex[0].digitToInt(16) * 17, hex[1].digitToInt(16) * 17, hex[2].digitToInt(16) * 17)
                6 -> Rgba(hex.substring(0, 2).toInt(16), hex.substring(2, 4).toInt(16), hex.substring(4, 6).toInt(16))
                8 -> Rgba(
                    hex.substring(0, 2).toInt(16), hex.substring(2, 4).toInt(16), hex.substring(4, 6).toInt(16),
                    hex.substring(6, 8).toInt(16) / 255.0,
                )
                else -> null
            }
        }
        val fn = Regex("""^(rgba?|hsla?)\(([^)]*)\)$""").find(t) ?: return null
        val parts = fn.groupValues[2].split(',').map { it.trim() }
        if (parts.size !in 3..4) return null
        val a = parts.getOrNull(3)?.toDoubleOrNull()?.coerceIn(0.0, 1.0) ?: if (parts.size == 4) return null else 1.0
        return if (fn.groupValues[1].startsWith("rgb")) {
            val ch = parts.take(3).map { it.removeSuffix("%").toDoubleOrNull() ?: return null }
            val pct = parts.take(3).map { it.endsWith("%") }
            val v = ch.mapIndexed { i, x -> (if (pct[i]) x * 2.55 else x).roundToInt().coerceIn(0, 255) }
            Rgba(v[0], v[1], v[2], a)
        } else {
            val h = parts[0].toDoubleOrNull() ?: return null
            val sat = parts[1].removeSuffix("%").toDoubleOrNull() ?: return null
            val l = parts[2].removeSuffix("%").toDoubleOrNull() ?: return null
            Rgba.fromHsl(((h % 360) + 360) % 360, (sat / 100).coerceIn(0.0, 1.0), (l / 100).coerceIn(0.0, 1.0), a)
        }
    }

    private val NAMED = mapOf(
        "white" to Rgba(255, 255, 255),
        "black" to Rgba(0, 0, 0),
        "gray" to Rgba(128, 128, 128),
        "grey" to Rgba(128, 128, 128),
        "transparent" to Rgba(0, 0, 0, 0.0),
    )

    // Areas run from near-black (the land) to a dark mid tone (woods, water).
    private const val AREA_FLOOR = 0.06
    private const val AREA_RANGE = 0.5
    private const val AREA_SATURATION = 0.55
    // Lines keep their order between a dark floor and a mid grey for white.
    private const val LINE_FLOOR = 0.18
    private const val LINE_RANGE = 0.34
    private const val LINE_SATURATION = 0.75
    // Dark text becomes light, but not white: white text at night glares too.
    private const val TEXT_TOP = 0.9
    private const val TEXT_RANGE = 0.55
    private const val RASTER_BRIGHTNESS = 0.45
    private const val RASTER_SATURATION = -0.4
}
