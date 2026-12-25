// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.screens

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.expandVertically
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.shrinkVertically
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import com.tracks.app.ui.components.PasswordField
import com.tracks.app.ui.components.PrimaryButton
import com.tracks.app.ui.components.TracksTextField
import com.tracks.app.ui.theme.Tokens

/**
 * Connecting to a Tracks server, the way most self-hosted apps do it: one
 * address field, and once a server answers there the username and password
 * appear beneath it.
 *
 * Shared by onboarding and Settings' "Connect server", so the two cannot
 * drift. It replaced separate Save / Check / Connect buttons and a sign-in
 * form shown before anything was known to be listening: credentials typed for
 * a server that turned out to be unreachable were the commonest dead end.
 * Sign-in stays hidden until the server is reached, and editing the address
 * hides it again until the new one is.
 *
 * The address is checked when Continue (or the keyboard's Go) is pressed, not
 * as it is typed: a check stores the address and runs the whole discovery
 * (MainViewModel.setServerUrl), and a half-typed host would flash "could not
 * reach" at someone who has not finished typing.
 *
 * [connectedTo] is the reached server's description, or null; [message] is
 * the last result to show (an error when not busy and not connected).
 */
@Composable
internal fun ServerConnectForm(
    serverUrl: String,
    busy: Boolean,
    scan: String?,
    connectedTo: String?,
    message: String?,
    onConnect: (String) -> Unit,
    onSearch: () -> Unit,
    onLogin: (String, String) -> Unit,
) {
    var draft by remember(serverUrl) { mutableStateOf(serverUrl) }
    var username by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    // Reached, and still the address in the field.
    val connected = connectedTo != null && draft.trim() == serverUrl.trim()
    // The check's own success line is still the message once connected; only
    // what sign-in says after it (a wrong password) is worth showing there.
    val atConnect = remember(connectedTo) { message }

    Column(verticalArrangement = Arrangement.spacedBy(Tokens.Space.s4)) {
        ServerAddressField(
            value = draft,
            onValueChange = { draft = it },
            placeholder = "https://tracks.example.com",
            // The app finds the API itself, at the address or behind /api
            // (MainViewModel.checkServer), so any address the browser uses works.
            hint = "The address you use in a browser.",
            checking = busy && !connected,
            found = if (connected) "Connected to $connectedTo" else null,
            error = message.takeIf { !busy && !connected && connectedTo == null },
            scan = scan,
            enabled = !busy,
            onSubmit = { onConnect(draft.trim()) },
            onSearch = onSearch,
        )
        SignInFields(
            visible = connected,
            username = username,
            onUsername = { username = it },
            password = password,
            onPassword = { password = it },
            note = "Sign in once — this phone is enrolled, so it keeps syncing for weeks " +
                "without asking again, even with no signal.",
            action = if (busy) "Signing in…" else "Sign in",
            busy = busy,
            error = message.takeIf { connected && !busy && it != atConnect },
            onSubmit = { onLogin(username.trim(), password) },
        )
    }
}

/**
 * The address half of a server sign-in — Tracks' or the music server's: the
 * field, Continue while the address has not answered, and the network search.
 *
 * The search is a quiet link under the field rather than the big button it
 * was above it: it is the fallback for a server whose address nobody knows,
 * and as the first thing on the screen it read as the thing to do. It fills
 * the field on success, so a found server is still reviewed, not adopted.
 *
 * [found] is the success line once the address answered (Continue is then
 * hidden); [error] says why it did not.
 */
@Composable
internal fun ServerAddressField(
    value: String,
    onValueChange: (String) -> Unit,
    placeholder: String,
    hint: String,
    checking: Boolean,
    found: String?,
    error: String?,
    scan: String?,
    enabled: Boolean,
    onSubmit: () -> Unit,
    onSearch: () -> Unit,
    label: String = "Server address",
) {
    Column(verticalArrangement = Arrangement.spacedBy(Tokens.Space.s3)) {
        TracksTextField(
            value = value,
            onValueChange = onValueChange,
            label = label,
            placeholder = placeholder,
            supporting = error ?: found ?: hint,
            isError = error != null,
            success = error == null && found != null,
            enabled = enabled,
            keyboardOptions = KeyboardOptions(
                keyboardType = KeyboardType.Uri,
                autoCorrectEnabled = false,
                imeAction = ImeAction.Go,
            ),
            keyboardActions = KeyboardActions(onGo = { if (value.isNotBlank() && found == null) onSubmit() }),
            trailing = when {
                checking -> ({
                    CircularProgressIndicator(Modifier.padding(end = Tokens.Space.s2_5).size(18.dp), strokeWidth = 2.dp)
                })
                found != null -> ({
                    Text("✓", color = MaterialTheme.colorScheme.primary, style = MaterialTheme.typography.titleMedium,
                        modifier = Modifier.padding(end = Tokens.Space.s2_5))
                })
                else -> null
            },
            modifier = Modifier.fillMaxWidth(),
        )
        // Continue and the search under it as one tight group: the link's
        // touch target already pads it.
        if (found == null) Column {
            PrimaryButton(
                if (checking) "Looking…" else "Continue",
                onClick = onSubmit,
                modifier = Modifier.fillMaxWidth(),
                enabled = enabled && value.isNotBlank(),
            )
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    scan ?: "Don't know the address?",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.weight(1f),
                )
                TextButton(onClick = onSearch, enabled = enabled) {
                    Text(if (scan != null) "Stop searching" else "Search my network")
                }
            }
        }
    }
}

/**
 * The sign-in half, which slides in under the address once a server has
 * answered there and away again when the address is edited.
 */
@Composable
internal fun SignInFields(
    visible: Boolean,
    username: String,
    onUsername: (String) -> Unit,
    password: String,
    onPassword: (String) -> Unit,
    note: String?,
    action: String,
    busy: Boolean,
    error: String?,
    onSubmit: () -> Unit,
) {
    val ready = !busy && username.isNotBlank() && password.isNotBlank()
    AnimatedVisibility(visible, enter = fadeIn() + expandVertically(), exit = fadeOut() + shrinkVertically()) {
        // Typing goes on where it is needed next, as in any sign-in that
        // grows: the address is done once its login appears.
        val userFocus = remember { FocusRequester() }
        LaunchedEffect(Unit) { runCatching { userFocus.requestFocus() } }
        Column(verticalArrangement = Arrangement.spacedBy(Tokens.Space.s3)) {
            note?.let {
                Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            TracksTextField(
                value = username,
                onValueChange = onUsername,
                label = "Username",
                enabled = !busy,
                keyboardOptions = KeyboardOptions(autoCorrectEnabled = false, imeAction = ImeAction.Next),
                modifier = Modifier.fillMaxWidth().focusRequester(userFocus),
            )
            PasswordField(
                value = password,
                onValueChange = onPassword,
                imeAction = ImeAction.Done,
                keyboardActions = KeyboardActions(onDone = { if (ready) onSubmit() }),
                modifier = Modifier.fillMaxWidth(),
            )
            error?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error) }
            PrimaryButton(action, onClick = onSubmit, modifier = Modifier.fillMaxWidth(), enabled = ready)
        }
    }
}
