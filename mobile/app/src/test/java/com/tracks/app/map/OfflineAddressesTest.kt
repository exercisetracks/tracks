// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.map

import com.tracks.core.api.OfflineAddress
import com.tracks.core.api.OfflineCorner
import com.tracks.core.api.OfflineRange
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Address search with no signal. The cases mirror the server's
 * (test_poi_smart_search.py TestAddresses and TestCensusRanges), down to the
 * points they place: a house found online and not offline, or somewhere
 * else, from the same words, would read as the phone being broken.
 */
class OfflineAddressesTest {

    private var nextId = 0L

    private fun house(number: String, street: String, lat: Double, lng: Double, city: String? = null) =
        OfflineAddresses.Tokenised(OfflineAddress(++nextId, number, street, city, lat, lng))

    private fun find(
        houses: List<OfflineAddresses.Tokenised>,
        query: String,
        blocks: OfflineAddresses.Blocks = OfflineAddresses.NO_BLOCKS,
    ) = OfflineAddresses.find(houses, blocks, OfflineAddresses.splitAddress(query)!!, 40.0, -150.27, 10)

    private fun corner(lat: Double, lng: Double, vararg names: String) =
        OfflineCorners.Tokenised(OfflineCorner(++nextId, lat, lng, names.toList()))

    private fun street(
        houses: List<OfflineAddresses.Tokenised>,
        corners: List<OfflineCorners.Tokenised>,
        query: String,
        blocks: OfflineAddresses.Blocks = OfflineAddresses.NO_BLOCKS,
    ) = OfflineAddresses.street(houses, corners, blocks, OfflineAddresses.splitAddress(query)!!, 40.0, -150.27, 10)

    /** A Census block along [line] ((lng, lat) points), with its middle worked out as the server does. */
    private fun block(
        street: String,
        line: List<Pair<Double, Double>>,
        left: Triple<Int, Int, String>? = null,
        right: Triple<Int, Int, String>? = null,
    ): OfflineRange {
        val (lng, lat) = OfflineAddresses.along(line, 0.5)
        return OfflineRange(++nextId, street, encode(line), lat, lng,
            left?.first, left?.second, left?.third, right?.first, right?.second, right?.third)
    }

    /** Blocks read as the store reads them: by their street's words, then by range on either side. */
    private fun blocks(vararg blocks: OfflineRange) = OfflineAddresses.Blocks { words, exactly, value, _, _, limit ->
        blocks.filter { b ->
            val named = OfflineCorners.words(b.street)
            (if (exactly) named == words else named.containsAll(words)) && (value == null || holds(b, value))
        }.take(limit)
    }

    private fun holds(b: OfflineRange, value: Int) = listOf(b.leftFrom to b.leftTo, b.rightFrom to b.rightTo)
        .any { (first, last) -> first != null && last != null && value in minOf(first, last)..maxOf(first, last) }

    /** (lng, lat) points as an encoded polyline, as the server's `encode_line` writes one. */
    private fun encode(points: List<Pair<Double, Double>>): String {
        val out = StringBuilder()
        var lastLat = 0L
        var lastLng = 0L
        for ((lng, lat) in points) {
            val iLat = Math.round(lat * 1e5)
            val iLng = Math.round(lng * 1e5)
            for (delta in listOf(iLat - lastLat, iLng - lastLng)) {
                var value = if (delta < 0) (delta shl 1).inv() else delta shl 1
                while (value >= 0x20) {
                    out.append(((0x20L or (value and 0x1FL)) + 63).toInt().toChar())
                    value = value shr 5
                }
                out.append((value + 63).toInt().toChar())
            }
            lastLat = iLat
            lastLng = iLng
        }
        return out.toString()
    }

    // A block running 222 m north along longitude -150.27, as the server's.
    private val juniper = listOf(-150.27 to 40.020, -150.27 to 40.022)

    @Test
    fun `an address is split into number, street and town`() {
        assertEquals(OfflineAddresses.Query("123", "Maple St", "Springfield, OR 97477"),
            OfflineAddresses.splitAddress("123 Maple St, Springfield, OR 97477"))
        assertEquals(OfflineAddresses.Query("40", "Cedar Ave", null), OfflineAddresses.splitAddress("40 Cedar Ave Apt 3B"))
        assertNull(OfflineAddresses.splitAddress("Maple Street"))
    }

