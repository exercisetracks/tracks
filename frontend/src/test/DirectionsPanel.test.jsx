// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// The directions card's turn list: behind a toggle that starts closed, so a
// route's summary, profile and actions are what the card shows first.
import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";

// The chart is its own component, with its own tests; here it only takes room.
vi.mock("../pages/maps/components/ElevationProfileCard", () => ({ default: () => null }));

import DirectionsPanel from "../pages/maps/components/DirectionsPanel";

const doc = {
  mode: "car",
  summary: { duration_s: 600, distance_m: 5000, ascent_m: 10, descent_m: 12, duration_source: "brouter" },
  geometry: { coordinates: [[0, 0, 0], [0.01, 0.01, 0]] },
  steps: [
    { maneuver: { type: "depart" }, road: { name: "First Street" }, distance_m: 2000, at: 0 },
    { maneuver: { type: "turn_left" }, road: { name: "Second Street" }, distance_m: 3000, at: 1 },
    { maneuver: { type: "arrive" }, distance_m: 0, at: 1 },
  ],
};

const dir = {
  stops: [{ lng: 0, lat: 0, name: "Home" }, { lng: 0.01, lat: 0.01, name: "Park" }],
  doc, error: null, loading: false, results: { car: { doc } }, mode: "car", ready: true,
  allow4x4: true, stepAt: null, sent: null,
  setMode: vi.fn(), setAllow4x4: vi.fn(), showStep: vi.fn(), scrub: vi.fn(), sendToPhone: vi.fn(),
  setStop: vi.fn(), removeStop: vi.fn(), addStop: vi.fn(), reverse: vi.fn(),
};

describe("the directions card's turns", () => {
  it("start collapsed, behind a toggle that says how many there are", () => {
    render(<DirectionsPanel dir={dir} imperial={false} onClose={() => {}} onSaveTrack={() => {}} />);
    const toggle = screen.getByRole("button", { name: /Turn-by-turn/ });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(toggle.textContent).toContain("3 steps");
    expect(screen.queryByText("Turn left onto Second Street")).toBeNull();
  });

  it("open on a click and close on the next", () => {
    render(<DirectionsPanel dir={dir} imperial={false} onClose={() => {}} onSaveTrack={() => {}} />);
    const toggle = screen.getByRole("button", { name: /Turn-by-turn/ });
    fireEvent.click(toggle);
    expect(screen.getByText("Turn left onto Second Street")).toBeTruthy();
    fireEvent.click(toggle);
    expect(screen.queryByText("Turn left onto Second Street")).toBeNull();
  });
});
