// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package nodomain.freeyourgadget.gadgetbridge.service.devices.garmin

import com.google.protobuf.CodedInputStream
import com.google.protobuf.WireFormat
import kotlin.test.Test
import kotlin.test.assertContentEquals
import kotlin.test.assertEquals
import kotlin.test.assertTrue
import nodomain.freeyourgadget.gadgetbridge.proto.garmin.GdiInstalledAppsService.InstalledAppsService.AppType

/**
 * Deleting a Connect IQ app from the phone (Settings › Music › Watch apps).
 *
 * With Gadgetbridge 0.95.1's proto the request required a `nativeAppId` that
 * nothing set, so building it threw "Message was missing required fields"
 * and the phone showed that instead of deleting. Found trying to remove
 * Tracks Music from a fenix 6X Pro.
 */
class AppDeleteRequestTest {

    /** A store id as the watch lists one: 16 bytes, made up here. */
    private val storeId = ByteArray(16) { (0xA0 + it).toByte() }

    @Test
    fun `a delete request builds from what the app list gives`() {
        val request = GarminSupport.deleteAppRequest(storeId, AppType.AUDIO_CONTENT_PROVIDER)
        assertTrue(request.isInitialized)
    }

    /**
     * The layout upstream Gadgetbridge corrected to after 0.95.1: the store id
     * first, as bytes, then the type. Sent with the number first, the watch
     * would read a varint where it expects the id.
     */
    @Test
    fun `the store id goes in field one and the type in field two`() {
        val bytes = GarminSupport.deleteAppRequest(storeId, AppType.AUDIO_CONTENT_PROVIDER)
            .installedAppsService.deleteAppRequest.toByteArray()
        val input = CodedInputStream.newInstance(bytes)

        val first = input.readTag()
        assertEquals(1, WireFormat.getTagFieldNumber(first))
        assertEquals(WireFormat.WIRETYPE_LENGTH_DELIMITED, WireFormat.getTagWireType(first))
        assertContentEquals(storeId, input.readByteArray())

        val second = input.readTag()
        assertEquals(2, WireFormat.getTagFieldNumber(second))
        assertEquals(AppType.AUDIO_CONTENT_PROVIDER.number, input.readEnum())

        assertTrue(input.isAtEnd, "nothing else on the wire")
    }
}
