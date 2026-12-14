"""Support chat ("Chat with TransivoX"): support_threads and support_messages (design 2026-12-08).

Additive only: two new tables with their indexes. No existing table or row changes. Downgrade drops only these
two tables (and any support conversations stored in them), so take a backup before downgrading in production.
"""
from alembic import op
import sqlalchemy as sa
revision='20261208_36'
down_revision='20261208_35'
branch_labels=None
depends_on=None


def upgrade()->None:
    op.create_table(
        'support_threads',
        sa.Column('id',sa.Uuid(),primary_key=True),
        sa.Column('public_id',sa.String(16),nullable=False),
        sa.Column('user_id',sa.Uuid(),sa.ForeignKey('users.id'),nullable=False),
        sa.Column('topic',sa.String(20),nullable=False),
        sa.Column('booking_id',sa.Uuid(),sa.ForeignKey('bookings.id'),nullable=True),
        sa.Column('status',sa.String(20),nullable=False,server_default='open'),
        sa.Column('priority',sa.String(20),nullable=False,server_default='normal'),
        sa.Column('assigned_admin_id',sa.Uuid(),sa.ForeignKey('users.id'),nullable=True),
        sa.Column('last_message_at',sa.DateTime(timezone=True),nullable=False,server_default=sa.func.now()),
        sa.Column('user_last_read_at',sa.DateTime(timezone=True),nullable=True),
        sa.Column('admin_last_read_at',sa.DateTime(timezone=True),nullable=True),
        sa.Column('resolved_at',sa.DateTime(timezone=True),nullable=True),
        sa.Column('created_at',sa.DateTime(timezone=True),nullable=False,server_default=sa.func.now()),
        sa.CheckConstraint("topic IN ('booking','payment','verification','account','other')",name='ck_support_threads_topic'),
        sa.CheckConstraint("status IN ('open','awaiting_user','resolved','closed')",name='ck_support_threads_status'),
    )
    op.create_index('uq_support_threads_public_id','support_threads',['public_id'],unique=True)
    op.create_index('ix_support_threads_user_status','support_threads',['user_id','status'])
    op.create_index('ix_support_threads_status_last_message','support_threads',['status','last_message_at'])
    op.create_table(
        'support_messages',
        sa.Column('id',sa.Uuid(),primary_key=True),
        sa.Column('thread_id',sa.Uuid(),sa.ForeignKey('support_threads.id',ondelete='CASCADE'),nullable=False),
        sa.Column('sender_id',sa.Uuid(),nullable=True),
        sa.Column('sender_role',sa.String(10),nullable=False),
        sa.Column('body',sa.Text(),nullable=False),
        sa.Column('created_at',sa.DateTime(timezone=True),nullable=False,server_default=sa.func.now()),
        sa.CheckConstraint("sender_role IN ('user','admin','system')",name='ck_support_messages_sender_role'),
        sa.CheckConstraint('char_length(body) BETWEEN 1 AND 2000',name='ck_support_messages_body_length'),
    )
    op.create_index('ix_support_messages_thread_created','support_messages',['thread_id','created_at'])


def downgrade()->None:
    op.drop_index('ix_support_messages_thread_created',table_name='support_messages')
    op.drop_table('support_messages')
    op.drop_index('ix_support_threads_status_last_message',table_name='support_threads')
    op.drop_index('ix_support_threads_user_status',table_name='support_threads')
    op.drop_index('uq_support_threads_public_id',table_name='support_threads')
    op.drop_table('support_threads')
