// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package nodomain.freeyourgadget.gadgetbridge.service.devices.garmin

import android.bluetooth.BluetoothGatt
import kotlin.test.Test
import kotlin.test.assertEquals

/**
 * The watch link is up all day, and it moves files for minutes of it. What it
 * does between transfers is most of what it costs in battery.
 */
class ConnectionPriorityTest {

    @Test
    fun `a transfer gets the fast link`() {
        assertEquals(BluetoothGatt.CONNECTION_PRIORITY_HIGH, GarminSupport.connectionPriority(true, true))
        assertEquals(BluetoothGatt.CONNECTION_PRIORITY_HIGH, GarminSupport.connectionPriority(true, false))
    }

    /** It went back to balanced, about three times the low-power rate, for the
     *  rest of the connection after its first sync. */
    @Test
    fun `an idle link goes back to low power, as it opened`() {
        assertEquals(BluetoothGatt.CONNECTION_PRIORITY_LOW_POWER, GarminSupport.connectionPriority(false, true))
    }

    @Test
    fun `a device with low power turned off idles balanced`() {
        assertEquals(BluetoothGatt.CONNECTION_PRIORITY_BALANCED, GarminSupport.connectionPriority(false, false))
    }
}
