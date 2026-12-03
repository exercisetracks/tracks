// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
import { describe, it, expect, vi } from "vitest";

vi.mock("@maplibre/maplibre-gl-geocoder", () => ({ default: vi.fn() }));
vi.mock("@maplibre/maplibre-gl-geocoder/dist/maplibre-gl-geocoder.css", () => ({}));
vi.mock("../api/client", () => ({ api: { searchPoi: vi.fn(() => Promise.resolve({ category: "cafes", features: [] })) } }));

import { api } from "../api/client";
import { fetchMarks, newestOnly, searchBbox } from "../pages/maps/hooks/usePoiSearch";

const view = (w, s, e, n) => ({
  getBounds: () => ({ getWest: () => w, getSouth: () => s, getEast: () => e, getNorth: () => n }),
});

// A searched category is pinned in and around the view. The request for the
// pins once asked for limit=300, which the server refuses (it caps limit at
// 50 and answers an in-view category with its own cap); the refusal was
// swallowed, and no category was ever pinned.
describe("search pins", () => {
  it("asks for the view and a quarter of it on every side", () => {
    expect(searchBbox(view(0, 10, 2, 12))).toBe("-0.5,9.5,2.5,12.5");
    expect(searchBbox(view(-179, 80, 179, 84))).toBe("-180,79,180,85");
  });

  it("asks with a limit the server accepts", async () => {
    await fetchMarks(view(0, 10, 2, 12), "cafes");
    const [query, limit, bbox, opts] = api.searchPoi.mock.calls[0];
    expect(query).toBe("cafes");
    expect(limit).toBeLessThanOrEqual(50);
    expect(bbox).toBe("-0.5,9.5,2.5,12.5");
    expect(opts).toEqual({ inView: true });
  });
});

// The geocoder shows answers in the order they arrive. A slow answer for an
// earlier, shorter query landing last put its list back under the full query.
describe("search answers", () => {
  it("an answer overtaken by a newer question shows the newer answer", async () => {
    const pending = {};
    const ask = newestOnly((q) => new Promise((resolve) => { pending[q] = resolve; }));
    const first = ask("sta");
    const second = ask("starbucks");
    pending.starbucks("for starbucks");
    pending.sta("for sta");
    expect(await second).toBe("for starbucks");
    expect(await first).toBe("for starbucks");
  });

  it("an answer still the newest is shown as it is", async () => {
    const ask = newestOnly(async (q) => `for ${q}`);
    expect(await ask("cafe")).toBe("for cafe");
  });
});
