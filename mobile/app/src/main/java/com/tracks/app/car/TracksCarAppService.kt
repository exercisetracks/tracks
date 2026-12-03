// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.car

import android.content.pm.ApplicationInfo
import androidx.car.app.CarAppService
import androidx.car.app.Session
import androidx.car.app.validation.HostValidator

/**
 * The entry point a car host binds to (docs/android-auto-plan.md, "Host
 * validation").
 *
 * **Security.** The service is exported, as every car app's is, so anything
 * on the phone can try to bind it. A bound host receives the trip (the
 * destination's name, the turns, the arrival time) and draws the app's map,
 * so only known hosts are let in, each named by package *and* signing
 * certificate digest: a package name alone can be claimed by any app
 * installed first. The hosts are:
 *
 * - Google's (Android Auto and the Automotive templates host), through the
 *   library's own list, which Google keeps current with each release.
 * - Gearslip and AARE, the open hosts the maintainer drives with today.
 *   Their digests were taken with `apksigner verify --print-certs` from
 *   their release APKs (Gearslip 0.4.0-alpha, AARE 1.6.0). A host that
 *   changes its key needs a new entry here, which is the point.
 *
 * Debug builds accept any host, so a desktop head unit or a host built
 * locally can be tried; that build never leaves a developer's phone
 * (AGENTS.md, "Never publish a debug APK").
 */
class TracksCarAppService : CarAppService() {

    override fun createHostValidator(): HostValidator {
        if (applicationInfo.flags and ApplicationInfo.FLAG_DEBUGGABLE != 0) {
            return HostValidator.ALLOW_ALL_HOSTS_VALIDATOR
        }
        return HostValidator.Builder(applicationContext)
            .addAllowedHosts(androidx.car.app.R.array.hosts_allowlist_sample)
            .addAllowedHost(GEARSLIP, GEARSLIP_DIGEST)
            .addAllowedHost(AARE, AARE_DIGEST)
            .build()
    }

    override fun onCreateSession(): Session = TracksCarSession()

    internal companion object {
        const val GEARSLIP = "app.seb3thehacker.gearslip"
        const val GEARSLIP_DIGEST = "4cc56ebdd13a54d260eca9b7e2b2ae6b30e2f225bfda8f508f0709edf084948b"
        const val AARE = "net.prototux.aare"
        const val AARE_DIGEST = "63ef0de1db2c09bb7fb25ce7ea4adc3538af423b885278b59df2889c7f18286f"
    }
}
