"""Welcome and referral fee credits (owner decisions 22 Nov 2026).

Additive: credits gain a kind, an optional expiry and an optional referral source; the selection source and issuer
become optional for system-issued credits. Existing provider-failure credits keep kind 'provider_failure' and no expiry.
New referral_codes and referrals tables. No existing data changes.
"""
from alembic import op
import sqlalchemy as sa
revision='20261122_34'
down_revision='20261120_33'
branch_labels=None
depends_on=None


def upgrade()->None:
    op.create_table('referral_codes',
        sa.Column('user_id',sa.Uuid(),sa.ForeignKey('users.id'),primary_key=True),
        sa.Column('code',sa.String(16),nullable=False,unique=True),
        sa.Column('created_at',sa.DateTime(timezone=True),server_default=sa.func.now()))
    op.create_table('referrals',
        sa.Column('id',sa.Uuid(),primary_key=True),
        sa.Column('referrer_id',sa.Uuid(),sa.ForeignKey('users.id'),nullable=False),
        sa.Column('referred_id',sa.Uuid(),sa.ForeignKey('users.id'),nullable=False,unique=True),
        sa.Column('code',sa.String(16),nullable=False),
        sa.Column('status',sa.String(20),nullable=False,server_default='pending'),
        sa.Column('rewarded_at',sa.DateTime(timezone=True)),
        sa.Column('created_at',sa.DateTime(timezone=True),server_default=sa.func.now()))
    op.create_index('ix_referrals_referrer_id','referrals',['referrer_id'])
    op.add_column('connection_fee_credits',sa.Column('source_kind',sa.String(30),nullable=False,server_default='provider_failure'))
    op.add_column('connection_fee_credits',sa.Column('source_referral_id',sa.Uuid(),sa.ForeignKey('referrals.id'),nullable=True))
    op.add_column('connection_fee_credits',sa.Column('expires_at',sa.DateTime(timezone=True),nullable=True))
    op.alter_column('connection_fee_credits','source_selection_id',existing_type=sa.Uuid(),nullable=True)
    op.alter_column('connection_fee_credits','issued_by',existing_type=sa.Uuid(),nullable=True)
    op.create_index('uq_welcome_credit_per_customer','connection_fee_credits',['customer_id'],unique=True,postgresql_where=sa.text("source_kind = 'welcome'"))
    op.create_index('uq_referral_credit_per_person','connection_fee_credits',['source_referral_id','customer_id'],unique=True,postgresql_where=sa.text('source_referral_id IS NOT NULL'))


def downgrade()->None:
    op.execute('LOCK TABLE connection_fee_credits IN ACCESS EXCLUSIVE MODE')
    op.execute("""
    DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM connection_fee_credits WHERE source_kind <> 'provider_failure') THEN
            RAISE EXCEPTION 'Welcome or referral credits exist; review them before removing free connections';
        END IF;
    END $$;
    """)
    op.drop_index('uq_referral_credit_per_person',table_name='connection_fee_credits')
    op.drop_index('uq_welcome_credit_per_customer',table_name='connection_fee_credits')
    op.alter_column('connection_fee_credits','issued_by',existing_type=sa.Uuid(),nullable=False)
    op.alter_column('connection_fee_credits','source_selection_id',existing_type=sa.Uuid(),nullable=False)
    op.drop_column('connection_fee_credits','expires_at')
    op.drop_column('connection_fee_credits','source_referral_id')
    op.drop_column('connection_fee_credits','source_kind')
    op.drop_index('ix_referrals_referrer_id',table_name='referrals')
    op.drop_table('referrals')
    op.drop_table('referral_codes')
