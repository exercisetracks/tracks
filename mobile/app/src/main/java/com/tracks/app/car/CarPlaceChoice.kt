// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.car

import android.text.SpannableString
import android.text.Spanned
import androidx.car.app.CarContext
import androidx.car.app.Screen
import androidx.car.app.model.Action
import androidx.car.app.model.Distance
import androidx.car.app.model.DistanceSpan
import androidx.car.app.model.ItemList
import androidx.car.app.model.ListTemplate
import androidx.car.app.model.Row
import androidx.car.app.model.Template
import com.tracks.core.api.PoiHit
import com.tracks.core.nav.Geo

/**
 * The places a spoken category found ("gas stations"), nearest first, for
 * the driver to pick one (docs/android-auto-plan.md, "Destinations from the
 * assistant"). The only screen besides the map, and only ever reached by
 * voice: a category is a choice, and routing to whichever came first would
 * be a guess. Each row is the place's name and how far away it is, which is
 * what a choice while driving is made on; the host limits the rows.
 */
internal class CarPlaceChoice(
    carContext: CarContext,
    private val title: String,
    private val places: List<PoiHit>,
    /** Where the car is, for the distances. */
    private val from: Pair<Double, Double>?,
    private val imperial: () -> Boolean,
    private val pick: (PoiHit) -> Unit,
) : Screen(carContext) {

    override fun onGetTemplate(): Template {
        val list = ItemList.Builder()
        for (place in places) {
            val row = Row.Builder()
                .setTitle(place.name.ifBlank { title })
                .setOnClickListener {
                    screenManager.pop()
                    pick(place)
                }
            from?.let { (lat, lng) ->
                val m = Geo.haversineM(listOf(lng, lat), listOf(place.lng, place.lat))
                val shown = CarGuidance.shown(m, imperial())
                // A distance span lets the host format it in the car's own way.
                val text = SpannableString(" ")
                text.setSpan(DistanceSpan.create(Distance.create(shown.value, shown.unit)), 0, 1, Spanned.SPAN_INCLUSIVE_INCLUSIVE)
                row.addText(text)
            }
            list.addItem(row.build())
        }
        return ListTemplate.Builder()
            .setTitle(title.replaceFirstChar { it.uppercase() })
            .setHeaderAction(Action.BACK)
            .setSingleList(list.build())
            .build()
    }
}
