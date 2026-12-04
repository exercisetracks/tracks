// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.map

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.graphics.Shader
import android.graphics.Typeface
import android.util.DisplayMetrics
import com.tracks.app.AppContainer
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject
import org.maplibre.android.maps.MapLibreMap

/**
 * The long-trail emblems the style asks for by name.
 *
 * The style's `osm_trails_route_icons` layer names an image per trail that no
 * sprite holds: `traillogo-<id>|<#color>|<ABBR>` for a famous trail,
 * `tlbadge|<#color>|<ABBR>` for any other (frontend trailLogos.js builds the
 * expression, the tiles carry the parts). MapLibre reports each as missing
 * once, and this draws it: a lettered shield in the trail's colour at once,
 * so a trail never waits on the network for its badge, then the trail's own
 * logo over it when the server has one. The web does the same
 * (trailBadge.js), and the shield here is drawn to match it.
 *
 * A phone without a server, or offline, keeps the shields.
 */
class TrailEmblems(private val container: AppContainer, private val scope: CoroutineScope) {
    private var manifest: Deferred<Set<String>>? = null
    private val logos = mutableMapOf<String, Bitmap?>()

    fun onMissing(map: MapLibreMap, id: String) {
        val curated = id.startsWith(PREFIX)
        if (!curated && !id.startsWith(BADGE_PREFIX)) return
        val style = map.style ?: return
        val parts = id.split('|')
        val color = parseColor(parts.getOrNull(1))
        // Synchronously: MapLibre draws the symbol on this frame only if the
        // image exists when the callback returns.
        style.addImage(id, shield(parts.getOrNull(2).orEmpty(), color))
        if (!curated) return
        val slug = parts[0].removePrefix(PREFIX)
        if (!SLUG.matches(slug)) return
        scope.launch {
            val logo = logo(slug) ?: return@launch
            // The style may have been replaced while the logo loaded (a
            // region finished downloading); the new one asks again.
            map.style?.takeIf { it === style && it.isFullyLoaded }?.addImage(id, logo)
        }
    }

    private suspend fun logo(slug: String): Bitmap? {
        if (slug in logos) return logos[slug]
        val ids = (manifest ?: scope.async(Dispatchers.IO) {
            runCatching {
                val arr = JSONObject(container.client().trailLogoManifest()).getJSONArray("ids")
                (0 until arr.length()).map { arr.getString(it) }.toSet()
            }.getOrDefault(emptySet())
        }.also { manifest = it }).await()
        val bmp = if (slug !in ids) null else withContext(Dispatchers.IO) {
            runCatching {
                val bytes = container.client().trailLogo(slug)
                BitmapFactory.decodeByteArray(bytes, 0, bytes.size)?.also { it.density = DENSITY }
            }.getOrNull()
        }
        logos[slug] = bmp
        return bmp
    }

    companion object {
        const val PREFIX = "traillogo-"
        const val BADGE_PREFIX = "tlbadge|"
        private val SLUG = Regex("[a-z0-9][a-z0-9-]{0,40}")
        private const val PX = 96
        // 96 px drawn at three pixels per point, as the web adds them
        // (pixelRatio 3): MapLibre reads the ratio from the bitmap's density.
        private const val DENSITY = DisplayMetrics.DENSITY_XXHIGH

        fun parseColor(hex: String?): Int =
            runCatching { android.graphics.Color.parseColor(hex) }.getOrDefault(0xFF3F7A3F.toInt())

        private fun shade(color: Int, amt: Float): Int {
            val t = if (amt < 0) 0 else 255
            val p = kotlin.math.abs(amt)
            fun ch(c: Int) = ((t - c) * p + c).toInt()
            return android.graphics.Color.rgb(
                ch(android.graphics.Color.red(color)), ch(android.graphics.Color.green(color)),
                ch(android.graphics.Color.blue(color)),
            )
        }

        private fun shieldPath(x: Float, y: Float, w: Float, h: Float) = Path().apply {
            val r = w * 0.22f
            val cx = x + w / 2
            moveTo(x + r, y)
            lineTo(x + w - r, y)
            arcTo(RectF(x + w - 2 * r, y, x + w, y + 2 * r), -90f, 90f)
            lineTo(x + w, y + h * 0.58f)
            quadTo(x + w, y + h * 0.82f, cx, y + h)
            quadTo(x, y + h * 0.82f, x, y + h * 0.58f)
            lineTo(x, y + r)
            arcTo(RectF(x, y, x + 2 * r, y + 2 * r), 180f, 90f)
            close()
        }

        /** The web's badge (trailBadge.js `_badge`), drawn the same way. */
        fun shield(abbr: String, color: Int): Bitmap {
            val bmp = Bitmap.createBitmap(PX, PX, Bitmap.Config.ARGB_8888)
            val c = Canvas(bmp)
            val pad = 7f
            val path = shieldPath(pad, pad, PX - 2 * pad, PX - 2 * pad - 2)
            val fill = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                shader = LinearGradient(
                    0f, pad, 0f, PX - pad,
                    intArrayOf(shade(color, 0.28f), color, shade(color, -0.22f)),
                    floatArrayOf(0f, 0.55f, 1f), Shader.TileMode.CLAMP,
                )
                setShadowLayer(5f, 0f, 2f, 0x59000000)
            }
            c.drawPath(path, fill)
            c.drawPath(path, Paint(Paint.ANTI_ALIAS_FLAG).apply {
                style = Paint.Style.STROKE; strokeWidth = 6f; this.color = 0xFFFFFFFF.toInt()
            })
            c.drawPath(path, Paint(Paint.ANTI_ALIAS_FLAG).apply {
                style = Paint.Style.STROKE; strokeWidth = 1.5f; this.color = 0x40000000
            })
            val cy = PX / 2f - 3
            val ink = Paint(Paint.ANTI_ALIAS_FLAG).apply { this.color = 0xFFFFFFFF.toInt() }
            if (abbr.isNotEmpty()) {
                ink.textAlign = Paint.Align.CENTER
                ink.typeface = Typeface.create(Typeface.SANS_SERIF, Typeface.BOLD)
                ink.textSize = when { abbr.length >= 4 -> 24f; abbr.length == 3 -> 30f; else -> 38f }
                ink.setShadowLayer(3f, 0f, 0f, 0x73000000)
                c.drawText(abbr, PX / 2f, cy - (ink.descent() + ink.ascent()) / 2, ink)
            } else {
                c.drawRect(PX / 2f - 7, cy - 20, PX / 2f + 7, cy + 20, ink)
            }
            bmp.density = DENSITY
            return bmp
        }
    }
}
