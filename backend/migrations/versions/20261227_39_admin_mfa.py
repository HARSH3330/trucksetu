"""Administrator two-step login, and a time window for failed sign-ins (plan 2026-12-27).

Additive only: two new tables and two nullable columns. No existing row changes. Downgrade removes stored two-step
login setups, after which administrators sign in with a password only.
"""
from alembic import op
import sqlalchemy as sa
revision='20261227_39'
down_revision='20261223_38'
branch_labels=None
depends_on=None


def upgrade()->None:
    op.add_column('users',sa.Column('login_failures_since',sa.DateTime(timezone=True),nullable=True))
    op.add_column('refresh_sessions',sa.Column('mfa_verified_at',sa.DateTime(timezone=True),nullable=True))
    op.create_table(
        'admin_mfa',
        sa.Column('user_id',sa.Uuid(),sa.ForeignKey('users.id',ondelete='CASCADE'),primary_key=True),
        sa.Column('secret_encrypted',sa.Text(),nullable=False),
        sa.Column('enabled_at',sa.DateTime(timezone=True),nullable=True),
        sa.Column('last_used_step',sa.BigInteger(),nullable=False,server_default='0'),
        sa.Column('failed_attempts',sa.Integer(),nullable=False,server_default='0'),
        sa.Column('paused_until',sa.DateTime(timezone=True),nullable=True),
        sa.Column('created_at',sa.DateTime(timezone=True),nullable=False,server_default=sa.func.now()),
    )
    op.create_table(
        'admin_mfa_recovery_codes',
        sa.Column('id',sa.Uuid(),primary_key=True),
        sa.Column('user_id',sa.Uuid(),sa.ForeignKey('admin_mfa.user_id',ondelete='CASCADE'),nullable=False),
        sa.Column('code_hash',sa.String(64),nullable=False),
        sa.Column('used_at',sa.DateTime(timezone=True),nullable=True),
    )
    op.create_index('uq_admin_mfa_recovery_code','admin_mfa_recovery_codes',['user_id','code_hash'],unique=True)


def downgrade()->None:
    op.drop_index('uq_admin_mfa_recovery_code',table_name='admin_mfa_recovery_codes')
    op.drop_table('admin_mfa_recovery_codes')
    op.drop_table('admin_mfa')
    op.drop_column('refresh_sessions','mfa_verified_at')
    op.drop_column('users','login_failures_since')
