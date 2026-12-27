"""Renewing expired truck papers and administrator control over them; no AWS or database."""
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
import uuid

import pytest
from fastapi import HTTPException

from app.api import vehicle_documents as documents
from app.models import AuditLog, CarrierVehicle, ProviderProfile, VehicleDocument

TODAY = date.today()


class FakeStorage:
    def upload_url(self, provider_id, kind, filename, content_type):
        return f'kyc/{provider_id}/{kind}/{uuid.uuid4()}.pdf', 'http://local.invalid/upload'

    def confirm(self, key):
        return {'ContentLength': 64, 'ContentType': 'application/pdf', 'VersionId': 'v1'}

    def require_clean_scan(self, key, version_id=None):
        return None

    def detected_content_type(self, key, version_id=None):
        return 'application/pdf'

    def download_url(self, key, version_id=None):
        return 'http://local.invalid/download'


def world(monkeypatch, vehicle_status, expires_on, document_status='accepted'):
    monkeypatch.setattr(documents, 'enforce_rate_limit', AsyncMock())
    provider = SimpleNamespace(id=uuid.uuid4(), user_id=uuid.uuid4())
    vehicle = SimpleNamespace(id=uuid.uuid4(), provider_id=provider.id, status=vehicle_status, insurance_expires_on=expires_on)
    old = VehicleDocument(id=uuid.uuid4(), vehicle_id=vehicle.id, document_type='insurance', storage_key='old', storage_version_id='v0',
                          original_filename='old.pdf', content_type='application/pdf', size_bytes=1, expires_on=expires_on, status=document_status)
    stored = [old]

    async def scalar(query):
        if query.column_descriptions[0]['entity'] is CarrierVehicle:
            return vehicle
        kind = query.compile().params['document_type_1']
        return next((d for d in stored if isinstance(d, VehicleDocument) and d.document_type == kind and d.status in {'uploaded', 'accepted'}), None)

    async def get(model, ident):
        return provider if model is ProviderProfile else next((d for d in stored if isinstance(d, VehicleDocument) and d.id == ident), None)

    async def flush():
        for item in stored:
            if item.id is None:
                item.id = uuid.uuid4()

    db = SimpleNamespace(scalar=scalar, get=get, add=stored.append, flush=flush, commit=AsyncMock())
    owner = SimpleNamespace(id=provider.user_id, roles=[SimpleNamespace(role='fleet_owner')])
    admin = SimpleNamespace(id=uuid.uuid4(), roles=[SimpleNamespace(role='superadmin')])
    return SimpleNamespace(vehicle=vehicle, old=old, stored=stored, db=db, owner=owner, admin=admin)


async def upload(w, user):
    base = {'document_type': 'insurance', 'filename': 'new.pdf', 'content_type': 'application/pdf'}
    prepared = await documents.prepare(w.vehicle.id, documents.Upload(**base), None, user, w.db, FakeStorage())
    renewed = documents.Complete(**base, storage_key=prepared['storage_key'], expires_on=TODAY + timedelta(days=365))
    return await documents.register(w.vehicle.id, renewed, None, user, w.db, FakeStorage())


@pytest.mark.asyncio
@pytest.mark.parametrize('vehicle_status', ['approved', 'pending', 'rejected', 'suspended'])
async def test_owner_can_renew_an_expired_paper(monkeypatch, vehicle_status):
    w = world(monkeypatch, vehicle_status, TODAY - timedelta(days=1))
    result = await upload(w, w.owner)
    assert result['status'] == 'uploaded'
    assert w.old.status == 'replaced'
    # The renewed file still needs a manual review before the truck takes loads.
    assert w.vehicle.status == 'pending' and w.vehicle.insurance_expires_on == TODAY + timedelta(days=365)
    audit = next(x for x in w.stored if isinstance(x, AuditLog))
    assert audit.before == {'replaced_document_id': str(w.old.id), 'vehicle_status': vehicle_status}


