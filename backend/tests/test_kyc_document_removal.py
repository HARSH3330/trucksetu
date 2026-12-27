"""Admins can delete a submitted identity document; the file leaves every list and the person can upload again."""
import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api import kyc
from app.models import AuditLog, KYCDocument, KYCReviewEvent
from test_kyc_versions import scenario

ADMIN = SimpleNamespace(id=uuid.uuid4(), roles=[SimpleNamespace(role='admin')])
WHY = kyc.RemoveDocumentInput(reason='Wrong person uploaded this file')


def with_document(tmp_path, status, kind='pan', document_status='accepted'):
    user, provider, application, db, storage, added = scenario(tmp_path)
    document = KYCDocument(id=uuid.uuid4(), application_id=application.id, document_type=kind, storage_key='kyc/fictional', storage_version_id='v1', original_filename='fictional.pdf', content_type='application/pdf', size_bytes=1, status=document_status)
    application.documents.append(document)
    application.status = provider.kyc_status = status
    return user, provider, application, document, db, storage, added


@pytest.mark.asyncio
@pytest.mark.parametrize('status', ['under_review', 'verified'])
async def test_deleting_a_required_document_hides_it_and_asks_for_a_new_one(tmp_path, status):
    _, provider, application, document, db, storage, added = with_document(tmp_path, status)
    result = await kyc.remove_document(document.id, WHY, ADMIN, db)
    assert result['documents'] == []
    assert result['status'] == provider.kyc_status == 'resubmit_required'
    assert result['decision_reason'] == WHY.reason
    log = next(item for item in added if isinstance(item, AuditLog))
    assert log.action == 'kyc.document_removed' and log.after['reason'] == WHY.reason and log.before['status'] == 'accepted'
    assert any(isinstance(item, KYCReviewEvent) for item in added)
    for call in (lambda: kyc.download(document.id, ADMIN, db, storage), lambda: kyc.remove_document(document.id, WHY, ADMIN, db)):
        with pytest.raises(HTTPException) as error:
            await call()
        assert error.value.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize('kind,document_status', [('bank_proof', 'accepted'), ('pan', 'rejected')])
async def test_deleting_an_optional_or_rejected_document_keeps_the_verification(tmp_path, kind, document_status):
    _, provider, _, document, db, _, _ = with_document(tmp_path, 'verified', kind, document_status)
    assert (await kyc.remove_document(document.id, WHY, ADMIN, db))['status'] == provider.kyc_status == 'verified'


@pytest.mark.asyncio
async def test_a_suspended_account_stays_suspended(tmp_path):
    _, provider, _, document, db, _, _ = with_document(tmp_path, 'suspended')
    assert (await kyc.remove_document(document.id, WHY, ADMIN, db))['status'] == provider.kyc_status == 'suspended'


@pytest.mark.asyncio
async def test_an_admin_cannot_delete_their_own_identity_document(tmp_path):
    user, _, _, document, db, _, _ = with_document(tmp_path, 'verified')
    with pytest.raises(HTTPException) as error:
        await kyc.remove_document(document.id, WHY, user, db)
    assert error.value.status_code == 403 and document.status == 'accepted'


@pytest.mark.asyncio
async def test_a_deleted_document_does_not_count_when_submitting(tmp_path):
    user, _, application, document, db, storage, _ = with_document(tmp_path, 'resubmit_required')
    document.status = 'removed'
    with pytest.raises(HTTPException) as error:
        await kyc.submit(application.id, user, db, storage)
    assert 'pan' in error.value.detail['missing']
