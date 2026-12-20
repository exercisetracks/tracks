// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// GENERATED FILE — DO NOT EDIT.
//
// Source: spec/gpx_import.yaml
// Regenerate: python3 spec/codegen.py
//
// Edits here are silently discarded on the next codegen run. The tables are
// shared across the Python backend, the JS frontend, and the Kotlin mobile
// core precisely so they cannot drift apart — change the spec, not this.

package com.tracks.core.spec

/** The symbols a place can take (spec/gpx_import.yaml). */
val GPX_ICONS: List<String> = listOf("marker", "peak", "viewpoint", "campground", "shelter", "alpine_hut", "drinking_water", "spring", "trailhead", "parking", "picnic", "toilets", "fuel", "restaurant", "cafe", "information", "park", "beach")

/** A GPX symbol, normalised → the place icon it is. */
val GPX_SYMBOLS: Map<String, String> = mapOf(
    "marker" to "marker",
    "peak" to "peak",
    "viewpoint" to "viewpoint",
    "campground" to "campground",
    "shelter" to "shelter",
    "alpine hut" to "alpine_hut",
    "drinking water" to "drinking_water",
    "spring" to "spring",
    "trailhead" to "trailhead",
    "parking" to "parking",
    "picnic" to "picnic",
    "toilets" to "toilets",
    "fuel" to "fuel",
    "restaurant" to "restaurant",
    "cafe" to "cafe",
    "information" to "information",
    "park" to "park",
    "beach" to "beach",
    "summit" to "peak",
    "mountain" to "peak",
    "mountain summit" to "peak",
    "scenic area" to "viewpoint",
    "scenic view" to "viewpoint",
    "overlook" to "viewpoint",
    "vista" to "viewpoint",
    "camping" to "campground",
    "camp" to "campground",
    "camp site" to "campground",
    "campsite" to "campground",
    "tent" to "campground",
    "lodging" to "shelter",
    "lean to" to "shelter",
    "hut" to "alpine_hut",
    "cabin" to "alpine_hut",
    "mountain hut" to "alpine_hut",
    "water" to "drinking_water",
    "water source" to "drinking_water",
    "water tap" to "drinking_water",
    "trail head" to "trailhead",
    "parking area" to "parking",
    "car" to "parking",
    "picnic area" to "picnic",
    "picnic site" to "picnic",
    "restroom" to "toilets",
    "restrooms" to "toilets",
    "toilet" to "toilets",
    "wc" to "toilets",
    "gas station" to "fuel",
    "petrol station" to "fuel",
    "food" to "restaurant",
    "dining" to "restaurant",
    "coffee" to "cafe",
    "coffee shop" to "cafe",
    "info" to "information",
    "visitor center" to "information",
    "swimming area" to "beach",
)

/** A Garmin DisplayColor name, lower case → hex. */
val GPX_COLORS: Map<String, String> = mapOf(
    "black" to "#0f172a",
    "white" to "#f8fafc",
    "lightgray" to "#cbd5e1",
    "darkgray" to "#64748b",
    "red" to "#dc2626",
    "darkred" to "#991b1b",
    "green" to "#16a34a",
    "darkgreen" to "#166534",
    "blue" to "#2563eb",
    "darkblue" to "#1e3a8a",
    "yellow" to "#ca8a04",
    "darkyellow" to "#a16207",
    "magenta" to "#c026d3",
    "darkmagenta" to "#86198f",
    "cyan" to "#0891b2",
    "darkcyan" to "#155e75",
)

/** Normalised symbols or types that make a waypoint a turn cue. */
val GPX_CUES: Set<String> = setOf("left", "right", "straight", "slight left", "slight right", "sharp left", "sharp right", "keep left", "keep right", "turn left", "turn right", "u turn", "uturn")

/** Bounds on one imported file. */
object GpxLimits {
    const val TRACKS = 200
    const val PLACES = 2000
    const val NAME = 80
    const val NOTES = 4000
}
