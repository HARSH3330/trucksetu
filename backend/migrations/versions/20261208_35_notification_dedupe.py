"""In-app marketplace notifications: de-duplication key and actor (design 2026-12-08).

Additive: notifications gain a nullable dedupe_key (unique, so retries and webhook replays create one row via
INSERT ... ON CONFLICT DO NOTHING) and a nullable actor_id. Existing rows keep NULL in both; PostgreSQL unique
indexes allow many NULLs. No existing data changes.
"""
from alembic import op
import sqlalchemy as sa
revision='20261208_35'
down_revision='20261122_34'
branch_labels=None
depends_on=None


def upgrade()->None:
    op.add_column('notifications',sa.Column('dedupe_key',sa.String(200),nullable=True))
    op.add_column('notifications',sa.Column('actor_id',sa.Uuid(),nullable=True))
    op.create_index('uq_notifications_dedupe_key','notifications',['dedupe_key'],unique=True)


def downgrade()->None:
    op.drop_index('uq_notifications_dedupe_key',table_name='notifications')
    op.drop_column('notifications','actor_id')
    op.drop_column('notifications','dedupe_key')
