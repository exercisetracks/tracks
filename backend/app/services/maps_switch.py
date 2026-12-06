# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Whether this server has maps turned on: the one answer every map job reads.

`map_enabled` is a setting of each account, but what it turns on is the
server's. The planet basemap, the elevation and the long trails are downloaded
once and served to every account. So the switch is an admin's: the server's
maps are on while an admin has them on, and every account uses them then. A
member's own `map_enabled` changes nothing (PATCH /me/settings refuses to
change it, and a value a phone syncs in is not read here), because what the
switch spends is the server's disk and bandwidth, gigabytes of them, and that
is the admin's to decide (auth.require_admin says the same for areas).

Each job used to read `UserSettings` `.first()`: one row, in whatever order
Postgres happens to keep them. An UPDATE writes a new version of a row, so once
the admin saved any setting, the row read first could be another account's,
and the monthly long-trail refresh, the startup recovery and the basemap reset
each went by that account's switch: on a server with a second account, the
trails stopped refreshing. One query here, so none of them can disagree with
the switch that started the downloads.
"""

from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models.activity import User
from app.models.user_settings import UserSettings


def maps_on(db: Session | None = None) -> bool:
    """Whether an admin has turned maps on. Opens a session of its own when
    given none: the refresh thread and startup ask from outside any request."""
    if db is None:
        with SessionLocal() as own:
            return maps_on(own)
    on = (
        db.query(UserSettings.user_id)
        .join(User, User.id == UserSettings.user_id)
        .filter(UserSettings.map_enabled.is_(True), User.is_admin.is_(True))
    )
    return on.first() is not None
