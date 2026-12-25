# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Directions: BRouter's answer → steps, the refusals before it is asked, and
`POST /maps/route/directions` end to end with BRouter stubbed.

The step builder is held to spec/fixtures/navigation.json, which the phone's
port replays too; a change here that moves a golden moves the phone's
directions away from the server's until the port follows.
"""

import copy
import gzip
import json
import math
from pathlib import Path

import mapbox_vector_tile
import pytest
from pmtiles.tile import Compression, TileType, zxy_to_tileid
from pmtiles.writer import write
from shapely.geometry import box

from app.config import settings
from app.services import brouter_downloader, region_registry
from app.services.navigation import directions as nav
from app.services.navigation import closed_areas, names
from app.services.navigation.steps import build_document

FIXTURES = json.loads(Path("/spec/fixtures/navigation.json").read_text())
CASES = FIXTURES["cases"]
NAMED = FIXTURES["names"]
# Public ground the fixtures were recorded over (the Dolomites).
AREA = box(11.9, 46.4, 12.3, 46.7)
CORTINA, PASSO_GIAU = [12.136, 46.540], [12.054, 46.483]


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_every_recorded_answer_makes_the_golden_document(case):
    """The phone checks its port against these same documents; drift here
    is the server and phone giving different directions for one route."""
    doc = json.loads(json.dumps(build_document(case["brouter"], case["mode"])))
    assert doc == case["expected"]


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_the_steps_cover_the_route_from_departure_to_arrival(case):
    """A step list that skips a stretch, or counts one twice, gives a
    'continue for 2 km' that is wrong on the road."""
    doc = build_document(case["brouter"], case["mode"])
    steps = doc["steps"]
    assert steps[0]["maneuver"]["type"] == "depart" and steps[0]["at"] == 0
    assert steps[-1]["maneuver"]["type"] == "arrive"
    assert steps[-1]["at"] == len(doc["geometry"]["coordinates"]) - 1
    assert [s["at"] for s in steps] == sorted(s["at"] for s in steps)
    total = sum(s["distance_m"] for s in steps)
    assert abs(total - doc["summary"]["distance_m"]) <= 0.05 * len(steps)


def test_a_roundabout_says_which_exit_and_which_way_round():
    doc = build_document(CASES[0]["brouter"], "car")
    roundabout = next(s for s in doc["steps"] if s["maneuver"]["type"] == "roundabout")
    assert roundabout["maneuver"]["exit"] == 3
    assert roundabout["maneuver"]["clockwise"] is False


def test_beeline_and_end_hints_are_not_steps():
    """BRouter's beeline hint is its own state, not something to do, and a
    hint on either end would double the depart or arrive this builder adds."""
    hand = next(c for c in CASES if c["name"] == "hand-made edge rules")
    types = [s["maneuver"]["type"] for s in build_document(hand["brouter"], "car")["steps"]]
    assert types == ["depart", "roundabout", "arrive"]


def test_an_answer_without_times_has_no_step_durations_but_keeps_the_total():
    hand = next(c for c in CASES if c["name"] == "hand-made edge rules")
    doc = build_document(hand["brouter"], "car")
    assert all("duration_s" not in s for s in doc["steps"])
    assert doc["summary"]["duration_s"] == 60.0


def test_the_arrival_leaves_on_no_road_and_steps_do_not_share_one():
    """Street names are written into each step's road afterwards; a road
    shared between steps would name every step after the last one written."""
    doc = build_document(CASES[0]["brouter"], "car")
    assert doc["steps"][-1]["road"] is None
    roads = [s["road"] for s in doc["steps"] if s["road"]]
    assert len({id(r) for r in roads}) == len(roads)


# ── Street names ───────────────────────────────────────────────────────────


def _case(name):
    return next(c for c in CASES if c["name"] == name)


@pytest.mark.parametrize("golden", NAMED, ids=[g["case"] for g in NAMED])
def test_every_step_is_named_as_the_golden_says(golden):
    """The phone names its offline steps with a port of this matcher; the
    two must agree on every step of the same route."""
    doc = copy.deepcopy(_case(golden["case"])["expected"])
    picks = names.samples(doc)
    assert [[k, round(x, 7), round(y, 7), round(b, 3)] for k, x, y, b in picks] == golden["samples"]
    names.assign(doc, picks, lambda lng, lat: golden["lines"])
    got = [None if s["road"] is None else {"name": s["road"]["name"], "ref": s["road"]["ref"]}
           for s in doc["steps"]]
    assert got == golden["expected"]


def test_a_crossing_street_or_one_out_of_reach_never_names_a_step():
    golden = NAMED[0]
    names_given = {e["name"] for e in golden["expected"] if e}
    assert not any(n and (n.startswith("Crossing") or n == "Far Parallel Road") for n in names_given)


def test_an_unnamed_road_nearer_than_a_named_one_leaves_the_step_unnamed():
    """Otherwise a service road beside a high street is announced as the
    high street, and the driver turns a block late."""
    golden = NAMED[0]
    assert golden["expected"][2] == {"name": None, "ref": None}


def test_a_road_with_a_ref_and_no_name_keeps_its_ref():
    assert NAMED[0]["expected"][1] == {"name": None, "ref": "A1"}


def test_steps_that_only_go_straight_on_are_folded_as_the_golden_says():
    """The phone folds its offline steps with a port of this."""
    golden = FIXTURES["continuations"]
    doc = {"steps": copy.deepcopy(golden["steps"])}
    names.drop_continuations(doc)
    assert doc["steps"] == golden["expected"]
    assert len(golden["expected"]) < len(golden["steps"])


def _step(kind, name, ref=None, distance=100.0, duration=10.0, road_class="residential"):
    return {"maneuver": {"type": kind}, "at": 0, "distance_m": distance, "duration_s": duration,
            "road": {"class": road_class, "surface": None, "name": name, "ref": ref}}


def test_straight_on_along_the_same_road_is_one_step_with_both_lengths():
    """'Turn right onto Main Street', then 230 m on 'Continue straight onto
    Main Street': the second tells nobody anything."""
    doc = {"steps": [_step("depart", "High Street"), _step("turn_right", "Main Street", distance=230.0),
                     _step("straight", "Main Street", distance=4500.0, duration=300.0),
                     _step("arrive", None, distance=0.0, duration=0.0)]}
    names.drop_continuations(doc)
    assert [s["maneuver"]["type"] for s in doc["steps"]] == ["depart", "turn_right", "arrive"]
    assert doc["steps"][1]["distance_m"] == 4730.0 and doc["steps"][1]["duration_s"] == 310.0


