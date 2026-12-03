// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
/**
 * The directions panel's wording (pages/maps/utils/directions.js). The server
 * sends maneuvers, not sentences; these say them. The golden routes in
 * spec/fixtures/navigation.json are the server's own documents, so every
 * maneuver they hold must have words of its own.
 */
import { existsSync, readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import {
  arrivalText, phoneRouteOf,
  fmtLeg, fmtTravel, fmtTravelShort, ordinal, refusalText, roadLabel, stepText, timeSource,
} from "../pages/maps/utils/directions";

const step = (type, road = null, extra = {}) => ({ maneuver: { type, ...extra }, road });

describe("roads", () => {
  it("say a name and its number together, once", () => {
    expect(roadLabel({ name: "High Street", ref: "B1234" })).toBe("High Street (B1234)");
    expect(roadLabel({ name: "A1 Great North Road", ref: "A1" })).toBe("A1 Great North Road");
  });

  it("say a motorway's number when it has no name", () => {
    expect(roadLabel({ class: "motorway", name: null, ref: "I 90" })).toBe("I 90");
  });

  it("say what kind of way an unnamed one is, where that helps", () => {
    expect(roadLabel({ class: "track", name: null, ref: null })).toBe("the track");
    expect(roadLabel({ class: "residential", name: null, ref: null })).toBe("");
  });
});

describe("steps", () => {
  it("turn onto a named road", () => {
    expect(stepText(step("turn_left", { name: "Monroe Avenue" }))).toBe("Turn left onto Monroe Avenue");
    expect(stepText(step("turn_slight_right", { class: "path" }))).toBe("Bear right onto the trail");
  });

  it("turn without a road when there is nothing to call it", () => {
    expect(stepText(step("turn_sharp_left", { class: "residential" }))).toBe("Turn sharp left");
  });

  it("count a roundabout's exits", () => {
    expect(stepText(step("roundabout", { name: "Via Roma" }, { exit: 3 })))
      .toBe("At the roundabout, take the 3rd exit onto Via Roma");
    expect(ordinal(1)).toBe("1st");
    expect(ordinal(12)).toBe("12th");
    expect(ordinal(22)).toBe("22nd");
  });

  it("start on a road and arrive at the last stop", () => {
    expect(stepText(step("depart", { name: "Main Street" }))).toBe("Start on Main Street");
    expect(stepText(step("arrive"), { arriveAt: "Trailhead" })).toBe("Arrive at Trailhead");
  });

  const FIXTURES = "/spec/fixtures/navigation.json";
  it.skipIf(!existsSync(FIXTURES))("have words for every maneuver the server sends", () => {
    const cases = JSON.parse(readFileSync(FIXTURES, "utf8")).cases;
    const unworded = cases.flatMap((c) => c.expected.steps)
      .filter((s) => stepText(s).startsWith("Continue") && s.maneuver.type !== "straight");
    expect(unworded).toEqual([]);
  });
});

describe("times and lengths", () => {
  it("read as a person says them", () => {
    expect(fmtTravel(20)).toBe("< 1 min");
    expect(fmtTravel(12 * 60 + 10)).toBe("12 min");
    expect(fmtTravel(85 * 60)).toBe("1 h 25 min");
    expect(fmtTravel(2 * 3600)).toBe("2 h");
    expect(fmtTravel(26 * 3600)).toBe("1 d 2 h");
  });

  it("fit on a mode's chip", () => {
    expect(fmtTravelShort(191 * 60)).toBe("3h 11m");
    expect(fmtTravelShort(47 * 60)).toBe("47m");
    expect(fmtTravelShort(2 * 3600)).toBe("2h");
    expect(fmtTravelShort(10)).toBe("<1m");
  });

  it("round short legs and give long ones in km or miles", () => {
    expect(fmtLeg(234)).toBe("230 m");
    expect(fmtLeg(4)).toBe("10 m");
    expect(fmtLeg(2345)).toBe("2.3 km");
    expect(fmtLeg(23456)).toBe("23 km");
    expect(fmtLeg(100, true)).toBe("330 ft");
    expect(fmtLeg(3218.7, true)).toBe("2.0 mi");
  });
});

describe("where a time came from", () => {
  it("names the person's own activities", () => {
    expect(timeSource("your_pace", "hiking")).toBe("From your recent hikes");
    expect(timeSource("your_pace", "mtb")).toBe("From your recent rides");
    expect(timeSource("tobler", "hiking")).toMatch(/Tobler/);
    expect(timeSource("brouter", "car")).toBe("Estimated from the roads");
  });
});

describe("refusals", () => {
  it("tell the person what to do about an area not downloaded", () => {
    const err = Object.assign(new Error("Directions are only available inside downloaded areas"),
      { code: "outside_areas" });
    expect(refusalText(err)).toMatch(/Download the area/);
  });
});

describe("arrival", () => {
  // A fixed clock, built in local time, so the case holds on any day and in
  // any zone the suite runs in.
  const morning = new Date(2030, 0, 7, 9, 0);

  it("says the clock time when the trip ends today", () => {
    expect(arrivalText(95 * 60, morning, "en-US")).toBe("Arrive 10:35 AM");
  });

  it("names the day when the trip ends after midnight", () => {
    expect(arrivalText(20 * 3600, morning, "en-US")).toBe("Arrive Tue 5:00 AM");
  });

  it("says nothing without a time", () => {
    expect(arrivalText(null, morning)).toBe("");
  });
});

describe("open on phone", () => {
  const stops = [{ lng: 10, lat: 45, name: "  Trailhead " }, { lng: 10.1, lat: 45.05, name: "" }];

  it("sends the stops with their names, and a nameless stop without one", () => {
    // The server's update drops nulls, so a null name would not round-trip.
    expect(phoneRouteOf(stops, "hiking", false, 5)).toEqual({
      stops: [{ lng: 10, lat: 45, name: "Trailhead" }, { lng: 10.1, lat: 45.05 }],
      mode: "hiking", allow_4x4: false, at: 5,
    });
  });

  it("allows 4x4 tracks only for overland", () => {
    // The switch keeps its state across modes; a car route sent after
    // overland must not carry it.
    expect(phoneRouteOf(stops, "car", true, 5).allow_4x4).toBe(false);
    expect(phoneRouteOf(stops, "overland", true, 5).allow_4x4).toBe(true);
  });
});
