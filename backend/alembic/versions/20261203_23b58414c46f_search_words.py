# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""search words

Revision ID: 23b58414c46f
Revises: d961cdc3988d
Create Date: 2026-12-03 21:33:23.193883

The words of every place and street name, for correcting a typed search
(app.services.search_words). Filled from poi_search and the street tables by
the map build queue, so nothing needs filling here.

Autogenerate also proposed recreating idx_imports_source; as in f551740dd90c,
that is a dev-database artefact and is left out.
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = '23b58414c46f'
down_revision = 'd961cdc3988d'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('search_words',
    sa.Column('word', sa.Text(), nullable=False),
    sa.Column('folded', sa.Text(), nullable=False),
    sa.Column('places', sa.Integer(), nullable=False),
    sa.Column('streets', sa.Integer(), nullable=False),
    sa.PrimaryKeyConstraint('word')
    )
    op.create_index('idx_search_words_folded_prefix', 'search_words', ['folded'], unique=False, postgresql_ops={'folded': 'text_pattern_ops'})
    op.create_index('idx_search_words_folded_trgm', 'search_words', ['folded'], unique=False, postgresql_using='gin', postgresql_ops={'folded': 'gin_trgm_ops'})


def downgrade() -> None:
    op.drop_index('idx_search_words_folded_trgm', table_name='search_words', postgresql_using='gin', postgresql_ops={'folded': 'gin_trgm_ops'})
    op.drop_index('idx_search_words_folded_prefix', table_name='search_words', postgresql_ops={'folded': 'text_pattern_ops'})
    op.drop_table('search_words')
