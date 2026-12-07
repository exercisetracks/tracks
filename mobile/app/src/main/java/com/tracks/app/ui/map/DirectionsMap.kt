// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.map

import com.tracks.core.nav.DirectionsDoc
import org.maplibre.android.maps.Style
import org.maplibre.android.style.expressions.Expression
import org.maplibre.android.style.layers.CircleLayer
import org.maplibre.android.style.layers.Layer
import org.maplibre.android.style.layers.LineLayer
import org.maplibre.android.style.layers.Property
import org.maplibre.android.style.layers.PropertyFactory
import org.maplibre.android.style.layers.SymbolLayer
import org.maplibre.android.style.sources.GeoJsonSource
import org.maplibre.geojson.Feature
import org.maplibre.geojson.FeatureCollection
import org.maplibre.geojson.LineString
import org.maplibre.geojson.Point

private const val LINE_SOURCE = "tracks_directions_line"
private const val LINE_CASING = "tracks_directions_casing"
private const val LINE_LAYER = "tracks_directions_line_layer"
private const val STOPS_SOURCE = "tracks_directions_stops"
private const val STOPS_CIRCLE = "tracks_directions_stops_circle"
private const val STOPS_LABEL = "tracks_directions_stops_label"
private const val MARK_SOURCE = "tracks_directions_mark"
private const val MARK_LAYER = "tracks_directions_mark_layer"

/** The web's directions blue, so a route reads the same on both. */
private const val ROUTE_BLUE = "#1d4ed8"

/**
 * The directions card's line, its lettered stops and the marked spot (a
 * step from the turn list, or the height profile's pointer). Empty rather
 * than removed when the card closes, so the layers keep their place in the
 * stack, as the route editor's do.
 *
 * The layers go on top of the map, or [below] a layer when one is named and
 * present: the car's map puts them under its location arrow, so the arrow is
 * never hidden by the line it is driving along.
 */
internal fun drawDirections(
    style: Style,
    doc: DirectionsDoc?,
    stops: List<DirectionsViewModel.Stop?>,
    mark: List<Double>?,
    below: String? = null,
) {
    if (!style.isFullyLoaded) return
    val under = below?.takeIf { style.getLayer(it) != null }
    fun add(layer: Layer) = if (under != null) style.addLayerBelow(layer, under) else style.addLayer(layer)

    val line = FeatureCollection.fromFeatures(
        doc?.let { d ->
            listOf(Feature.fromGeometry(LineString.fromLngLats(d.geometry.coordinates.map { Point.fromLngLat(it[0], it[1]) })))
        } ?: emptyList(),
    )
    (style.getSource(LINE_SOURCE) as? GeoJsonSource)?.setGeoJson(line) ?: run {
        style.addSource(GeoJsonSource(LINE_SOURCE, line))
        add(
            LineLayer(LINE_CASING, LINE_SOURCE).withProperties(
                PropertyFactory.lineColor("#ffffff"),
                PropertyFactory.lineWidth(8f),
                PropertyFactory.lineCap(Property.LINE_CAP_ROUND),
                PropertyFactory.lineJoin(Property.LINE_JOIN_ROUND),
            ),
        )
        add(
            LineLayer(LINE_LAYER, LINE_SOURCE).withProperties(
                PropertyFactory.lineColor(ROUTE_BLUE),
                PropertyFactory.lineWidth(5f),
                PropertyFactory.lineCap(Property.LINE_CAP_ROUND),
                PropertyFactory.lineJoin(Property.LINE_JOIN_ROUND),
            ),
        )
    }

    val points = FeatureCollection.fromFeatures(
        stops.mapIndexedNotNull { i, s ->
            s?.let {
                Feature.fromGeometry(Point.fromLngLat(it.lng, it.lat)).apply { addStringProperty("letter", letter(i)) }
            }
        },
    )
    (style.getSource(STOPS_SOURCE) as? GeoJsonSource)?.setGeoJson(points) ?: run {
        style.addSource(GeoJsonSource(STOPS_SOURCE, points))
        add(
            CircleLayer(STOPS_CIRCLE, STOPS_SOURCE).withProperties(
                PropertyFactory.circleRadius(9f),
                PropertyFactory.circleColor(ROUTE_BLUE),
                PropertyFactory.circleStrokeWidth(2f),
                PropertyFactory.circleStrokeColor("#ffffff"),
            ),
        )
        add(
            SymbolLayer(STOPS_LABEL, STOPS_SOURCE).withProperties(
                PropertyFactory.textFont(LABEL_FONT),
                PropertyFactory.textField(Expression.get("letter")),
                PropertyFactory.textSize(11f),
                PropertyFactory.textColor("#ffffff"),
                PropertyFactory.textAllowOverlap(true),
                PropertyFactory.textIgnorePlacement(true),
            ),
        )
    }

    val marked = FeatureCollection.fromFeatures(
        mark?.let { listOf(Feature.fromGeometry(Point.fromLngLat(it[0], it[1]))) } ?: emptyList(),
    )
    (style.getSource(MARK_SOURCE) as? GeoJsonSource)?.setGeoJson(marked) ?: run {
        style.addSource(GeoJsonSource(MARK_SOURCE, marked))
        add(
            CircleLayer(MARK_LAYER, MARK_SOURCE).withProperties(
                PropertyFactory.circleRadius(6f),
                PropertyFactory.circleColor("#ffffff"),
                PropertyFactory.circleStrokeWidth(3f),
                PropertyFactory.circleStrokeColor(ROUTE_BLUE),
            ),
        )
    }
}