    @Test
    fun `a mapped house is found by its number and street`() {
        val houses = listOf(house("123", "Maple Street", 40.02, -150.27, "Fairview"), house("125", "Maple Street", 40.0201, -150.2702))
        val hits = find(houses, "123 Maple St")
        assertEquals(listOf("123 Maple Street, Fairview"), hits.map { it.label })
        assertEquals(false, hits[0].approximate)
    }

    @Test
    fun `a number nobody mapped is estimated between its neighbours on the same side`() {
        val houses = listOf(
            house("100", "Maple Street", 40.000, -150.27),
            house("120", "Maple Street", 40.002, -150.27),
            house("115", "Maple Street", 40.0015, -150.2705),
        )
        val hits = find(houses, "110 Maple Street")
        assertEquals(1, hits.size)
        assertTrue(hits[0].approximate)
        assertEquals("≈ 110 Maple Street", hits[0].label)
        assertEquals(40.001, hits[0].lat, 1e-9)
        assertEquals(-150.27, hits[0].lng, 1e-9)
    }

    @Test
    fun `the town picks the street, with or without a comma`() {
        val houses = listOf(house("12", "Main Street", 40.02, -150.27, "Fairview"), house("12", "Main Street", 41.0, -151.0, "Ashby"))
        assertEquals("12 Main Street, Ashby", find(houses, "12 Main St, Ashby").first().label)
        assertEquals("12 Main Street, Ashby", find(houses, "12 Main Street Ashby").first().label)
    }

    @Test
    fun `a name that starts with a number finds no house`() {
        assertTrue(find(listOf(house("12", "Main Street", 40.02, -150.27)), "7 Eleven").isEmpty())
    }
    @Test
    fun `an abbreviated directional finds the spelled-out street`() {
        val houses = listOf(
            house("1234", "North Juniper Street", 40.02, -150.27, "Fairview"),
            house("1234", "South Juniper Street", 40.03, -150.27, "Fairview"),
            house("88", "NE Harbor Way", 40.02, -150.27, "Fairview"),
        )
        for (q in listOf("1234 N Juniper St", "1234 n juniper st, Fairview", "1234 N Juniper St Fairview")) {
            assertEquals(q, listOf("1234 North Juniper Street, Fairview"), find(houses, q).map { it.label })
        }
        assertEquals(listOf("88 NE Harbor Way, Fairview"), find(houses, "88 Northeast Harbor Way").map { it.label })
    }

    @Test
    fun `a directional the map left off finds only a street of exactly the other words`() {
        assertEquals(listOf("300 Harbor Boulevard, Fairview"),
            find(listOf(house("300", "Harbor Boulevard", 40.02, -150.27, "Fairview")), "300 N Harbor Blvd").map { it.label })
        val others = listOf(
            house("300", "South Harbor Boulevard", 40.02, -150.27, "Fairview"),
            house("300", "Old Harbor Boulevard", 40.03, -150.27, "Fairview"),
            house("300", "North Cedar Street", 40.02, -150.27, "Ashby"),
        )
        assertTrue(find(others, "300 N Harbor Blvd").isEmpty())
        assertTrue(find(others, "300 N Zzpark Blvd Fairview").isEmpty())
    }

    @Test
    fun `no estimate on the street in another named town or of another type`() {
        val ashby = listOf(house("100", "Harbor Boulevard", 41.000, -151.0, "Ashby"), house("120", "Harbor Boulevard", 41.002, -151.0, "Ashby"))
        assertTrue(find(ashby, "110 Harbor Blvd, Fairview").isEmpty())
        assertTrue(find(ashby, "110 Harbor Blvd, Ashby")[0].label.startsWith("≈ 110 Harbor Boulevard, Ashby"))
        val lane = listOf(house("100", "Harbor Lane", 40.000, -150.27), house("120", "Harbor Lane", 40.002, -150.27))
        assertTrue(find(lane, "110 Harbor Blvd").isEmpty())
        assertEquals(listOf("120 Harbor Lane"), find(lane, "120 Harbor Blvd").map { it.label })
    }

    @Test
    fun `a number past every mapped house finds the street`() {
        val houses = listOf(house("100", "Maple Street", 40.000, -150.27, "Fairview"), house("102", "Maple Street", 40.0002, -150.27, "Fairview"))
        assertTrue(find(houses, "9000 Maple St").isEmpty())
        val hits = street(houses, emptyList(), "9000 Maple St")
        assertEquals(listOf("Maple Street"), hits.map { it.label })
        assertEquals("9000", hits[0].missing)
    }

