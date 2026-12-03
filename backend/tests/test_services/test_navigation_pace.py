# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Expected travel time from the person's own pace (navigation.pace and
navigation.pace_model).

The pricing is held to spec/fixtures/navigation.json, which the phone's port
replays, so a route's time offline is the time it was online. The model is
built from activities in the database: which ones count, and how much is
enough, decide whether a person sees their own times or a stranger's.
"""

import copy
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.models.activity import Activity, DataPoint
from app.services.navigation import pace, pace_model

FIXTURES = json.loads(Path("/spec/fixtures/navigation.json").read_text())
CASES = {c["name"]: c for c in FIXTURES["cases"]}


@pytest.mark.parametrize("golden", FIXTURES["pace"],
                         ids=[f'{g["case"]}, {g["model"]["source"]}' for g in FIXTURES["pace"]])
def test_every_recorded_route_is_priced_as_the_golden_says(golden):
    """The phone prices its offline routes with a port of this; a route
    must take as long offline as it did online."""
    case = CASES[golden["case"]]
    doc = copy.deepcopy(case["expected"])
    pace.apply(doc, case["brouter"], golden["model"])
    assert doc["summary"]["duration_s"] == golden["expected"]["duration_s"]
    assert doc["summary"]["duration_source"] == golden["expected"]["duration_source"]
    assert [s["duration_s"] for s in doc["steps"]] == golden["expected"]["steps"]


@pytest.mark.parametrize("golden", FIXTURES["profiles"],
                         ids=[f'{g["mode"]}, {(g["model"] or {}).get("source", "fallback")}' for g in FIXTURES["profiles"]])
def test_a_saved_tracks_profile_is_priced_as_the_golden_says(golden):
    """The phone prices its tracks offline from the same profile; a track
    must show the same time on both."""
    assert pace.profile_seconds(golden["points"], golden["mode"], golden["model"]) == golden["expected"]


def test_a_track_whose_sport_has_no_pace_gets_no_time(db, user):
    """A run priced at a hiker's pace would be a wrong number shown as a
    right one."""
    profile = {"points": FIXTURES["profiles"][0]["points"]}
    assert pace.expected_for_track(db, user.id, "running", profile) is None
    assert pace.expected_for_track(db, user.id, "generic", profile) is None
    assert pace.expected_for_track(db, user.id, "hiking", None) is None


def test_a_track_is_priced_for_its_sport_with_the_fallback_without_activities(db, user):
    profile = {"points": FIXTURES["profiles"][0]["points"]}
    hike = pace.expected_for_track(db, user.id, "walking", profile)
    assert hike["mode"] == "hiking" and hike["duration_source"] == "tobler"
    ride = pace.expected_for_track(db, user.id, "mountain_biking", profile)
    assert ride["mode"] == "mtb" and ride["duration_source"] == "typical"
    assert ride["duration_s"] < hike["duration_s"]


def test_the_generic_curves_are_the_goldens():
    for mode, grade, expected, b in FIXTURES["curves"]:
        assert round(pace.generic_pace(mode, grade), 9) == expected
        assert pace.grade_bin(mode, grade) == b


def test_a_hiker_is_fastest_a_little_downhill():
    """Tobler's peak, at -5 %: steeper descents are slower again."""
    paces = {g: pace.generic_pace("hiking", g / 100) for g in range(-20, 21)}
    assert min(paces, key=paces.get) == -5
    assert paces[-20] > paces[-5] and paces[20] > paces[0]


def test_a_rider_slows_on_climbs_and_is_held_to_a_top_speed_on_descents():
    flat = pace.generic_pace("cycling", 0.0)
    assert pace.generic_pace("cycling", 0.08) > 2 * flat
    assert pace.generic_pace("cycling", -0.2) == pytest.approx(1 / 13.9)
    assert pace.generic_pace("mtb", 0.0) > flat


