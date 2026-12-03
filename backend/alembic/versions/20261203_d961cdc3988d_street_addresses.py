# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""street addresses

Revision ID: d961cdc3988d
Revises: 155539f11e7b
Create Date: 2026-12-03 20:42:58.696307

A new table, filled per downloaded area by the map build queue's backfill
(map_builds.AREA_INDEXES), so nothing needs filling here.

Autogenerate also proposed recreating idx_imports_source; as in f551740dd90c,
that is a dev-database artefact and is left out.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = 'd961cdc3988d'
down_revision = '155539f11e7b'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('street_addresses',
    sa.Column('id', sa.BigInteger(), autoincrement=False, nullable=False),
    sa.Column('number', sa.String(), nullable=False),
    sa.Column('number_value', sa.Integer(), nullable=True),
    sa.Column('street', sa.String(), nullable=False),
    sa.Column('tokens', postgresql.ARRAY(sa.String()), nullable=False),
    sa.Column('city', sa.String(), nullable=True),
    sa.Column('postcode', sa.String(), nullable=True),
    sa.Column('lat', sa.Float(), nullable=False),
    sa.Column('lng', sa.Float(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('idx_street_addresses_tokens', 'street_addresses', ['tokens'], unique=False, postgresql_using='gin')


def downgrade() -> None:
    op.drop_index('idx_street_addresses_tokens', table_name='street_addresses', postgresql_using='gin')
    op.drop_table('street_addresses')
