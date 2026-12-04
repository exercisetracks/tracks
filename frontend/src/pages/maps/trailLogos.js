// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// Long-trail emblem and colour expressions.
//
// Each long-trail feature carries what it is drawn with, baked by the tile
// build from the backend's trail registry (trail_registry.py): `trail_id` for
// a curated trail (empty for any other route), `color` and `abbr`. This file
// used to keep its own list of famous trails and match route names against
// it by substring, which drifted from the backend's and caught names it
// should not ("nct" is in "Junction"); the tiles now say which trail a line
// is, so there is no second list to keep.
//
// The canvas badge and the styleimagemissing handler live in trailBadge.js.
// Two icon-image id shapes flow through MapLibre's `styleimagemissing` event:
//   traillogo-<id>|<#color>|<ABBR>  curated trail → its logo PNG if it has
//                                   one, a badge in its colour until then
//   tlbadge|<#color>|<ABBR>         any other route → a badge from its props

export const PREFIX = "traillogo-";
export const BADGE_PREFIX = "tlbadge|";

const COLOR = ["coalesce", ["get", "color"], "#3f7a3f"];
const ABBR = ["coalesce", ["get", "abbr"], ""];
const TRAIL_ID = ["coalesce", ["get", "trail_id"], ""];

// MapLibre `icon-image`: a curated trail's logo id, else a badge id. The
// colour and letters ride in the id so the handler can draw the badge at once
// without a lookup, before (or instead of) the logo.
export function routeIconExpression() {
  return ["case", ["!=", TRAIL_ID, ""],
    ["concat", PREFIX, TRAIL_ID, "|", COLOR, "|", ABBR],
    ["concat", BADGE_PREFIX, COLOR, "|", ABBR]];
}

// `line-color`: the trail's colour as baked into its tiles.
export function routeColorExpression() {
  return ["coalesce", ["get", "color"], "#b5421e"];
}