def test_without_a_model_brouters_times_stand():
    case = CASES["cycling off the main road"]
    doc = copy.deepcopy(case["expected"])
    pace.apply(doc, case["brouter"], None)
    assert doc == case["expected"]


def test_a_car_is_never_priced_from_a_persons_pace():
    case = CASES["car over a pass, through a roundabout"]
    doc = copy.deepcopy(case["expected"])
    pace.apply(doc, case["brouter"], pace.TOBLER)
    assert doc == case["expected"]


def test_a_bike_is_never_priced_slower_than_it_is_pushed():
    """Curve, ratio and terrain multiply out to 1 km/h on a steep path;
    nobody pushes a bike that slowly."""
    case = CASES["mtb on tracks and paths"]
    doc = copy.deepcopy(case["expected"])
    pace.apply(doc, case["brouter"], {"source": "your_pace", "ratio": 3.0, "bins": []})
    assert doc["summary"]["duration_s"] <= doc["summary"]["distance_m"] / pace.PUSHING_MPS + 0.1


def test_harder_hiking_ground_is_slower():
    assert pace.terrain_factor("hiking", {"sac_scale": "demanding_alpine_hiking"}) < \
        pace.terrain_factor("hiking", {"sac_scale": "mountain_hiking"}) < \
        pace.terrain_factor("hiking", {"highway": "track"})


# ── Windows of moving time ─────────────────────────────────────────────────


