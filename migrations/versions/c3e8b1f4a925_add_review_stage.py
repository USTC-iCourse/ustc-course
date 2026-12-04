"""record when a review was written relative to taking the course (#65)

``reviews.stage`` says whether the reviewer had not taken the course (1), had
taken it but not yet received the grade (2), or had received the grade (3).
``review_history.stage`` keeps the same value in each history snapshot.

Both columns are nullable and have no default: every existing review keeps
NULL, which the application shows as "not stated".  The change is purely
additive, so the code before this revision runs unchanged against the new
schema.

Revision ID: c3e8b1f4a925
Revises: 7a2f4c9e1d38
Create Date: 2026-12-04 12:00:00.000000

"""

import sqlalchemy as sa
from alembic import op

revision = 'c3e8b1f4a925'
down_revision = '7a2f4c9e1d38'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('reviews', sa.Column('stage', sa.SmallInteger(), nullable=True))
    op.add_column('review_history', sa.Column('stage', sa.SmallInteger(), nullable=True))


def downgrade():
    op.drop_column('review_history', 'stage')
    op.drop_column('reviews', 'stage')
