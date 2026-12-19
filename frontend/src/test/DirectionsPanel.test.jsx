// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// The directions card's turn list: behind a toggle that starts closed, so a
// route's summary, profile and actions are what the card shows first.
import { describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, renderHook, screen } from "@testing-library/react";

// The chart is its own component, with its own tests; here it only takes room.
vi.mock("../pages/maps/components/ElevationProfileCard", () => ({ default: () => null }));

import DirectionsPanel from "../pages/maps/components/DirectionsPanel";
import { useDirections } from "../pages/maps/hooks/useDirections";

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
  stopIds: [1, 2], moveStop: vi.fn(),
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

describe("the directions card's stops", () => {
  it("each have a drag handle on the left of their letter", () => {
    render(<DirectionsPanel dir={dir} imperial={false} onClose={() => {}} onSaveTrack={() => {}} />);
    const rows = screen.getAllByRole("listitem").filter((li) => li.querySelector(".directions-stop"));
    expect(rows).toHaveLength(2);
    for (const li of rows) {
      const handle = li.firstElementChild;
      expect(handle.getAttribute("aria-label")).toBe("Drag to reorder");
      expect(handle.nextElementSibling.classList.contains("directions-stop")).toBe(true);
    }
  });

  it("move with their ids, so each field goes where its stop went", () => {
    // Keyed by place in the list, a moved stop's field stayed put and took
    // the next stop's place, and with it whatever was half-typed in it.
    const { result } = renderHook(() => useDirections(null, false));
    act(() => result.current.open({ lng: 0.02, lat: 0.02, name: "Lake" }));
    act(() => result.current.fillNext({ lng: 0, lat: 0 }, "Home"));
    act(() => result.current.addStop());
    act(() => result.current.fillNext({ lng: 0.01, lat: 0.01 }, "Hut"));
    const [home, lake, hut] = result.current.stopIds;
    act(() => result.current.moveStop(2, 1));
    expect(result.current.stops.map((s) => s.name)).toEqual(["Home", "Hut", "Lake"]);
    expect(result.current.stopIds).toEqual([home, hut, lake]);
  });
});
