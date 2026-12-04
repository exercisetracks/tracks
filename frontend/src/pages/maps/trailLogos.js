// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// Long-trail emblem and colour expressions.
//
// Each long-trail feature carries what it is drawn with, baked by the tile
// build from the backend's trail registry (trail_registry.py): `trail_id`,
// `color` and `abbr`. Every trail's emblem is in the sprite as
// `traillogo-<trail_id>` (backend sprite_builder/emblems.py): its logo, or a
// shield in its colour with its letters. They were drawn here at runtime by a
// missing-image handler, with a second copy on the phone that drifted from
// this one and could not fetch logos away from the server; in the sprite they
// are one drawing, and travel in the phone's offline assets pack.

const TRAIL_ID = ["coalesce", ["get", "trail_id"], ""];

// MapLibre `icon-image`: the trail's emblem from the sprite. A route with no
// trail id (an archive from before the registry was the whole list) gets
// none rather than a missing-image warning per badge.
export function routeIconExpression() {
  return ["case", ["!=", TRAIL_ID, ""], ["concat", "traillogo-", TRAIL_ID], ""];
}

// `line-color`: the trail's colour as baked into its tiles.
export function routeColorExpression() {
  return ["coalesce", ["get", "color"], "#b5421e"];
}
