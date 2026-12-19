// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
/**
 * Marking a goal done. Before, a goal could only be paused, and a race
 * already run sat among the paused ones as if it were still to come.
 */
import { describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../api/client", () => ({ api: { getPredictedTime: vi.fn(() => Promise.resolve(null)) } }));

import GoalCard from "../components/goals/GoalCard";

const goal = { id: 7, goal_type: "volume_target", is_active: true, target_weekly_km: 30, volume_sport: "running" };

function card(g, onComplete = vi.fn()) {
  render(
    <MemoryRouter>
      <GoalCard goal={g} imperial={false} onActivate={() => {}} onComplete={onComplete}
        onDelete={() => {}} onReload={() => {}} />
    </MemoryRouter>,
  );
  return onComplete;
}

describe("completing a goal", () => {
  it("is a button on a goal still being worked toward", () => {
    const onComplete = card(goal);
    fireEvent.click(screen.getByRole("button", { name: "Complete" }));
    expect(onComplete).toHaveBeenCalledWith(goal);
  });

  it("shows a done goal as completed, with nothing left to complete", () => {
    card({ ...goal, is_active: false, completed_at: "2026-11-08" });
    expect(screen.getByText(/Completed ·/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Complete" })).toBeNull();
  });

  // A finished plan still offered its days, intensity and an Edit button, as
  // if it could be trained differently after the fact.
  it("offers nothing of a done goal's plan to edit", () => {
    const race = { id: 8, goal_type: "event", event_name: "A Race", event_sport: "running",
      days_per_week: 4, plan_intensity: 1.0, is_active: false };
    card(race);
    expect(screen.getByRole("button", { name: "Edit" })).toBeTruthy();
    expect(screen.getByText("Workout days per week")).toBeTruthy();
    cleanup();
    for (const g of [{ ...race, completed_at: "2026-11-08" },
                     { id: 9, goal_type: "fitness", event_sport: "running", days_per_week: 4,
                       is_active: false, completed_at: "2026-11-08" }]) {
      card(g);
      expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
      expect(screen.queryByText("Workout days per week")).toBeNull();
      expect(screen.queryByText("Intensity")).toBeNull();
      cleanup();
    }
  });
});
