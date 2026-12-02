// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.dashboard

import android.app.Application
import android.graphics.Bitmap
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/**
 * The glow is drawn into buffers kept between redraws, and only the part a
 * draw wrote is cleared before the next and turned into the image. Get that
 * bookkeeping wrong and routes from an earlier view linger in a later one, or
 * the image lands off its routes.
 */
@RunWith(RobolectricTestRunner::class)
@Config(application = Application::class, sdk = [34])
@GraphicsMode(GraphicsMode.Mode.NATIVE)
class HeatmapGlowTest {

    // A view 400 × 800 px over a small square of Web Mercator, so a pixel is
    // a fixed slice of it and routes can be placed by pixel.
    private val x0 = 0.3
    private val y0 = 0.4
    private val unit = 1e-6
    private fun view(dx: Int = 0) = HeatmapGlow.View(
        x0 = x0 + dx * unit, x1 = x0 + (dx + 400) * unit,
        y0 = y0, y1 = y0 + 800 * unit,
        widthPx = 400f, heightPx = 800f, zoom = 14.0,
    )

    /** A route through view pixels, as the dashboard's GeoJSON carries it. */
    private fun route(vararg px: Pair<Int, Int>, color: String = "#FF660D") = """
        {"type":"Feature","properties":{"color":"$color","ink":"#EA480C"},
         "geometry":{"type":"LineString","coordinates":[${px.joinToString(",") { (x, y) ->
        "[${HeatmapGlow.lng(x0 + x * unit)},${HeatmapGlow.lat(y0 + y * unit)}]"
    }}]}}
    """
    private fun routes(vararg features: String) = """{"type":"FeatureCollection","features":[${features.joinToString(",")}]}"""

    private fun glow() = HeatmapGlow(CoroutineScope(Dispatchers.Unconfined), density = 2f, maxPixels = 1e7)

    private fun pixels(b: Bitmap) = IntArray(b.width * b.height).also { b.getPixels(it, 0, b.width, 0, 0, b.width, b.height) }

    @Test
    fun a_view_with_no_route_in_it_is_one_clear_pixel() = runBlocking {
        val g = glow()
        g.setRoutes(routes(route(5000 to 100, 5100 to 100)), dark = true, valueColoured = false)
        val frame = g.render(view())!!
        assertEquals(1, frame.bitmap.width)
        assertEquals(1, frame.bitmap.height)
        assertEquals(0, frame.bitmap.getPixel(0, 0))
    }

    @Test
    fun the_image_is_only_the_routes_and_sits_where_they_are() = runBlocking {
        val g = glow()
        g.setRoutes(routes(route(100 to 400, 300 to 400)), dark = true, valueColoured = false)
        val frame = g.render(view())!!
        // A horizontal route 200 px long, a few pixels either side of it:
        // much less than the 460 × 1040 the view and its margins make.
        assertTrue(frame.bitmap.width in 200..230)
        assertTrue(frame.bitmap.height in 3..30)
        // The route's ends and line are inside the quad...
        val q = frame.quad
        assertTrue(q.topLeft.longitude <= HeatmapGlow.lng(x0 + 100 * unit))
        assertTrue(q.topRight.longitude >= HeatmapGlow.lng(x0 + 300 * unit))
        assertTrue(q.topLeft.latitude > HeatmapGlow.lat(y0 + 400 * unit))
        assertTrue(q.bottomLeft.latitude < HeatmapGlow.lat(y0 + 400 * unit))
        // ...and drawn down the middle of the image.
        assertTrue(frame.bitmap.getPixel(frame.bitmap.width / 2, frame.bitmap.height / 2) ushr 24 > 0)
        assertEquals(0, frame.bitmap.getPixel(frame.bitmap.width / 2, 0) ushr 24)
    }

    @Test
    fun an_earlier_draw_leaves_nothing_in_the_next() = runBlocking {
        val green = "#22CC88"
        val busy = routes(
            route(0 to 0, 400 to 800, color = green),
            route(400 to 0, 0 to 800, color = green),
            route(0 to 600, 400 to 610, color = green),
        )
        val later = routes(route(150 to 200, 250 to 260, 300 to 200))
        for (valueColoured in listOf(false, true)) {
            val reused = glow()
            reused.setRoutes(busy, dark = true, valueColoured = valueColoured)
            reused.render(view())
            reused.setRoutes(later, dark = true, valueColoured = valueColoured)
            val second = reused.render(view(dx = 37))!!

            val fresh = glow()
            fresh.setRoutes(later, dark = true, valueColoured = valueColoured)
            val first = fresh.render(view(dx = 37))!!

            assertEquals(first.quad, second.quad)
            assertEquals(first.bitmap.width, second.bitmap.width)
            assertEquals(first.bitmap.height, second.bitmap.height)
            assertArrayEquals(pixels(first.bitmap), pixels(second.bitmap))
        }
    }
}
