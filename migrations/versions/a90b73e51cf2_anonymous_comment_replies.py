"""Add per-review anonymous identities and exact comment reply targets."""

from alembic import op
import sqlalchemy as sa

revision = 'a90b73e51cf2'
down_revision = 'c3e8b1f4a925'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'review_comment_aliases',
        sa.Column('review_id', sa.Integer, sa.ForeignKey('reviews.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('author_id', sa.Integer, sa.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('number', sa.Integer, nullable=False),
        sa.UniqueConstraint('review_id', 'number', name='uq_review_comment_alias_number'),
    )
    for table in ('review_comments', 'review_comment_history'):
        op.add_column(table, sa.Column('anonymous_number', sa.Integer, nullable=True))
        op.add_column(table, sa.Column('reply_to_id', sa.Integer, nullable=True))


def downgrade():
    # Older templates show the account name for every comment.
    anonymous = op.get_bind().execute(sa.text(
        'SELECT 1 FROM review_comments WHERE anonymous_number IS NOT NULL LIMIT 1'
    )).first()
    if anonymous:
        raise RuntimeError('Downgrade would reveal anonymous comment authors.')
    for table in ('review_comments', 'review_comment_history'):
        op.drop_column(table, 'reply_to_id')
        op.drop_column(table, 'anonymous_number')
    op.drop_table('review_comment_aliases')
