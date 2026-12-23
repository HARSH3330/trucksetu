"""Remember which requirements share their "Other requirements" notes with verified truck owners (owner decision 2026-12-23).

Additive only: one boolean column, false for every existing row, because those notes were written under a promise
that they stay private. Safe with the previous API running. Downgrade drops only this column.
"""
from alembic import op
import sqlalchemy as sa
revision='20261223_37'
down_revision='20261208_36'
branch_labels=None
depends_on=None


def upgrade()->None:
    op.add_column('transport_requests',sa.Column('instructions_shared',sa.Boolean(),nullable=False,server_default='false'))


def downgrade()->None:
    op.drop_column('transport_requests','instructions_shared')
