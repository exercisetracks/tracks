// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// The point card's land: the unit clicked, its type and owner, and the
// areas around it by name.
import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";

vi.mock("../api/client", () => ({ api: { getPointHourly: vi.fn(() => new Promise(() => {})) } }));

import PointInfoPanel from "../pages/maps/components/PointInfoPanel";

const land = {
  name: "Invented Peaks National Park South Unit", type: "National Park", ownership: "public",
  areas: [
    { name: "Invented Peaks National Park South Unit", type: "National Park" },
    { name: "Invented Ridge Wilderness", type: "Wilderness Area" },
    { name: "Invented Peaks National Park", type: "National Park" },
  ],
};

describe("the point card's land", () => {
  it("names the areas around it without a type after each", () => {
    // Each area's type after its name wrapped onto a line of its own, and
    // said again what the name already did ("… Wilderness · Wilderness Area").
    render(<PointInfoPanel point={{ lat: 0.5, lng: -140.5 }} trails={[]} pois={[]} land={land}
                           info={null} loading={false} imperial onClose={() => {}} />);
    expect(screen.getAllByText("National Park")).toHaveLength(1);
    expect(screen.queryByText(/Wilderness Area/)).toBeNull();
    const around = screen.getByText("Invented Ridge Wilderness").parentElement;
    expect(around.textContent).toBe("in Invented Ridge Wilderness");
  });
});
