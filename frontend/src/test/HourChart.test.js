// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// The point card's hourly chart: its temperature axis.
import { describe, expect, it } from "vitest";
import { tempAxis } from "../pages/maps/components/HourChart";

describe("the hourly chart's temperature axis", () => {
  it("is labelled in round degrees covering the day", () => {
    const { ticks, domain } = tempAxis([57.2, 61, 68.4, 75.9]);
    expect(domain[0]).toBeLessThanOrEqual(57.2);
    expect(domain[1]).toBeGreaterThanOrEqual(75.9);
    for (const t of ticks) expect(t % 5).toBe(0);
    expect(ticks.length).toBeGreaterThanOrEqual(3);
  });

  it("widens a steady day, so a wobble of a degree is not drawn as weather", () => {
    const { domain } = tempAxis([12, 12.5, 13]);
    expect(domain[1] - domain[0]).toBeGreaterThanOrEqual(4);
  });

  it("goes below zero for a cold day", () => {
    const { ticks } = tempAxis([-2, 1, 15, 28]);
    expect(ticks[0]).toBeLessThan(0);
  });
});
