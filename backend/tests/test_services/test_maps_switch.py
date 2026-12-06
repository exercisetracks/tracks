# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Whether the server's maps are on, read the same way by every map job.

The long-trail refresh, startup recovery and the basemap reset each read one
settings row, `.first()`, in no particular order. With a second account on the
server, the row read was whichever Postgres kept first, so those jobs could go
by an account that never touched the switch. The switch is an admin's: the
maps are the server's, and so is what they cost."""

from app.models.activity import User
from app.models.user_settings import UserSettings
from app.services.maps_switch import maps_on


def _account(db, name: str, maps: bool, admin: bool = False) -> UserSettings:
    u = User(name=name, is_admin=admin)
    db.add(u)
    db.flush()
    us = UserSettings(user_id=u.id, map_enabled=maps)
    db.add(us)
    db.flush()
    return us


def test_maps_are_off_until_an_admin_turns_them_on(db):
    """Nothing map-related is fetched before someone opts in."""
    assert maps_on(db) is False
    _account(db, "Admin", maps=False, admin=True)
    _account(db, "Member", maps=False)
    assert maps_on(db) is False


def test_a_members_switch_does_not_turn_the_servers_maps_on(db):
    """The switch is in every account's settings, and a phone syncs whatever
    it holds into them; PATCH refuses a member's change, but a member's phone
    can still write one. Gigabytes of the server's disk must not follow it."""
    _account(db, "Admin", maps=False, admin=True)
    _account(db, "Member", maps=True)
    assert maps_on(db) is False


def test_an_admins_switch_turns_them_on_for_everyone(db):
    _account(db, "Admin", maps=True, admin=True)
    _account(db, "Member", maps=False)
    assert maps_on(db) is True


def test_the_switch_holds_after_the_admin_saves_another_setting(db):
    """The failure itself: the admin turned maps on, a member's account was
    added, and the admin then changed their units. The UPDATE put the admin's
    row after the member's, `.first()` read the member's switch, and the
    monthly long-trail refresh stopped."""
    admin = _account(db, "Admin", maps=True, admin=True)
    _account(db, "Member", maps=False)
    admin.units = "imperial"
    db.flush()
    db.expire_all()
    assert maps_on(db) is True
    assert maps_on() is True   # in a session of its own, as the jobs ask
