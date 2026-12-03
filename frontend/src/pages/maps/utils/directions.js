// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// Words for the directions document (backend app/services/navigation; see
// docs/navigation-plan.md). The server sends maneuvers in the vocabulary of
// Android's Car App Library, not sentences, so each client words them in its
// own language and units; this is the web's wording, which the phone's voice
// follows.

export const MODES = [
  { key: "car", label: "Car" },
  { key: "cycling", label: "Cycling" },
  { key: "mtb", label: "MTB" },
  { key: "hiking", label: "Hiking" },
  { key: "overland", label: "Overland" },
];

// What a road with no name is called, by its class: "Turn left onto the
// track" says more than "Turn left" on a hillside with three ways off it.
const UNNAMED = {
  path: "the trail",
  track: "the track",
  footway: "the footpath",
  bridleway: "the bridleway",
  cycleway: "the cycle path",
  steps: "the steps",
  motorway_link: "the ramp",
  trunk_link: "the ramp",
  service: "the service road",
  ferry: "the ferry",
};

/** A road as read out: "High Street (B1234)", "A1", "the track", or "". */
export function roadLabel(road) {
  if (!road) return "";
  const { name, ref } = road;
  if (name && ref && !name.includes(ref)) return `${name} (${ref})`;
  return name || ref || UNNAMED[road.class] || "";
}

export function ordinal(n) {
  const v = n % 100;
  const suffix = v >= 11 && v <= 13 ? "th" : ({ 1: "st", 2: "nd", 3: "rd" }[n % 10] || "th");
  return `${n}${suffix}`;
}

const VERBS = {
  straight: "Continue straight",
  turn_left: "Turn left",
  turn_right: "Turn right",
  turn_slight_left: "Bear left",
  turn_slight_right: "Bear right",
  turn_sharp_left: "Turn sharp left",
  turn_sharp_right: "Turn sharp right",
  keep_left: "Keep left",
  keep_right: "Keep right",
  u_turn_left: "Make a U-turn",
  u_turn_right: "Make a U-turn",
  off_ramp_left: "Take the exit on the left",
  off_ramp_right: "Take the exit on the right",
};

/**
 * One step as a sentence. `arriveAt` names the last stop ("Arrive at …");
 * a road the step stays on is "onto" it when turning, "on" it when starting.
 */
export function stepText(step, { arriveAt = "" } = {}) {
  const m = step.maneuver || {};
  const road = roadLabel(step.road);
  switch (m.type) {
    case "depart":
      return road ? `Start on ${road}` : "Start";
    case "arrive":
      return arriveAt ? `Arrive at ${arriveAt}` : "Arrive";
    case "roundabout": {
      const exit = m.exit ? `take the ${ordinal(m.exit)} exit` : "take the exit";
      return `At the roundabout, ${exit}${road ? ` onto ${road}` : ""}`;
    }
    default: {
      const verb = VERBS[m.type] || "Continue";
      return road ? `${verb} onto ${road}` : verb;
    }
  }
}

/** "1 h 25 min", "12 min", "< 1 min"; days for a trip that long. */
export function fmtTravel(seconds) {
  if (seconds == null || !Number.isFinite(seconds)) return "—";
  const minutes = Math.round(seconds / 60);
  if (minutes < 1) return "< 1 min";
  if (minutes < 60) return `${minutes} min`;
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  if (h >= 24) {
    const d = Math.floor(h / 24);
    return `${d} d ${h % 24} h`;
  }
  return m ? `${h} h ${m} min` : `${h} h`;
}

/** The same, short enough for a mode's chip: "3h 11m", "47m", "1d 2h". */
export function fmtTravelShort(seconds) {
  if (seconds == null || !Number.isFinite(seconds)) return "—";
  const minutes = Math.round(seconds / 60);
  if (minutes < 1) return "<1m";
  if (minutes < 60) return `${minutes}m`;
  const h = Math.floor(minutes / 60);
  if (h >= 24) return `${Math.floor(h / 24)}d ${h % 24}h`;
  return minutes % 60 ? `${h}h ${minutes % 60}m` : `${h}h`;
}

/**
 * When the trip ends if it starts now: "Arrive 2:35 PM", with the weekday
 * when that is not today, since a long drive or a multi-day hike crosses
 * midnight and a bare clock time would then read as this evening.
 */
export function arrivalText(seconds, now = new Date(), locale = undefined) {
  if (seconds == null || !Number.isFinite(seconds)) return "";
  const at = new Date(now.getTime() + seconds * 1000);
  const clock = at.toLocaleTimeString(locale, { hour: "numeric", minute: "2-digit" });
  const sameDay = at.toDateString() === now.toDateString();
  return sameDay ? `Arrive ${clock}` : `Arrive ${at.toLocaleDateString(locale, { weekday: "short" })} ${clock}`;
}

/**
 * The `phone_route` setting "Open on phone" writes: the stops and options,
 * which the phone routes itself (schemas.user_settings.PhoneRoute). A stop's
 * name rides along so the phone can say where it is going; `at` makes a second
 * send of the same stops a new offer.
 */
export function phoneRouteOf(stops, mode, allow4x4, now = Date.now()) {
  return {
    stops: stops.map((s) => {
      const name = (s.name || "").trim().slice(0, 200);
      return name ? { lng: s.lng, lat: s.lat, name } : { lng: s.lng, lat: s.lat };
    }),
    mode,
    allow_4x4: mode === "overland" && !!allow4x4,
    at: now,
  };
}

/** A leg's length: metres up to a kilometre, then km (or feet, then miles). */
export function fmtLeg(metres, imperial = false) {
  if (metres == null) return "";
  if (imperial) {
    const feet = metres * 3.28084;
    if (feet < 1000) return `${Math.max(10, Math.round(feet / 10) * 10)} ft`;
    const mi = metres / 1609.344;
    return `${mi < 10 ? mi.toFixed(1) : Math.round(mi)} mi`;
  }
  if (metres < 1000) return `${Math.max(10, Math.round(metres / 10) * 10)} m`;
  const km = metres / 1000;
  return `${km < 10 ? km.toFixed(1) : Math.round(km)} km`;
}

/** Where the time came from, said plainly beside it. */
export function timeSource(source, mode) {
  if (source === "your_pace") {
    return mode === "hiking" ? "From your recent hikes" : "From your recent rides";
  }
  if (source === "tobler") return "Typical hiking pace (Tobler), with terrain";
  return mode === "car" || mode === "overland" ? "Estimated from the roads" : "Typical pace";
}

/** The refusal codes the server sends, as what to do about them. */
export function refusalText(err) {
  if (!err) return "";
  switch (err.code) {
    case "outside_areas":
      return `${err.message}. Download the area under Areas first.`;
    case "too_far":
    case "closed_to_bikes":
    case "no_route":
      return err.message;
    default:
      return err.message || "Directions failed";
  }
}
