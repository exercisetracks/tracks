# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A race plan's intensity is set on the phone or on the web, and each must
see the other's: the slider is the same choice in both places."""
from datetime import date, timedelta

from .helpers import Phone, latest, pull_all, push, setup_admin

A = Phone("000000000000000a")


def _goal(client, h):
    c = A.change("goal", goal_type="event", event_name="10K", event_sport="running",
                 event_distance_meters=10_000.0, event_date=str(date.today() + timedelta(days=60)))
    assert push(client, h, c)["results"][0]["status"] == "applied"
    return c["uid"]


def _goal_id(client, h):
    return client.get("/coaching/goals", headers=h).json()[0]["id"]


def test_an_intensity_set_on_the_phone_reaches_the_web(client, user, db):
    h = setup_admin(client)
    goal = _goal(client, h)
    rp = A.change("race_plan", goal_uid=goal, intensity=1.06)
    res = push(client, h, rp)
    assert res["results"][0]["status"] == "applied", res
    plan = client.get(f"/coaching/goals/{_goal_id(client, h)}/race-plan", headers=h).json()
    assert plan["intensity"] == 1.06


def test_an_intensity_set_on_the_web_reaches_the_phone(client, user, db):
    h = setup_admin(client)
    _goal(client, h)
    gid = _goal_id(client, h)
    client.get(f"/coaching/goals/{gid}/race-plan", headers=h)
    _, page = pull_all(client, h)
    r = client.patch(f"/coaching/goals/{gid}/race-plan", headers=h, json={"intensity": 0.95})
    assert r.status_code == 200, r.text
    changes, _ = pull_all(client, h, since=page["next"])
    plans = [c for c in changes if c["entity"] == "race_plan"]
    assert plans, changes
    assert latest(changes, "race_plan", plans[-1]["uid"])["fields"]["intensity"][0] == 0.95
