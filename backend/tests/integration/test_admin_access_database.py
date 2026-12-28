"""Only the superadmin gives or removes administrator access (guarded LOCAL transivox_e2e only)."""
import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

from sqlalchemy import func, select

from _local_release_db import run_local
from app.api import admin_access
from app.main import app
from app.models import AdminMfa, AuditLog, KYCApplication, ProviderProfile, RefreshSession, User, UserRole
from app.services.dependencies import get_private_document_storage
from test_admin_mfa_database import PASSWORD, bearer, person, sign_in, turn_on, world

REASON = 'Runs the website while the owner is at work'


def body(access='grant', **changes):
    return {'access': access, 'reason': REASON, 'password': PASSWORD, **changes}


async def signed_in(client, email):
    headers = bearer(await sign_in(client, email))
    client.cookies.clear()
    return headers


async def change(client, headers, user_id, payload):
    return await client.post(f'/api/v1/admin/users/{user_id}/admin-access', headers=headers, json=payload)


async def roles_of(factory, user_id):
    async with factory() as db:
        return set(await db.scalars(select(UserRole.role).where(UserRole.user_id == user_id)))


def scenario(monkeypatch, check):
    async def exercise():
        async with world(monkeypatch) as (factory, client, mails):
            monkeypatch.setattr(admin_access, 'enforce_rate_limit', AsyncMock())
            owner_id, owner_email = await person(factory)
            await check(factory, client, mails, owner_id, owner_email, await signed_in(client, owner_email))
    run_local(exercise())


def test_owner_gives_access_and_the_new_admin_signs_in_with_their_own_login(monkeypatch):
    async def check(factory, client, mails, owner_id, owner_email, owner):
        helper_id, email = await person(factory, 'customer')
        before = await signed_in(client, email)
        assert (await client.get('/api/v1/admin/users', headers=before)).status_code == 403
        given = await change(client, owner, helper_id, body())
        assert given.status_code == 200, given.text
        assert given.json() == {'id': str(helper_id), 'roles': ['admin', 'customer']}
        assert (await client.get('/api/v1/auth/me', headers=before)).status_code == 401, 'Older sessions must end'
        helper = await signed_in(client, email)
        assert (await client.get('/api/v1/admin/users', headers=helper)).status_code == 200
        # A helper is not the owner: no giving access, no editing verified contacts, no touching the owner.
        other_id, _ = await person(factory, 'customer')
        assert (await change(client, helper, other_id, body())).status_code == 403
        assert (await change(client, helper, owner_id, body('remove'))).status_code == 403
        contact = {'channel': 'email', 'verified': True, 'reason': REASON}
        assert (await client.post(f'/api/v1/admin/users/{other_id}/contact-verification', headers=helper, json=contact)).status_code == 403
        assert (await client.post(f'/api/v1/admin/users/{owner_id}/status', headers=helper, json={'status': 'suspended', 'reason': REASON})).status_code == 403
        assert await roles_of(factory, other_id) == {'customer'}
        async with factory() as db:
            audit = await db.scalar(select(AuditLog).where(AuditLog.action == 'admin.access_given'))
            assert audit.actor_id == owner_id and audit.entity_id == helper_id
            assert audit.before == {'roles': ['customer']}
            assert audit.after == {'roles': ['admin', 'customer'], 'reason': REASON, 'sessions_revoked': True}
        assert {recipient for recipient, _ in mails} == {owner_email, email}
        assert PASSWORD not in str(mails)
    scenario(monkeypatch, check)


def test_removing_access_ends_sessions_and_clears_two_step_login(monkeypatch):
    async def check(factory, client, mails, owner_id, owner_email, owner):
        helper_id, email = await person(factory, 'customer')
        assert (await change(client, owner, helper_id, body())).status_code == 200
        await turn_on(factory, client, helper_id, email)
        async with factory() as db:
            (await db.get(User, helper_id)).locked_until = None
            await db.commit()
        removed = await change(client, owner, helper_id, body('remove'))
        assert removed.status_code == 200, removed.text
        assert removed.json()['roles'] == ['customer']
        async with factory() as db:
            assert await db.get(AdminMfa, helper_id) is None
            live = await db.scalar(select(func.count()).select_from(RefreshSession).where(RefreshSession.user_id == helper_id, RefreshSession.revoked_at.is_(None)))
            assert live == 0
            audit = await db.scalar(select(AuditLog).where(AuditLog.action == 'admin.access_removed'))
            assert audit.after['two_step_login_removed'] is True and audit.after['reason'] == REASON
        # The normal account still works, without a code and without admin tools.
        normal = await signed_in(client, email)
        assert (await client.get('/api/v1/admin/users', headers=normal)).status_code == 403
        assert (await change(client, owner, helper_id, body('remove'))).status_code == 409
        # Giving it back is how a helper who lost both phone and codes starts again.
        assert (await change(client, owner, helper_id, body())).status_code == 200
    scenario(monkeypatch, check)


