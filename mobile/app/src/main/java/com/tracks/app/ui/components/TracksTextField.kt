// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.components

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsFocusedAsState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.luminance
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import com.tracks.app.ui.theme.Tokens

/**
 * The app's text field: its name above it, and a soft tinted well to type in
 * — the web kit's `.field-label` over `.field`, drawn the phone's way.
 *
 * It replaced Material's OutlinedTextField where a screen is mostly fields
 * (onboarding, the server and music sign-ins, settings). A stack of outlined
 * boxes, each with its name shrinking into its border once used, was the
 * "default boxy look" those screens were criticised for; a tinted well with no
 * outline at rest and an accent ring while focused reads as one family with
 * the segmented choices and pill buttons around it.
 *
 * The name is drawn inside the field's own decoration, not beside it, so it
 * is part of the field's semantics node: a screen reader reads the field by
 * its name, and a test finds it by that name, exactly as with the floating
 * label it replaces. With [showLabel] false (a row above already names it)
 * the name is carried as a content description instead.
 *
 * The fill is the content colour at low alpha rather than a fixed surface, so
 * the well shows on a plain screen and inside a tinted settings card alike.
 */
@Composable
fun TracksTextField(
    value: String,
    onValueChange: (String) -> Unit,
    label: String,
    modifier: Modifier = Modifier,
    showLabel: Boolean = true,
    placeholder: String? = null,
    supporting: String? = null,
    isError: Boolean = false,
    /** [supporting] is good news (a server answered), drawn in the accent. */
    success: Boolean = false,
    enabled: Boolean = true,
    suffix: String? = null,
    singleLine: Boolean = true,
    minLines: Int = 1,
    keyboardOptions: KeyboardOptions = KeyboardOptions.Default,
    keyboardActions: KeyboardActions = KeyboardActions.Default,
    visualTransformation: VisualTransformation = VisualTransformation.None,
    trailing: (@Composable () -> Unit)? = null,
) {
    val interaction = remember { MutableInteractionSource() }
    val focused by interaction.collectIsFocusedAsState()
    val scheme = MaterialTheme.colorScheme
    val shape = RoundedCornerShape(Tokens.Radius.xl)
    val ring = when {
        isError -> scheme.error
        focused -> scheme.primary
        else -> null
    }
    // A dark surface needs more of the content colour for the well to show;
    // 6% of white on near-black is all but invisible.
    val dark = scheme.surface.luminance() < 0.5f
    val fill = scheme.onSurface.copy(alpha = (if (dark) 0.11f else 0.06f) * (if (enabled) 1f else 0.5f))
    val textStyle = MaterialTheme.typography.bodyLarge.copy(
        color = if (enabled) scheme.onSurface else scheme.onSurface.copy(alpha = 0.5f),
    )

    Column(modifier, verticalArrangement = Arrangement.spacedBy(Tokens.Space.s1)) {
        BasicTextField(
            value = value,
            onValueChange = onValueChange,
            enabled = enabled,
            singleLine = singleLine,
            minLines = minLines,
            textStyle = textStyle,
            cursorBrush = SolidColor(scheme.primary),
            keyboardOptions = keyboardOptions,
            keyboardActions = keyboardActions,
            visualTransformation = visualTransformation,
            interactionSource = interaction,
            modifier = Modifier
                .fillMaxWidth()
                .then(if (showLabel) Modifier else Modifier.semantics { contentDescription = label }),
            decorationBox = { inner ->
                Column(verticalArrangement = Arrangement.spacedBy(Tokens.Space.s1_5)) {
                    if (showLabel) {
                        Text(
                            label,
                            style = MaterialTheme.typography.titleSmall,
                            color = if (isError) scheme.error else scheme.onSurface,
                        )
                    }
                    Row(
                        Modifier
                            .fillMaxWidth()
                            .defaultMinSize(minHeight = 48.dp)
                            .background(fill, shape)
                            .then(if (ring != null) Modifier.border(1.5.dp, ring, shape) else Modifier)
                            .padding(start = Tokens.Space.s3_5, end = if (trailing != null) Tokens.Space.s1 else Tokens.Space.s3_5),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Box(Modifier.weight(1f).padding(vertical = Tokens.Space.s3)) {
                            if (value.isEmpty() && placeholder != null) {
                                Text(placeholder, style = textStyle, color = scheme.onSurfaceVariant.copy(alpha = 0.7f), maxLines = 1)
                            }
                            inner()
                        }
                        suffix?.let {
                            Text(it, style = MaterialTheme.typography.bodyMedium, color = scheme.onSurfaceVariant,
                                modifier = Modifier.padding(start = Tokens.Space.s2))
                        }
                        trailing?.invoke()
                    }
                }
            },
        )
        supporting?.let {
            Text(
                it,
                style = MaterialTheme.typography.bodySmall,
                color = when {
                    isError -> scheme.error
                    success -> scheme.primary
                    else -> scheme.onSurfaceVariant
                },
            )
        }
    }
}
