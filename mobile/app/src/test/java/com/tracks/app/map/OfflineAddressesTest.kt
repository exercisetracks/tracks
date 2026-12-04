// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.map

import com.tracks.core.api.OfflineAddress
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Address search with no signal. The cases mirror the server's
 * (test_poi_smart_search.py TestAddresses): a house found online and not
 * offline, from the same words, would read as the phone being broken.
 */
class OfflineAddressesTest {

    private var nextId = 0L

    private fun house(number: String, street: String, lat: Double, lng: Double, city: String? = null) =
        OfflineAddresses.Tokenised(OfflineAddress(++nextId, number, street, city, lat, lng))

    private fun find(houses: List<OfflineAddresses.Tokenised>, query: String) =
        OfflineAddresses.find(houses, OfflineAddresses.splitAddress(query)!!, 40.0, -150.27, 10)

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
}
