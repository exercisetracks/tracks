// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// Notes on a drawn track or saved place: written in the sheet that opens when
// one is tapped, and carried out in a GPX export. Each case names the failure
// it guards against.
import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

const updateWaypoint = vi.fn(async (id, body) => ({ id, ...body }));
vi.mock("../api/client", () => ({
  api: { updateWaypoint: (...a) => updateWaypoint(...a) },
}));

// The marker paints on a canvas, which jsdom does not have; it is not what is tested.
vi.mock("../pages/maps/components/ItemBits", () => ({ ItemMark: () => null }));

import ItemDetail from "../pages/maps/components/ItemDetail";
import { placeGpx } from "../pages/maps/utils/mapItems";
import { formatGpx } from "../pages/maps/utils/gpx";

const PLACE = { id: 7, name: "Spring", lat: 10, lng: -150, color: "#0f172a", icon: "marker", notes: "Dry by August." };

function open(place = PLACE) {
  render(
    <MemoryRouter>
      <ItemDetail kind="place" id={place.id} places={[place]} onChanged={() => {}} onClose={() => {}} onEdit={() => {}} />
    </MemoryRouter>,
  );
  return screen.getByRole("textbox", { name: "Notes" });
}

describe("notes in the item sheet", () => {
  it("shows what was written, and saves an edit when the box is left", async () => {
    updateWaypoint.mockClear();
    const box = open();
    expect(box.value).toBe("Dry by August.");
    fireEvent.change(box, { target: { value: "Dry by August. Filter it.  " } });
    fireEvent.blur(box);
    await waitFor(() => expect(updateWaypoint).toHaveBeenCalledWith(7, { notes: "Dry by August. Filter it." }));
  });

  it("does not write when nothing changed, so tabbing through saves nothing", () => {
    updateWaypoint.mockClear();
    const box = open();
    fireEvent.blur(box);
    expect(updateWaypoint).not.toHaveBeenCalled();
  });

  it("clears the notes with an empty string, which the server reads as clear rather than leave alone", async () => {
    updateWaypoint.mockClear();
    const box = open();
    fireEvent.change(box, { target: { value: "" } });
    fireEvent.blur(box);
    await waitFor(() => expect(updateWaypoint).toHaveBeenCalledWith(7, { notes: "" }));
  });

  it("puts back what was there on Escape", () => {
    updateWaypoint.mockClear();
    const box = open();
    fireEvent.change(box, { target: { value: "oops" } });
    fireEvent.keyDown(box, { key: "Escape" });
    expect(box.value).toBe("Dry by August.");
    expect(updateWaypoint).not.toHaveBeenCalled();
  });
});

describe("notes in a GPX export", () => {
  it("carry a place's notes as its description, escaped", () => {
    expect(placeGpx({ ...PLACE, notes: "Gate <locked> & chained" })).toContain("<desc>Gate &lt;locked&gt; &amp; chained</desc>");
    expect(placeGpx({ ...PLACE, notes: null })).not.toContain("<desc>");
  });

  it("carry a track's notes as its description", () => {
    const gj = { features: [{ geometry: { coordinates: [[-150, 10], [-150.01, 10.01]] } }] };
    expect(formatGpx(gj, "Loop", { notes: "Ford is deep" })).toContain("<desc>Ford is deep</desc>");
    expect(formatGpx(gj, "Loop")).not.toContain("<desc>");
  });

  it("carry a track's sport and colour, and a place's symbol and colour, as the importer reads them back", () => {
    // backend services/gpx_import.py reads <type>, gpx_style's line colour,
    // <sym> and OsmAnd's colour; an export that left them out would come back
    // as a bare line and a plain pin.
    const gj = { features: [{ geometry: { coordinates: [[-150, 10], [-150.01, 10.01]] } }] };
    const track = formatGpx(gj, "Loop", { sport: "running", color: "#2563EB" });
    expect(track).toContain("<type>running</type>");
    expect(track).toContain("<gpx_style:color>2563eb</gpx_style:color>");
    expect(track).toContain('xmlns:gpx_style="http://www.topografix.com/GPX/gpx_style/0/2"');
    const place = placeGpx({ ...PLACE, icon: "drinking_water", color: "#0f172a" });
    expect(place).toContain("<sym>drinking_water</sym>");
    expect(place).toContain("<osmand:color>#0f172a</osmand:color>");
    expect(placeGpx({ ...PLACE, icon: "marker" })).not.toContain("<sym>");
  });
});