def _buckets(segments, start=0):
    """10 s buckets for runs of (seconds, speed m/s, grade); None speed
    leaves a gap in the recording."""
    out, k, alt = [], start, 100.0
    for secs, speed, grade in segments:
        for _ in range(int(secs // pace_model.BUCKET_S)):
            if speed is None:
                k += 1
                continue
            out.append((k, speed, alt))
            alt += speed * pace_model.BUCKET_S * grade
            k += 1
    return out


def test_a_window_measures_its_climb_over_its_distance():
    found = pace_model.windows("hiking", _buckets([(600, 1.2, 0.1)]))
    assert found
    for grade, metres, secs in found:
        assert grade == pytest.approx(0.1)
        assert metres / secs == pytest.approx(1.2)


def test_a_stop_is_not_counted_as_slow_going():
    """A lunch stop on one hike is not a slower pace on the next."""
    moving = pace_model.windows("hiking", _buckets([(300, 1.2, 0.0), (900, 0.05, 0.0), (300, 1.2, 0.0)]))
    assert sum(s for _, _, s in moving) <= 600
    assert all(m / s == pytest.approx(1.2) for _, m, s in moving)


def test_a_gap_in_the_recording_ends_a_window():
    found = pace_model.windows("hiking", _buckets([(40, 1.2, 0.0), (120, None, 0.0), (40, 1.2, 0.0)]))
    assert found == []


def _hike_buckets(flat_mps, up_mps):
    """5 km flat at `flat_mps`, then 3 km at +10 % at `up_mps`."""
    return _buckets([(5000 / flat_mps, flat_mps, 0.0), (3000 / up_mps, up_mps, 0.1)])


def test_too_little_hiking_makes_no_model():
    """Two hikes are a stranger's pace with a guess in it; Tobler is better."""
    tobler = 1 / pace.generic_pace("hiking", 0.0)
    assert pace_model.build("hiking", [_hike_buckets(tobler, 1.0)] * 2) is None


def test_the_model_learns_a_hiker_who_is_slow_uphill():
    flat = 1 / pace.generic_pace("hiking", 0.0)
    up = 1 / pace.generic_pace("hiking", 0.1) / 1.5
    model = pace_model.build("hiking", [_hike_buckets(flat, up)] * 3)
    assert model["source"] == "your_pace" and model["activities"] == 3
    ratios = dict(model["bins"])
    assert 1.0 <= ratios[0] < model["ratio"] < ratios[5] <= 1.5
    # Every bin is priced, the steepest from the nearest measured.
    top = pace.grade_bin("hiking", pace.MAX_GRADE["hiking"])
    assert sorted(ratios) == list(range(-top, top + 1))
    assert ratios[top] == ratios[5] and ratios[-top] == ratios[0]


# ── From the database ──────────────────────────────────────────────────────


def _activity(db, user, sport, sub_sport, days_ago, flat_mps, up_mps, **fields):
    start = datetime.now(timezone.utc) - timedelta(days=days_ago)
    a = Activity(user_id=user.id, sport=sport, sub_sport=sub_sport, started_at=start, **fields)
    db.add(a)
    db.flush()
    for k, speed, alt in _hike_buckets(flat_mps, up_mps):
        # Two samples a bucket, as a 5 s recording gives.
        for half in (0, 5):
            db.add(DataPoint(activity_id=a.id, speed=speed, altitude=alt,
                             recorded_at=start + timedelta(seconds=k * 10 + half)))
    db.flush()
    return a


@pytest.fixture(autouse=True)
def _empty_cache():
    pace_model._cache.clear()
    yield
    pace_model._cache.clear()


def test_with_no_activities_hiking_falls_back_to_tobler_and_bikes_to_brouter(db, user):
    assert pace_model.model_for(db, user.id, "hiking") == pace.TOBLER
    assert pace_model.model_for(db, user.id, "cycling") is None
    assert pace_model.model_for(db, user.id, "car") is None


def test_a_persons_hikes_set_their_hiking_pace(db, user):
    for d in (3, 10, 20):
        _activity(db, user, "hiking", "generic", d, 1.3, 0.7)
    model = pace_model.model_for(db, user.id, "hiking")
    assert model["source"] == "your_pace" and model["activities"] == 3


def test_rides_count_for_their_own_kind_of_cycling_only(db, user):
    """A mountain ride is not a road ride's pace, nor the other way round."""
    for d in (3, 10, 20):
        _activity(db, user, "cycling", "mountain", d, 4.0, 1.5)
    assert pace_model.model_for(db, user.id, "mtb")["activities"] == 3
    assert pace_model.model_for(db, user.id, "cycling") is None


def test_hidden_merged_and_old_activities_do_not_count(db, user):
    _activity(db, user, "hiking", "generic", 3, 1.3, 0.7)
    _activity(db, user, "hiking", "generic", 5, 1.3, 0.7)
    _activity(db, user, "hiking", "generic", 7, 1.3, 0.7, hidden=True)
    _activity(db, user, "hiking", "generic", 9, 1.3, 0.7, is_merged=True)
    _activity(db, user, "hiking", "generic", 365 * pace_model.YEARS + 30, 1.3, 0.7)
    assert pace_model.model_for(db, user.id, "hiking") == pace.TOBLER


def test_a_new_activity_rebuilds_the_model(db, user):
    for d in (3, 10):
        _activity(db, user, "hiking", "generic", d, 1.3, 0.7)
    assert pace_model.model_for(db, user.id, "hiking") == pace.TOBLER
    _activity(db, user, "hiking", "generic", 1, 1.3, 0.7)
    assert pace_model.model_for(db, user.id, "hiking")["source"] == "your_pace"


def test_one_persons_activities_never_price_anothers_route(db, user):
    from app.models.activity import User
    other = User(name="Someone Else")
    db.add(other)
    db.flush()
    for d in (3, 10, 20):
        _activity(db, other, "hiking", "generic", d, 1.3, 0.7)
    assert pace_model.model_for(db, user.id, "hiking") == pace.TOBLER


def test_the_window_grade_matches_the_route_grade_window():
    """The data and the route are measured over windows of one size, or a
    person's steep pace is priced onto gentler ground."""
    for mode in pace.PERSONAL_MODES:
        assert pace_model.WINDOW_M[mode] == 2 * pace.GRADE_HALF_WINDOW_M
