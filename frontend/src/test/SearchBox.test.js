// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
import { describe, it, expect, vi } from "vitest";

vi.mock("@maplibre/maplibre-gl-geocoder/dist/maplibre-gl-geocoder.css", () => ({}));

import MaplibreGeocoder from "@maplibre/maplibre-gl-geocoder";
import { geocoderInput } from "../pages/maps/hooks/usePoiSearch";

// The map's search box is the geocoder control's own <input>, found through a
// property of the control. It was looked for under `_container`, a name the
// control no longer has, so after a library update nothing was found: typing
// no longer put the place card away (it covered the results) and Enter no
// longer marked every match. The real control here, not the mock the other
// search tests use, so a rename upstream fails this test rather than the map.
describe("the search box", () => {
  it("is found in the real geocoder control", () => {
    const geocoder = new MaplibreGeocoder({ forwardGeocode: async () => ({ features: [] }) }, {});
    geocoder.onAdd();
    const input = geocoderInput(geocoder);
    expect(input).not.toBeNull();
    expect(input.tagName).toBe("INPUT");
  });

  it("is nothing, not an error, for a control with no element yet", () => {
    expect(geocoderInput({})).toBeNull();
    expect(geocoderInput(null)).toBeNull();
  });
});
