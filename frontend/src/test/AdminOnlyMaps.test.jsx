// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// The server's maps are an admin's to turn on, and a member is shown that
// rather than offered a switch the server refuses.
//
// Turning maps on downloads ~3.5 GB onto the server for every account, and
// the GNIS place names ~300 MB more, so the server takes either only from an
// admin (backend tests/test_api/test_admin_only_maps.py). Offered to a member
// anyway, the switch failed when flipped, and a member's setup sent the
// download on its way and was refused for it.
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";

const auth = vi.hoisted(() => ({ user: { is_admin: true } }));
vi.mock("../auth/AuthContext", () => ({ useAuth: () => auth }));
vi.mock("../api/client", () => ({ api: { updateSettings: vi.fn() } }));

import StepData from "../components/setup/StepData";
import PrivacySummarySection from "../components/settings/PrivacySummarySection";

const noop = () => {};
const draft = { mapEnabled: false, weatherEnabled: false, wildfireEnabled: false, gnisEnabled: false };

beforeEach(() => { auth.user = { is_admin: true }; });

describe("setup's data step", () => {
  it("offers an admin the server's downloads", () => {
    render(<StepData data={draft} onChange={noop} onNext={noop} onBack={noop} />);
    expect(screen.getByRole("switch", { name: "Map tiles" })).toBeTruthy();
    expect(screen.getByRole("switch", { name: "USGS POI data" })).toBeTruthy();
  });

  it("offers a member only what is their own", () => {
    render(<StepData data={draft} onChange={noop} onNext={noop} onBack={noop} admin={false} />);
    expect(screen.queryByRole("switch", { name: "Map tiles" })).toBeNull();
    expect(screen.queryByRole("switch", { name: "USGS POI data" })).toBeNull();
    expect(screen.getByRole("switch", { name: "Weather data" })).toBeTruthy();
    expect(screen.getByText(/downloaded to this server by its admin/)).toBeTruthy();
  });
});

describe("the settings' map row", () => {
  it("is a switch for an admin", () => {
    render(<PrivacySummarySection settings={{ map_enabled: true, maps_on: true }} />);
    expect(screen.getByRole("switch", { name: "Toggle Map Tiles" })).toBeTruthy();
  });

  it("is what the server has for a member, maps on", () => {
    auth.user = { is_admin: false };
    // A member's own switch is off and stays off; the admin's turned them on.
    render(<PrivacySummarySection settings={{ map_enabled: false, maps_on: true }} />);
    expect(screen.queryByRole("switch", { name: "Toggle Map Tiles" })).toBeNull();
    expect(screen.getByText(/turned on by its admin/)).toBeTruthy();
    expect(screen.getByText("On")).toBeTruthy();
  });

  it("is what the server has for a member, maps off", () => {
    auth.user = { is_admin: false };
    render(<PrivacySummarySection settings={{ map_enabled: false, maps_on: false }} />);
    expect(screen.queryByRole("switch", { name: "Toggle Map Tiles" })).toBeNull();
    expect(screen.getByText(/admin turns them on for every account/)).toBeTruthy();
  });
});