def test_unsafe_requests_are_refused_and_change_nothing(monkeypatch):
    async def check(factory, client, mails, owner_id, owner_email, owner):
        helper_id, _ = await person(factory, 'customer')
        second_owner, _ = await person(factory, 'superadmin')
        assert (await client.post(f'/api/v1/admin/users/{helper_id}/admin-access', json=body())).status_code == 401
        for bad in (body(reason='short'), body(reason=' ' * 20), body('superadmin'), body(password='')):
            assert (await change(client, owner, helper_id, bad)).status_code == 422, bad
        wrong = await change(client, owner, helper_id, body(password='NotTheOwner123!'))
        assert wrong.status_code == 400 and 'password' in wrong.json()['detail']
        for target in (owner_id, second_owner):
            for access in ('grant', 'remove'):
                assert (await change(client, owner, target, body(access))).status_code == 403
        for role in ('provider', 'fleet_owner', 'driver'):
            truck_id, _ = await person(factory, role)
            refused = await change(client, owner, truck_id, body())
            assert refused.status_code == 409 and 'Truck owners and drivers cannot be admins' in refused.json()['detail']
            assert await roles_of(factory, truck_id) == {role}
        for field, value in (('email_verified', False), ('status', 'suspended')):
            blocked, _ = await person(factory, 'customer')
            async with factory() as db:
                setattr(await db.get(User, blocked), field, value)
                await db.commit()
            assert (await change(client, owner, blocked, body())).status_code == 409, field
            assert await roles_of(factory, blocked) == {'customer'}
        assert (await change(client, owner, '00000000-0000-4000-8000-000000000000', body())).status_code == 404
        assert await roles_of(factory, helper_id) == {'customer'}
        async with factory() as db:
            assert await db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == 'admin.access_given')) == 0
            assert await db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == 'admin.access_password_refused')) == 1
        assert mails == []
    scenario(monkeypatch, check)


def test_a_google_only_account_must_set_a_password_first(monkeypatch):
    async def check(factory, client, mails, owner_id, owner_email, owner):
        async def log(user_id, action, minutes_ago, **after):
            async with factory() as db:
                db.add(AuditLog(actor_id=user_id, action=action, entity_type='user', entity_id=user_id, after=after,
                                created_at=datetime.now(UTC) - timedelta(minutes=minutes_ago)))
                await db.commit()
        for action, after in (('auth.google_signup', {}), ('auth.google_signin', {'unverified_account_secured': True})):
            helper_id, _ = await person(factory, 'customer')
            await log(helper_id, action, 30, **after)
            await log(helper_id, 'auth.google_signin', 20, unverified_account_secured=False)
            refused = await change(client, owner, helper_id, body())
            assert refused.status_code == 409 and 'Recover password' in refused.json()['detail']
            assert await roles_of(factory, helper_id) == {'customer'}
            await log(helper_id, 'auth.password_reset', 10, sessions_revoked=True)
            assert (await change(client, owner, helper_id, body())).status_code == 200
    scenario(monkeypatch, check)


def test_double_click_gives_access_once(monkeypatch):
    async def check(factory, client, mails, owner_id, owner_email, owner):
        helper_id, _ = await person(factory, 'customer')
        answers = await asyncio.gather(*(change(client, owner, helper_id, body()) for _ in range(3)))
        assert sorted(answer.status_code for answer in answers) == [200, 409, 409]
        assert await roles_of(factory, helper_id) == {'customer', 'admin'}
    scenario(monkeypatch, check)


def test_the_owner_can_see_price_changes_and_truck_owner_decisions(monkeypatch):
    async def check(factory, client, mails, owner_id, owner_email, owner):
        helper_id, email = await person(factory, 'admin')
        helper = await signed_in(client, email)
        for rate in ('30', '45'):
            assert (await client.put('/api/v1/pricing/admin/rule', headers=helper, json={'minimum_fare': '500', 'per_km_rate': rate})).status_code == 200
        entries = (await client.get('/api/v1/admin/audit-logs?action=pricing.rule_changed', headers=owner)).json()['items']
        assert [entry['actor_id'] for entry in entries] == [str(helper_id)] * 2
        assert entries[0]['changes'] == {'per_km_rate': ['30', '45']}

        truck_owner, _ = await person(factory, 'provider')
        async with factory() as db:
            provider = ProviderProfile(id=uuid.uuid4(), user_id=truck_owner, provider_type='individual', display_name='Fictional Transport', kyc_status='under_review')
            db.add(provider)
            await db.flush()
            application = KYCApplication(id=uuid.uuid4(), provider_id=provider.id, legal_name='Fictional Transport', status='under_review')
            db.add(application)
            await db.commit()
            application_id = application.id
        app.dependency_overrides[get_private_document_storage] = lambda: None
        try:
            decided = await client.post(f'/api/v1/kyc/admin/applications/{application_id}/review', headers=helper,
                                        json={'decision': 'resubmit_required', 'reason': REASON, 'document_decisions': {}})
        finally:
            app.dependency_overrides.pop(get_private_document_storage, None)
        assert decided.status_code == 200, decided.text
        entry = (await client.get('/api/v1/admin/audit-logs?action=kyc.reviewed', headers=owner)).json()['items'][0]
        assert entry['actor_id'] == str(helper_id) and entry['entity_id'] == str(application_id) and entry['reason'] == REASON
        assert entry['changes'] == {'status': ['under_review', 'resubmit_required']}
    scenario(monkeypatch, check)
