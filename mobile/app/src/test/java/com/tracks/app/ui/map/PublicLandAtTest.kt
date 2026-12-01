// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.map

import java.io.File
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class PublicLandAtTest {
    private val forest = LandPiece("Example National Forest", "National Forest", "USFS", 5)
    private val wilderness = LandPiece("Example Wilderness", "Wilderness Area", "USFS", 7)
    private val owned = LandPiece(null, "BLM public land", "BLM", 4)

    /** The sheet showed only a type: an unnamed piece under the tap came first. */
    @Test
    fun `a tap in a forest names the forest`() {
        assertEquals(listOf(forest), publicLandAt(listOf(owned, forest)))
    }

    /** Inside a wilderness the forest around it is still named, after it. */
    @Test
    fun `the wilderness comes first and the forest around it after`() {
        assertEquals(
            listOf("Example Wilderness", "Example National Forest"),
            publicLandAt(listOf(forest, wilderness, forest.copy())).map { it.name },
        )
    }

    /** Land known only by its owner still gives its type. */
    @Test
    fun `land with no name still gives its type`() {
        assertEquals(listOf(owned), publicLandAt(listOf(owned)))
    }

    /** A renamed fill layer would leave every tap with no land at all. */
    @Test
    fun `the fill a tap reads is in the style`() {
        var dir: File? = File("").absoluteFile
        while (dir != null && !File(dir, STYLE).exists()) dir = dir.parentFile
        val ids = Json.parseToJsonElement(File(dir!!, STYLE).readText()).jsonObject
            .getValue("layers").jsonArray.map { it.jsonObject.getValue("id").jsonPrimitive.content }
        assertTrue(PUBLIC_LAND_FILLS.all { it in ids })
    }

    private companion object {
        const val STYLE = "backend/app/static/map_style.json"
    }
}
