// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.net

import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/**
 * The phone talks to its Tracks server and to nothing else it was not told
 * to: Open-Meteo only with Weather on, the person's own music server only
 * once they connect one, and their network only when they press Search.
 * docs/phone-network.md is the policy; this fails when code opens a
 * connection somewhere the policy does not name, so the next one is a
 * decision written down there rather than a line nobody noticed.
 *
 * It reads source, as OneStatusVoiceTest does: what matters is where a
 * connection *can* be opened, and a test of behaviour would only cover the
 * paths someone thought to run.
 */
class NetworkPolicyTest {

    private val roots = listOf(
        "src/main/java",
        "../core/src/commonMain/kotlin",
        "../device-garmin/src/main/java",
        "../device-garmin/src/compat/java",
        "../routing-brouter/src/main/java",
    ).map(::File)

    /** Where a client or socket may be made, and what it may reach (docs/phone-network.md). */
    private val clients = mapOf(
        "TracksClient.kt" to "the Tracks server",
        "Discovery.kt" to "the Tracks server, at the address typed or found",
        "TracksApplication.kt" to "MapLibre's client, for the style the server serves",
        "OpenMeteo.kt" to "Open-Meteo, only through AppContainer.weatherAllowed()",
        "SubsonicClient.kt" to "the music server the person connected",
        "MusicServerDiscovery.kt" to "the music server, at the address typed or found",
        "WatchHttpProxy.kt" to "the configured music server, for the watch (WatchAppConfig.isProxyable)",
    )

    private val opensConnection = Regex("""\b(HttpClient\(|OkHttpClient\b|openConnection\(|Socket\(|DatagramSocket\(|WebSocket\b|DownloadManager\b)""")

    /**
     * Hosts allowed in a string. A link the person taps opens in their
     * browser, not here, and a placeholder or namespace is never fetched.
     */
    private val hosts = mapOf(
        "api.open-meteo.com" to "weather, gated by the Weather switch",
        "github.com" to "release and app links, opened in the browser",
        "f-droid.org" to "weather app links, opened in the browser",
        "ko-fi.com" to "the donation link, opened in the browser",
        "gadgetbridge.org" to "companion-pairing help, opened in the browser from a notification",
        "tracks.example.com" to "a placeholder in an empty field",
        "music.example.com" to "a placeholder in an empty field",
        "tracks.invalid" to "the watch's config address, answered on the phone and never resolved",
        "www.topografix.com" to "the GPX namespace, never fetched",
        "osmand.net" to "OsmAnd's GPX namespace, which export writes for a place's colour, never fetched",
        "www.locusmap.eu" to "a GPX namespace BRouter writes, never fetched",
        "www.oruxmaps.com" to "a GPX namespace BRouter writes, never fetched",
        "earth.google.com" to "the KML namespace BRouter writes, never fetched",
        "www.w3.org" to "an XML namespace BRouter writes, never fetched",
    )

    private val literalHost = Regex(""""https?://([A-Za-z0-9.-]+)""")

    private fun code(): Sequence<Pair<String, String>> = roots.asSequence()
        .filter { it.isDirectory }
        .flatMap { root -> root.walkTopDown().filter { it.isFile && (it.extension == "kt" || it.extension == "java") } }
        .flatMap { file ->
            file.readLines().asSequence().mapIndexedNotNull { i, line ->
                val t = line.trimStart()
                if (t.startsWith("//") || t.startsWith("*") || t.startsWith("/*")) null
                else "${file.path}:${i + 1}" to line.substringBefore(" // ")
            }
        }

    @Test
    fun `connections are opened only where the policy says`() {
        val offenders = code()
            .filter { (where, line) -> opensConnection.containsMatchIn(line) && clients.keys.none { where.contains("/$it:") } }
            .map { (where, line) -> "$where: ${line.trim()}" }
            .toList()
        assertTrue(
            "A connection opened outside the files docs/phone-network.md names. Add it there, with " +
                "what it reaches and why, before adding it here:\n" + offenders.joinToString("\n"),
            offenders.isEmpty(),
        )
    }

    @Test
    fun `no host is named that the policy does not`() {
        val offenders = code()
            .flatMap { (where, line) -> literalHost.findAll(line).map { where to it.groupValues[1] } }
            .filter { (_, host) -> host !in hosts }
            .map { (where, host) -> "$where: $host" }
            .toList()
        assertTrue(
            "A host the phone could reach that docs/phone-network.md does not name:\n" + offenders.joinToString("\n"),
            offenders.isEmpty(),
        )
    }

    @Test
    fun `the policy lists only files that exist`() {
        // A renamed client would otherwise keep its allowance under a name
        // nothing has, and the new name would fail with no hint why.
        val names = roots.filter { it.isDirectory }.flatMap { r -> r.walkTopDown().map { it.name }.toList() }.toSet()
        val missing = clients.keys.filter { it !in names }
        assertTrue("Listed but not found: $missing", missing.isEmpty())
    }
}
