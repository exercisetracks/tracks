// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.components

import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.WindowInsetsSides
import androidx.compose.foundation.layout.displayCutout
import androidx.compose.foundation.layout.only
import androidx.compose.foundation.layout.statusBarsIgnoringVisibility
import androidx.compose.foundation.layout.union
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.ui.Modifier
import androidx.compose.ui.composed

/**
 * Keeps whatever floats at the top of a screen below the status bar and the
 * front camera, including where the status bar is hidden.
 *
 * `WindowInsets.statusBars` is zero while the bar is hidden, which it is on
 * the map. Everything placed with it there rose to the very top edge, under
 * the pin-hole camera most phones cut into the screen. So this uses the
 * bar's height whether it shows or not, together with the camera cutout's
 * top. The cutout is what still counts on Android 9 and 10, where a hidden
 * bar's height reads as zero even ignoring visibility.
 */
@OptIn(ExperimentalLayoutApi::class)
fun Modifier.belowStatusBar(): Modifier = composed {
    windowInsetsPadding(
        WindowInsets.statusBarsIgnoringVisibility.union(WindowInsets.displayCutout.only(WindowInsetsSides.Top)),
    )
}
