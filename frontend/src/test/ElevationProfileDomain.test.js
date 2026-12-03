// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// The height range of the map's elevation chart (ElevationProfileCard), the
// one directions, tracks and the route editor share: the median ± a fixed
// margin, so a flat route does not fill the box like a climb.
import { describe, expect, it } from "vitest";
import { profileDomain } from "../pages/maps/components/ElevationProfileCard";

describe("the elevation chart's range", () => {
  it("draws a flat route as a line through the middle", () => {
    // 1,203–1,211 m used to fill the whole chart: eight metres as a mountain.
    const [lo, hi] = profileDomain([1203, 1205, 1207, 1209, 1211], false);
    expect(lo).toBe(1100);
    expect(hi).toBe(1310);
  });

  it("reaches past the margin to a climb's top and bottom", () => {
    const [lo, hi] = profileDomain([200, 210, 220, 900], false);
    expect(lo).toBe(120);
    expect(hi).toBe(900);
  });

  it("centres on the median, not the middle of the range", () => {
    // One spike must not drag the window away from where the route mostly is.
    const [lo, hi] = profileDomain([500, 500, 500, 500, 650], false);
    expect(lo).toBe(400);
    expect(hi).toBe(650);
  });

  it("rounds in feet when the chart is labelled in feet", () => {
    const [lo, hi] = profileDomain([1000, 1000, 1000], true);
    expect(lo * 3.28084).toBeCloseTo(2950, 6);
    expect(hi * 3.28084).toBeCloseTo(3620, 6);
  });
});