@pytest.mark.asyncio
async def test_owner_can_replace_a_current_paper_only_while_the_truck_is_not_approved(monkeypatch):
    w = world(monkeypatch, 'pending', TODAY + timedelta(days=5))
    assert (await upload(w, w.owner))['status'] == 'uploaded' and w.old.status == 'replaced'
    for expiry in (TODAY, TODAY + timedelta(days=5)):
        w = world(monkeypatch, 'approved', expiry)
        with pytest.raises(HTTPException) as blocked:
            await upload(w, w.owner)
        assert blocked.value.status_code == 409
        assert w.old.status == 'accepted' and w.vehicle.status == 'approved'


@pytest.mark.asyncio
async def test_admin_can_upload_any_time_and_the_file_still_needs_review(monkeypatch):
    w = world(monkeypatch, 'approved', TODAY + timedelta(days=200))
    assert (await upload(w, w.admin))['status'] == 'uploaded'
    assert w.old.status == 'replaced' and w.vehicle.status == 'pending'


@pytest.mark.asyncio
async def test_admin_removal_pauses_an_approved_truck_and_is_audited(monkeypatch):
    w = world(monkeypatch, 'approved', TODAY + timedelta(days=200))
    reason = documents.Removal(reason='Wrong insurance file uploaded')
    assert await documents.remove(w.vehicle.id, w.old.id, reason, w.admin, w.db) is None
    assert w.old.status == 'removed' and w.vehicle.status == 'suspended'
    audit = next(x for x in w.stored if isinstance(x, AuditLog))
    assert audit.action == 'vehicle.document_removed' and audit.actor_id == w.admin.id
    assert audit.before == {'status': 'accepted', 'vehicle_status': 'approved'} and audit.after['reason'] == reason.reason
    # Gone means gone: not removable, reviewable or downloadable again.
    with pytest.raises(HTTPException) as again:
        await documents.remove(w.vehicle.id, w.old.id, reason, w.admin, w.db)
    assert again.value.status_code == 404
    with pytest.raises(HTTPException) as reviewed:
        await documents.review(w.vehicle.id, w.old.id, documents.Decision(status='accepted', reason='Fictional review reason'), w.admin, w.db, FakeStorage)
    assert reviewed.value.status_code == 404
    with pytest.raises(HTTPException) as opened:
        await documents.download(w.vehicle.id, w.old.id, w.admin, w.db, FakeStorage())
    assert opened.value.status_code == 404
    # The owner can then upload a fresh file.
    assert (await upload(w, w.owner))['status'] == 'uploaded' and w.vehicle.status == 'pending'


@pytest.mark.asyncio
async def test_removal_leaves_an_unapproved_truck_status_alone(monkeypatch):
    w = world(monkeypatch, 'rejected', TODAY + timedelta(days=9), 'uploaded')
    await documents.remove(w.vehicle.id, w.old.id, documents.Removal(reason='Duplicate file on this truck'), w.admin, w.db)
    assert w.vehicle.status == 'rejected' and w.old.status == 'removed'


def test_removal_over_http_is_admin_only():
    from fastapi.testclient import TestClient
    from app.api.auth import current_user
    from app.core.database import get_db
    from app.core.security import create_access_token
    from app.main import app
    actor = SimpleNamespace(id=uuid.uuid4(), roles=[SimpleNamespace(role='fleet_owner')])
    previous = dict(app.dependency_overrides)

    async def session():
        yield SimpleNamespace()

    async def user():
        return actor
    app.dependency_overrides.update({get_db: session, current_user: user})
    try:
        with TestClient(app, base_url='http://localhost') as client:
            path = f'/api/v1/admin/carrier-vehicles/{uuid.uuid4()}/documents/{uuid.uuid4()}/remove'
            body = {'reason': 'Fictional removal reason'}
            assert client.post(path, json=body).status_code == 401
            headers = {'Authorization': 'Bearer ' + create_access_token({'sub': str(actor.id)})}
            assert client.post(path, headers=headers, json=body).status_code == 403
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)
