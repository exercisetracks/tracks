# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""phone route setting

A route planned on the web and sent to the phone with "Open on phone"
(models.user_settings.phone_route). Nullable and empty until one is sent, so
nothing needs backfilling.

Autogenerate also proposed recreating idx_imports_source; as in f551740dd90c,
that is a dev-database artefact and is left out.

Revision ID: 155539f11e7b
Revises: 48d2c95e4cab
Create Date: 2026-12-03 02:06:29.635193

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = '155539f11e7b'
down_revision = '48d2c95e4cab'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('user_settings', sa.Column(
        'phone_route',
        sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'),
        nullable=True,
    ))


def downgrade() -> None:
    op.drop_column('user_settings', 'phone_route')