    @Test
    fun `a street with no houses is found by its corners`() {
        val hits = street(emptyList(), listOf(corner(40.03, -150.26, "North Park Boulevard", "Elm Street")), "3211 N Park Blvd")
        assertEquals(listOf("North Park Boulevard"), hits.map { it.label })
        assertEquals(40.03, hits[0].lat, 1e-9)
    }

    @Test
    fun `only the street of those words is offered`() {
        assertTrue(street(emptyList(), listOf(corner(40.03, -150.26, "Maple Grove Road", "Elm Street")), "12 Maple").isEmpty())
    }

    @Test
    fun `one street is offered once per stretch`() {
        val corners = (0 until 5).map { corner(40.0 + it * 0.001, -150.27, "Cedar Avenue", "${it + 1}th Street") } +
            corner(40.5, -150.9, "Cedar Avenue", "Elm Street")
        val hits = street(emptyList(), corners, "77 Cedar Ave")
        assertEquals(listOf(40.0 to -150.27, 40.5 to -150.9), hits.map { it.lat to it.lng })
    }

    @Test
    fun `a block of flats is one address`() {
        val houses = listOf(
            house("40", "Cedar Avenue", 40.02, -150.27, "Fairview"),
            house("40", "Cedar Avenue", 40.0202, -150.2701, "Fairview"),
            house("40", "Cedar Avenue", 40.0201, -150.2703, "Fairview"),
            house("40", "Cedar Avenue", 40.09, -150.20, "Ashby"),
        )
        assertEquals(listOf("40 Cedar Avenue, Ashby", "40 Cedar Avenue, Fairview"),
            find(houses, "40 Cedar Ave").map { it.label }.sorted())
    }

    @Test
    fun `a number nobody mapped is placed along the block whose range holds it`() {
        val hits = find(emptyList(), "150 Juniper Lane",
            blocks(block("Juniper Ln", juniper, left = Triple(101, 199, "O"), right = Triple(100, 198, "E"))))
        assertEquals(listOf("≈ 150 Juniper Ln"), hits.map { it.label })
        assertTrue(hits[0].approximate)
        assertEquals(40.02102, hits[0].lat, 1e-9)
        assertEquals(-150.27, hits[0].lng, 1e-9)
    }

    @Test
    fun `each number is placed by its own side's range, whichever way it runs`() {
        val b = blocks(block("Juniper Ln", juniper, left = Triple(101, 199, "O"), right = Triple(198, 100, "E")))
        assertEquals(40.021796, find(emptyList(), "110 Juniper Ln", b)[0].lat, 1e-9)
        assertEquals(40.020204, find(emptyList(), "111 Juniper Ln", b)[0].lat, 1e-9)
    }

    @Test
    fun `a side numbered odd holds no even number`() {
        assertTrue(find(emptyList(), "150 Juniper Ln", blocks(block("Juniper Ln", juniper, left = Triple(101, 199, "O")))).isEmpty())
    }

    @Test
    fun `a mapped house is shown rather than its block`() {
        val hits = find(listOf(house("150", "Juniper Lane", 40.0211, -150.2702, "Fairview")), "150 Juniper Ln",
            blocks(block("Juniper Ln", juniper, right = Triple(100, 198, "E"))))
        assertEquals(listOf("150 Juniper Lane, Fairview"), hits.map { it.label })
    }

    @Test
    fun `an estimate between houses beats the block, close together or far apart`() {
        // 222 m apart, a town block; 2.5 km apart, a rural road.
        for ((north, number, expected) in listOf(Triple(40.002, "110", 40.001), Triple(40.0225, "1000", 40.010658))) {
            val houses = listOf(
                house("100", "Maple Street", 40.000, -150.27),
                house(if (number == "110") "120" else "2000", "Maple Street", north, -150.27),
            )
            val b = blocks(
                block("Maple St", listOf(-150.27 to 40.001, -150.27 to 40.0012), right = Triple(100, 198, "E")),
                block("Maple St", listOf(-150.27 to 40.011, -150.27 to 40.012), right = Triple(1000, 1098, "E")),
            )
            val hits = find(houses, "$number Maple St", b)
            assertEquals(number, listOf("≈ $number Maple Street"), hits.map { it.label })
            assertEquals(number, expected, hits[0].lat, 1e-6)
        }
    }

