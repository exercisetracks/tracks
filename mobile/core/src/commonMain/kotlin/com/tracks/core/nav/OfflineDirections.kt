// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.core.nav

import com.tracks.core.api.TracksJson
import kotlinx.serialization.builtins.MapSerializer
import kotlinx.serialization.builtins.nullable
import kotlinx.serialization.builtins.serializer
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject

/**
 * The server's order of work on a BRouter answer
 * (app.services.navigation.directions): build the steps, price them, name
 * them. Here so the app hands over text and gets the document back, with
 * the JSON kept in shared code.
 */
object OfflineDirections {

    /**
     * [brouterJson] is BRouter's GeoJSON answer. Pricing and naming are
     * each best effort, as on the server: BRouter's time is a fair answer
     * and an unnamed step still gets someone there; [onError] hears why.
     */
    fun assemble(
        brouterJson: String,
        mode: String,
        model: PaceModel?,
        lines: (lng: Double, lat: Double) -> List<StepNames.Line>,
        onError: (what: String, e: Throwable) -> Unit = { _, _ -> },
    ): DirectionsDoc {
        val answer = Json.parseToJsonElement(brouterJson).jsonObject
        var doc = DirectionSteps.build(answer, mode)
        if (model != null) {
            doc = runCatching { RoutePace.apply(doc, answer, model) }
                .onFailure { onError("pricing", it) }.getOrDefault(doc)
        }
        return runCatching { StepNames.name(doc, lines) }
            .onFailure { onError("naming", it) }.getOrDefault(doc)
    }

    private val PACE = MapSerializer(String.serializer(), PaceModel.serializer().nullable)

    /** The pace models as `GET /maps/route/pace` sends them, for keeping. */
    fun encodePace(models: Map<String, PaceModel?>): String = TracksJson.encodeToString(PACE, models)

    fun decodePace(text: String): Map<String, PaceModel?> = TracksJson.decodeFromString(PACE, text)
}
