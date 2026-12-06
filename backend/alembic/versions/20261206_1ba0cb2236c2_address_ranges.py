# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""address ranges

Revision ID: 1ba0cb2236c2
Revises: 23b58414c46f
Create Date: 2026-12-06 06:49:13.039375

A new table, filled per downloaded US area by the map build queue's backfill
(map_builds.AREA_INDEXES), so nothing needs filling here.

Autogenerate also proposed recreating idx_imports_source; as in d961cdc3988d,
that is a dev-database artefact and is left out.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = '1ba0cb2236c2'
down_revision = '23b58414c46f'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('address_ranges',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('street', sa.String(), nullable=False),
    sa.Column('tokens', postgresql.ARRAY(sa.String()), nullable=False),
    sa.Column('left_from', sa.Integer(), nullable=True),
    sa.Column('left_to', sa.Integer(), nullable=True),
    sa.Column('right_from', sa.Integer(), nullable=True),
    sa.Column('right_to', sa.Integer(), nullable=True),
    sa.Column('left_parity', sa.String(length=1), nullable=True),
    sa.Column('right_parity', sa.String(length=1), nullable=True),
    sa.Column('left_zip', sa.String(), nullable=True),
    sa.Column('right_zip', sa.String(), nullable=True),
    sa.Column('line', sa.String(), nullable=False),
    sa.Column('lat', sa.Float(), nullable=False),
    sa.Column('lng', sa.Float(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('idx_address_ranges_tokens', 'address_ranges', ['tokens'], unique=False, postgresql_using='gin')


def downgrade() -> None:
    op.drop_index('idx_address_ranges_tokens', table_name='address_ranges', postgresql_using='gin')
    op.drop_table('address_ranges')