def test_straight_onto_another_road_or_an_unnamed_one_is_kept():
    """Straight across onto a new name is an instruction; two unnamed tracks
    in a row may be two different tracks."""
    doc = {"steps": [_step("depart", "High Street"), _step("straight", "Low Street"),
                     _step("turn_left", None, road_class="track"), _step("straight", None, road_class="track"),
                     _step("turn_left", "Main Street"), _step("keep_left", "Main Street")]}
    names.drop_continuations(doc)
    assert len(doc["steps"]) == 6


EXTENT = 4096


def _write_roads(path, lines, layer="roads"):
    """A real z14 archive holding `lines` in `layer`, each written whole
    into every tile its box touches, as tiles carry a buffer."""
    z = names.NAME_ZOOM
    k = 1 << z

    def fxy(lng, lat):
        return ((lng + 180.0) / 360.0 * k,
                (1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * k)

    tiles: dict = {}
    for line in lines:
        pts = [fxy(c[0], c[1]) for c in line["coords"]]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        for x in range(int(min(xs)), int(max(xs)) + 1):
            for y in range(int(min(ys)), int(max(ys)) + 1):
                wkt = ", ".join(f"{round((px - x) * EXTENT)} {round((py - y) * EXTENT)}" for px, py in pts)
                props = {key: line[key] for key in ("name", "ref", "kind") if line.get(key)}
                tiles.setdefault(zxy_to_tileid(z, x, y), []).append(
                    {"geometry": f"LINESTRING ({wkt})", "properties": props})
    with write(str(path)) as w:
        for tid in sorted(tiles):
            w.write_tile(tid, gzip.compress(mapbox_vector_tile.encode(
                [{"name": layer, "features": tiles[tid]}], default_options={"y_coord_down": True}), mtime=0))
        w.finalize({"tile_type": TileType.MVT, "tile_compression": Compression.GZIP,
                    "min_lon_e7": -1800000000, "min_lat_e7": -850000000,
                    "max_lon_e7": 1800000000, "max_lat_e7": 850000000,
                    "center_lon_e7": 0, "center_lat_e7": 0, "center_zoom": 0},
                   {"name": "roads", "format": "pbf"})
    return path


def test_steps_are_named_from_the_areas_tiles(tmp_path):
    """The golden lines, written into real tiles: decoding, the tile lookup
    and the tile buffer must give the same names the lines did."""
    golden = NAMED[0]
    rail = {"name": "Railway Beside", "ref": None, "kind": "rail",
            "coords": [[c[0], c[1] + 0.5 / names._M_PER_DEG]
                       for c in _case(golden["case"])["expected"]["geometry"]["coordinates"][:40]]}
    archive = _write_roads(tmp_path / "basemap.pmtiles", golden["lines"] + [rail])
    doc = copy.deepcopy(_case(golden["case"])["expected"])
    names.name_steps(doc, [(archive, "roads"), (tmp_path / "missing.pmtiles", "trails")])
    got = [None if s["road"] is None else {"name": s["road"]["name"], "ref": s["road"]["ref"]}
           for s in doc["steps"]]
    assert got == golden["expected"]


def test_with_no_tiles_the_steps_are_left_unnamed(tmp_path):
    doc = copy.deepcopy(CASES[0]["expected"])
    names.name_steps(doc, [(tmp_path / "missing.pmtiles", "roads")])
    assert doc == CASES[0]["expected"]


# ── Refusals ───────────────────────────────────────────────────────────────


@pytest.fixture
def covered(monkeypatch):
    area = {"geom": AREA}
    monkeypatch.setattr(region_registry, "coverage", lambda *a, **k: area["geom"])
    return area


def _refusal(stops, mode="car"):
    with pytest.raises(nav.Refused) as e:
        nav.check(stops, mode)
    return e.value


def test_a_route_longer_than_500_km_is_refused_before_brouter_is_asked(covered):
    """BRouter in 256 MB runs out of memory on a long car route after a
    minute of searching; the cap answers at once instead."""
    r = _refusal([[0.0, 0.0], [4.6, 0.0]])
    assert r.code == "too_far" and r.status == 422


def test_the_cap_counts_every_leg_not_the_distance_between_the_ends(covered):
    """Out and back is 0 km end to end and 560 km of road."""
    r = _refusal([[0.0, 0.0], [2.52, 0.0], [0.0, 0.0]])
    assert r.code == "too_far"


def test_a_stop_outside_every_downloaded_area_is_refused(covered):
    r = _refusal([CORTINA, [12.5, 46.5]])
    assert r.code == "outside_areas"


def test_with_no_area_downloaded_directions_are_refused(covered):
    covered["geom"] = None
    assert _refusal([CORTINA, PASSO_GIAU]).code == "outside_areas"


@pytest.mark.parametrize("mode", ["walking", "trekking", ""])
def test_a_mode_tracks_does_not_offer_is_refused(covered, mode):
    r = _refusal([CORTINA, PASSO_GIAU], mode)
    assert r.code == "unknown_mode" and r.status == 400


@pytest.mark.parametrize("stops", [None, [CORTINA], [CORTINA, ["a", "b"]], [CORTINA, [12.0, 95.0]],
                                   [CORTINA] * 26])
def test_stops_that_are_not_a_route_are_refused(covered, stops):
    assert _refusal(stops).code == "bad_stops"


def test_stops_inside_an_area_pass(covered):
    assert nav.check([CORTINA, PASSO_GIAU], "hiking") == [CORTINA, PASSO_GIAU]


# ── The endpoint ───────────────────────────────────────────────────────────


@pytest.fixture
def headers(client):
    resp = client.post("/auth/setup", json={
        "username": "admin", "name": "Admin", "password": "testpass123",
        "enable_garmin_sync": False,
    })
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


@pytest.fixture
def brouter(monkeypatch, tmp_path):
    """BRouter answering from the recorded fixtures, by profile; every
    request it saw is kept. No cells are fetched and no tiles are read: the
    map data is an empty directory."""
    monkeypatch.setattr(settings, "map_data_dir", str(tmp_path))
    fetched = []
    monkeypatch.setattr(brouter_downloader, "ensure_segments", lambda bbox: fetched.append(bbox) or [])
    seen = []
    answers = {"tracks-car": CASES[0], "tracks-mtb": CASES[2], "tracks-hiking": CASES[3],
               "tracks-overland": CASES[4]}
    state = {"text": None}

    def fetch(params: dict):
        params = {k: str(v) for k, v in params.items()}
        seen.append(params)
        if state["text"] is not None:
            return 400, state["text"]
        return 200, json.dumps(answers[params["profile"]]["brouter"])

    monkeypatch.setattr(nav, "_fetch", fetch)
    return {"seen": seen, "state": state, "fetched": fetched}


def test_directions_come_back_as_the_document(client, headers, covered, brouter):
    resp = client.post("/maps/route/directions", headers=headers,
                       json={"stops": [CORTINA, PASSO_GIAU], "mode": "car"})
    assert resp.status_code == 200, resp.text
    assert resp.json() == CASES[0]["expected"]
    sent = brouter["seen"][0]
    assert sent["profile"] == "tracks-car" and sent["timode"] == "2"
    assert sent["lonlats"] == "12.136000,46.540000|12.054000,46.483000"


def test_missing_routing_cells_are_fetched_around_the_stops_first(client, headers, covered, brouter):
    """An installed area need not hold the cell its route crosses into."""
    client.post("/maps/route/directions", headers=headers,
                json={"stops": [CORTINA, PASSO_GIAU], "mode": "car"})
    (w, s, e, n), = brouter["fetched"]
    assert w < PASSO_GIAU[0] and s < PASSO_GIAU[1] and e > CORTINA[0] and n > CORTINA[1]


def test_each_mode_asks_for_its_own_profile(client, headers, covered, brouter):
    resp = client.post("/maps/route/directions", headers=headers,
                       json={"stops": [CORTINA, PASSO_GIAU], "mode": "mtb"})
    assert resp.status_code == 200, resp.text
    assert brouter["seen"][0]["profile"] == "tracks-mtb"
    assert resp.json()["mode"] == "mtb"


def test_overland_opens_4x4_tracks_only_when_asked(client, headers, covered, brouter):
    for options in (None, {"allow_4x4": True}):
        client.post("/maps/route/directions", headers=headers,
                    json={"stops": [CORTINA, PASSO_GIAU], "mode": "overland", "options": options})
    assert "profile:allow_4x4" not in brouter["seen"][0]
    assert brouter["seen"][1]["profile:allow_4x4"] == "1"


def test_a_refusal_carries_a_code_the_client_can_act_on(client, headers, covered, brouter):
    resp = client.post("/maps/route/directions", headers=headers,
                       json={"stops": [CORTINA, [12.5, 46.5]], "mode": "car"})
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "outside_areas"
    assert brouter["seen"] == []


def test_brouters_own_error_text_is_not_passed_on(client, headers, covered, brouter):
    """BRouter's failures name the server's datafile paths."""
    brouter["state"]["text"] = "from-position not mapped in existing datafile /srv/segments4/E10_N45.rd5"
    resp = client.post("/maps/route/directions", headers=headers,
                       json={"stops": [CORTINA, PASSO_GIAU], "mode": "car"})
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "no_route"
    assert "segments4" not in resp.text


def test_a_hike_is_priced_by_tobler_for_someone_with_no_hikes(client, headers, covered, brouter):
    resp = client.post("/maps/route/directions", headers=headers,
                       json={"stops": [CORTINA, [12.0469, 46.5375]], "mode": "hiking"})
    assert resp.status_code == 200, resp.text
    summary = resp.json()["summary"]
    assert summary["duration_source"] == "tobler"
    assert summary["duration_s"] != CASES[3]["expected"]["summary"]["duration_s"]


def test_a_drive_keeps_brouters_time(client, headers, covered, brouter):
    resp = client.post("/maps/route/directions", headers=headers,
                       json={"stops": [CORTINA, PASSO_GIAU], "mode": "car"})
    assert resp.json()["summary"]["duration_source"] == "brouter"


def test_the_phone_is_sent_the_same_pace_models(client, headers):
    """The phone prices offline routes with these; without them its times
    would differ from the server's for the same route."""
    resp = client.get("/maps/route/pace", headers=headers)
    assert resp.status_code == 200
    assert resp.json() == {"hiking": {"source": "tobler", "ratio": 1.0, "bins": []},
                           "cycling": None, "mtb": None}


# ── Land closed to bikes ───────────────────────────────────────────────────

# Invented parcels in the fixture area. The wilderness lies between the two
# stops; the far one is outside every route's corridor.
WILDERNESS = {"name": "Example Peak Wilderness", "boundary": "protected_area",
              "protection_title": "Wilderness Area"}
PARK = {"name": "Example National Park", "boundary": "national_park",
        "operator": "National Park Service"}


def _parcels(root, *parcels):
    path = Path(root) / "regions" / "1" / "parcels.ndjson"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as fh:
        for i, (tags, (w, s, e, n)) in enumerate(parcels):
            ring = [[w, s], [e, s], [e, n], [w, n], [w, s]]
            fh.write(json.dumps({"id": f"r{i}", "properties": tags,
                                 "geometry": {"type": "Polygon", "coordinates": [ring]}}) + "\n")


@pytest.mark.parametrize("tags, kind", [
    (WILDERNESS, "wilderness"),
    (PARK, "national_park"),
    ({**WILDERNESS, "bicycle": "yes"}, None),
    ({"name": "Example Wilderness Study Area", "boundary": "protected_area"}, None),
    ({"name": "Example National Monument", "boundary": "national_park"}, None),
    ({"name": "Example National Forest", "boundary": "protected_area"}, None),
])
def test_wilderness_and_national_parks_are_closed_to_bikes_and_nothing_else(tags, kind):
    """A study area is not wilderness yet, and a monument or a national forest
    is open to bikes: closing them would refuse legal rides."""
    assert closed_areas.closed_kind(tags) == kind


def test_closed_land_is_clipped_to_the_routes_corridor(brouter):
    _parcels(settings.map_data_dir, (WILDERNESS, (12.07, 46.49, 12.12, 46.53)),
             (PARK, (11.0, 46.0, 13.5, 47.5)), (WILDERNESS, (14.0, 46.0, 14.1, 46.1)))
    found = closed_areas.areas((12.054, 46.483, 12.136, 46.540))
    assert sorted(a["kind"] for a in found) == ["national_park", "wilderness"]
    park = next(a for a in found if a["kind"] == "national_park")
    w, s, e, n = park["geom"].bounds
    assert w >= 12.054 - closed_areas.CORRIDOR_DEG - 1e-9 and e <= 12.136 + closed_areas.CORRIDOR_DEG + 1e-9


def test_a_polygon_is_sent_as_brouter_reads_one():
    """An even count of numbers is an absolute no-go to BRouter; an odd one
    would read the last as a weight and let routes through."""
    from shapely.geometry import box as shp_box
    text = closed_areas.polygons_param([{"geom": shp_box(12.0, 46.0, 12.1, 46.1)}] * 2)
    rings = text.split("|")
    assert len(rings) == 2
    assert all(len(r.split(",")) % 2 == 0 for r in rings)
    assert rings[0].split(",")[:2] != rings[0].split(",")[-2:]


def test_an_mtb_route_is_kept_out_of_closed_land(client, headers, covered, brouter):
    _parcels(settings.map_data_dir, (WILDERNESS, (12.07, 46.49, 12.12, 46.53)))
    resp = client.post("/maps/route/directions", headers=headers,
                       json={"stops": [CORTINA, PASSO_GIAU], "mode": "mtb"})
    assert resp.status_code == 200, resp.text
    assert brouter["seen"][0]["polygons"].count(",") == 7


def test_other_modes_are_not_kept_out_of_wilderness(client, headers, covered, brouter):
    """Hikers may walk there; cyclists' roads skirt it already."""
    _parcels(settings.map_data_dir, (WILDERNESS, (12.07, 46.49, 12.12, 46.53)))
    client.post("/maps/route/directions", headers=headers,
                json={"stops": [CORTINA, PASSO_GIAU], "mode": "car"})
    assert "polygons" not in brouter["seen"][0]


def test_a_ride_to_a_stop_inside_wilderness_is_refused_by_name(client, headers, covered, brouter):
    """BRouter drops a polygon that holds a stop, and would route the whole
    way across the wilderness."""
    _parcels(settings.map_data_dir, (WILDERNESS, (12.04, 46.47, 12.07, 46.50)))
    resp = client.post("/maps/route/directions", headers=headers,
                       json={"stops": [CORTINA, PASSO_GIAU], "mode": "mtb"})
    assert resp.status_code == 422
    assert resp.json()["detail"] == {"code": "closed_to_bikes",
                                     "message": "Bikes are not allowed in Example Peak Wilderness"}
    assert brouter["seen"] == []


def test_a_ride_with_no_way_around_closed_land_says_so(client, headers, covered, brouter):
    _parcels(settings.map_data_dir, (WILDERNESS, (12.07, 46.49, 12.12, 46.53)))
    brouter["state"]["text"] = "last wpt in restricted area"
    resp = client.post("/maps/route/directions", headers=headers,
                       json={"stops": [CORTINA, PASSO_GIAU], "mode": "mtb"})
    assert resp.json()["detail"]["code"] == "closed_to_bikes"


def test_directions_need_a_signed_in_user(client, headers, covered, brouter):
    """After setup, that is: before it the whole server answers 503."""
    resp = client.post("/maps/route/directions", json={"stops": [CORTINA, PASSO_GIAU], "mode": "car"})
    assert resp.status_code == 401


def test_the_golden_tile_still_reads_as_recorded():
    """The `tiles` golden is what this decoder read; the phone's MVT reader is
    held to it. A decoder upgrade that reads it differently would leave the
    phone matching a server that no longer exists."""
    import base64

    golden = FIXTURES["tiles"]
    data = base64.b64decode(golden["tile"])
    lines = names._tile_lines(data, "roads", golden["z"], golden["x"], golden["y"])
    assert [{"name": ln["name"], "ref": ln["ref"], "coords": ln["coords"], "bbox": list(ln["bbox"])}
            for ln in lines] == golden["lines"]


def _ring_case(name):
    return next(c for c in FIXTURES["cases"] if c["name"] == name)


@pytest.mark.parametrize("name", ["straight on through a roundabout",
                                  "straight on through a roundabout driven clockwise"])
def test_a_roundabout_taken_straight_on_reads_straight_on(name):
    """BRouter's angle for a roundabout is the turning round the ring, about
    -180 for a road that carries straight on; read as the turn, it drew a
    driver going straight on as turning off left. The document measures the
    road out against the road in instead, and keeps the exit positive even
    where BRouter signs it for a ring driven clockwise."""
    step = next(s for s in build_document(_ring_case(name)["brouter"], "car")["steps"]
                if s["maneuver"]["type"] == "roundabout")
    assert step["maneuver"]["exit"] == 2
    assert step["maneuver"]["angle"] == 0


def test_a_roundabout_whose_ring_is_not_tagged_has_no_angle():
    """Without the ring's tags there is no honest turn to give, and BRouter's
    number would mislead; the icon spaces the exit by its count instead."""
    step = next(s for s in build_document(_ring_case("hand-made edge rules")["brouter"], "car")["steps"]
                if s["maneuver"]["type"] == "roundabout")
    assert "angle" not in step["maneuver"]
