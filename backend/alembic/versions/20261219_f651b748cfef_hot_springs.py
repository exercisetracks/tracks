# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""hot springs

Revision ID: f651b748cfef
Revises: 1ba0cb2236c2
Create Date: 2026-12-19 16:40:00

Data only: a spring already imported whose name says it is a hot or warm
spring gets kind_detail hot_spring, as the importers now write it
(app.services.poi_kinds says why). Without it, searching "hot springs"
would find only the springs OSM tagged as hot until each area is imported
again.
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = 'f651b748cfef'
down_revision = '1ba0cb2236c2'
branch_labels = None
depends_on = None

# A copy of poi_kinds.HOT_SPRING_SQL: a migration must keep meaning what it
# meant when it ran, whatever the module later says.
HOT_NAME = r"\m(hot|warm)\s+springs?\M"


def upgrade() -> None:
    op.get_bind().execute(sa.text(
        "UPDATE poi_search SET kind_detail = 'hot_spring' "
        "WHERE lower(kind) = 'spring' AND kind_detail IS DISTINCT FROM 'geyser' "
        "AND kind_detail IS DISTINCT FROM 'hot_spring' AND name ~* :pattern"
    ), {"pattern": HOT_NAME})


def downgrade() -> None:
    # The detail each row had before (GNIS's "Spring", OSM's "spring", or
    # none) was not kept, and nothing older reads hot_spring as anything but
    # a spring, so the rows are left as they are.
    pass
