// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.core.nav

import kotlin.test.Test
import kotlin.test.assertEquals

/**
 * How close behind a turn the next must come for a screen to show the two
 * together. The car's turn card reads this; a value that drifted from the
 * voice's near distances would show a "then" the voice never says, or the
 * other way round.
 */
class TurnCuesThenTest {

    @Test
    fun a_car_shows_the_turn_after_next_from_the_longest_near_distance() {
        assertEquals(300.0, TurnCues.thenWithinM("car"))
        assertEquals(300.0, TurnCues.thenWithinM("overland"))
    }

    @Test
    fun a_bike_and_a_walker_need_the_next_turn_closer_before_it_is_shown() {
        assertEquals(150.0, TurnCues.thenWithinM("cycling"))
        assertEquals(150.0, TurnCues.thenWithinM("mtb"))
        assertEquals(50.0, TurnCues.thenWithinM("hiking"))
    }
}