    @Test
    fun `the block places a number its houses do not reach`() {
        val houses = listOf(house("100", "Maple Street", 40.000, -150.27), house("120", "Maple Street", 40.002, -150.27))
        val hits = find(houses, "1050 Maple St",
            blocks(block("Maple St", listOf(-150.27 to 40.011, -150.27 to 40.012), right = Triple(1000, 1098, "E"))))
        assertEquals(listOf("≈ 1050 Maple St"), hits.map { it.label })
        assertEquals(40.01151, hits[0].lat, 1e-9)
    }

    @Test
    fun `a house placed near the map comes before one mapped far away`() {
        val hits = find(listOf(house("12", "Main Street", 41.0, -151.0, "Ashby")), "12 Main St",
            blocks(block("Main St", listOf(-150.25 to 40.025, -150.25 to 40.026), right = Triple(10, 98, "E"))))
        assertEquals(listOf("≈ 12 Main St", "12 Main Street, Ashby"), hits.map { it.label })
    }

    @Test
    fun `the census spellings are found by the words people type`() {
        val b = blocks(
            block("Juniper Holw", juniper, right = Triple(100, 198, "E")),
            block("Co Rd 30", listOf(-150.26 to 40.03, -150.26 to 40.032), left = Triple(3800, 3898, "E")),
        )
        val houses = listOf(house("12", "Mount Vernon Avenue", 40.02, -150.27))
        for ((q, found) in listOf(
            "150 Juniper Hollow" to "≈ 150 Juniper Holw",
            "3810 County Road 30" to "≈ 3810 Co Rd 30",
            "12 Mt Vernon Ave" to "12 Mount Vernon Avenue",
        )) {
            assertEquals(q, listOf(found), find(houses, q, b).map { it.label })
        }
    }

    @Test
    fun `a block whose line is damaged is passed over`() {
        val damaged = block("Juniper Ln", juniper, right = Triple(100, 198, "E")).copy(line = "~")
        assertTrue(find(emptyList(), "150 Juniper Ln", blocks(damaged)).isEmpty())
    }

    @Test
    fun `a number outside every range finds the street by its blocks`() {
        val b = blocks(block("Alder Ct", listOf(-150.26 to 40.03, -150.262 to 40.03), left = Triple(1, 49, "O")))
        assertTrue(find(emptyList(), "9000 Alder Ct", b).isEmpty())
        val hits = street(emptyList(), emptyList(), "9000 Alder Ct", b)
        assertEquals(listOf("Alder Ct"), hits.map { it.label })
        assertEquals("9000", hits[0].missing)
        assertEquals(40.03, hits[0].lat, 1e-9)
        assertEquals(-150.261, hits[0].lng, 1e-9)
    }

    @Test
    fun `one street spelt two ways is offered once`() {
        val b = blocks(block("Alder Ct", listOf(-150.26 to 40.03, -150.262 to 40.03), left = Triple(1, 49, "O")))
        val hits = street(emptyList(), listOf(corner(40.0302, -150.2612, "Alder Court", "Elm Street")), "9000 Alder Ct", b)
        assertEquals(1, hits.size)
    }

    @Test
    fun `an encoded line is read as the server writes it`() {
        // The format's own published example.
        assertEquals(listOf(-120.2 to 38.5, -120.95 to 40.7, -126.453 to 43.252),
            OfflineAddresses.decodeLine("_p~iF~ps|U_ulLnnqC_mqNvxq`@"))
        assertNull("cut short", OfflineAddresses.decodeLine("_p~iF~ps|U_ulL"))
        assertNull("not the format", OfflineAddresses.decodeLine(" "))
    }

    @Test
    fun `no street in another named town or of another type`() {
        val ashby = listOf(house("100", "Harbor Boulevard", 41.000, -151.0, "Ashby"))
        assertTrue(street(ashby, emptyList(), "9000 Harbor Blvd, Fairview").isEmpty())
        assertEquals(listOf("Harbor Boulevard"), street(ashby, emptyList(), "9000 Harbor Blvd, Ashby").map { it.label })
        assertTrue(street(listOf(house("100", "Harbor Lane", 40.000, -150.27)), emptyList(), "9000 Harbor Blvd").isEmpty())
    }
}
