"""Let a customer upload again after an admin deletes their document.

The one-live-document-per-type index ignored only rejected files, so a removed file would block its replacement.
No row changes on upgrade. Downgrade marks removed files rejected first, because the old index would count them.
"""
from alembic import op
import sqlalchemy as sa
revision='20261223_38'
down_revision='20261223_37'
branch_labels=None
depends_on=None

INDEX='uq_customer_kyc_current_document'
TABLE='customer_kyc_documents'


def upgrade()->None:
    op.drop_index(INDEX,table_name=TABLE)
    op.create_index(INDEX,TABLE,['application_id','document_type'],unique=True,postgresql_where=sa.text("status NOT IN ('rejected','removed')"))


def downgrade()->None:
    op.execute("UPDATE customer_kyc_documents SET status='rejected' WHERE status='removed'")
    op.drop_index(INDEX,table_name=TABLE)
    op.create_index(INDEX,TABLE,['application_id','document_type'],unique=True,postgresql_where=sa.text("status != 'rejected'"))
