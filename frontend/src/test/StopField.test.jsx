// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// A directions stop typed rather than clicked: suggestions from the map's
// search, a pick that becomes the stop, and the draft that never does.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import StopField, { stopOf } from "../pages/maps/components/StopField";

const cafe = {
  id: "poi.1", text: "Bean There", geometry: { type: "Point", coordinates: [-150.27, 40.02] },
  properties: { name: "Bean There", category: "Cafe", context: "Fairview, ZZ" },
};
const house = {
  id: "address.2", geometry: { type: "Point", coordinates: [-150.26, 40.01] },
  properties: { name: "123 Maple Street", category: "Address" },
};

function setup(props = {}) {
  const search = vi.fn(async () => [cafe, house]);
  const onPick = vi.fn();
  const onClear = vi.fn();
  const utils = render(
    <StopField stop={null} placeholder="Search, or click the map" label="Destination"
               search={search} onPick={onPick} onClear={onClear} {...props} />);
  return { ...utils, search, onPick, onClear, input: screen.getByLabelText("Destination") };
}

async function type(input, text) {
  fireEvent.change(input, { target: { value: text } });
  await act(async () => { vi.advanceTimersByTime(300); });
}

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => { vi.useRealTimers(); });

describe("a directions stop's field", () => {
  it("suggests what the map's search finds, with what each one is", async () => {
    const { input, search } = setup();
    await type(input, "cafe");
    expect(search).toHaveBeenCalledWith("cafe");
    expect(screen.getByText("Bean There")).toBeTruthy();
    // What it is and the town it is in: two cafes of one name read differently.
    expect(screen.getByText("Cafe · Fairview, ZZ")).toBeTruthy();
    expect(screen.getByText("123 Maple Street")).toBeTruthy();
  });

  it("asks once for a word typed at speed, not once a letter", async () => {
    const { input, search } = setup();
    fireEvent.change(input, { target: { value: "ca" } });
    fireEvent.change(input, { target: { value: "caf" } });
    await type(input, "cafe");
    expect(search).toHaveBeenCalledTimes(1);
  });

  it("makes a picked suggestion the stop", async () => {
    const { input, onPick } = setup();
    await type(input, "123 maple");
    fireEvent.mouseDown(screen.getByText("123 Maple Street"));
    expect(onPick).toHaveBeenCalledWith({ lng: -150.26, lat: 40.01, name: "123 Maple Street" });
  });

  it("takes the highlighted suggestion on Enter, and moves it with the arrows", async () => {
    const { input, onPick } = setup();
    await type(input, "cafe");
    fireEvent.keyDown(input, { key: "ArrowDown" });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(onPick).toHaveBeenCalledWith(expect.objectContaining({ name: "123 Maple Street" }));
  });

  it("never routes to a half-typed word: leaving the field puts the stop back", async () => {
    // Routing to whatever matched first would plan a trip nobody asked for.
    const { input, onPick } = setup({ stop: { lng: 1, lat: 2, name: "Home" } });
    await type(input, "Bea");
    fireEvent.blur(input);
    expect(onPick).not.toHaveBeenCalled();
    expect(input.value).toBe("Home");
  });

  it("empties its stop when emptied, so the next map click fills it", () => {
    const { input, onClear } = setup({ stop: { lng: 1, lat: 2, name: "Home" } });
    fireEvent.change(input, { target: { value: "" } });
    expect(onClear).toHaveBeenCalled();
  });

  it("says when nothing is found, and that the map still places it", async () => {
    const { input, search } = setup();
    search.mockResolvedValueOnce([]);
    await type(input, "zzzz");
    expect(screen.getByText(/Nothing found/)).toBeTruthy();
  });
});

describe("a search result as a stop", () => {
  it("is its point and name, or nothing without a point", () => {
    expect(stopOf(cafe)).toEqual({ lng: -150.27, lat: 40.02, name: "Bean There" });
    expect(stopOf({ properties: { name: "Nowhere" } })).toBeNull();
  });
});
