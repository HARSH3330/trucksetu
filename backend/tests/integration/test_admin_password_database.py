"""An administrator changes their own password (guarded LOCAL transivox_e2e only)."""
from unittest.mock import AsyncMock

from sqlalchemy import select

from _local_release_db import run_local
from app.api import admin_password
from app.models import AdminMfaRecoveryCode, AuditLog, User
from test_admin_mfa_database import PASSWORD, bearer, code_for, person, rewind, sign_in, turn_on, world

NEW = 'Brand-New-Fictional-456'
PATH = '/api/v1/auth/admin-password'


def scenario(monkeypatch, check):
    async def exercise():
        async with world(monkeypatch) as (factory, client, mails):
            monkeypatch.setattr(admin_password, 'enforce_rate_limit', AsyncMock())
            await check(factory, client, mails)
    run_local(exercise())


async def signed_in(client, email, password=PASSWORD, key=None):
    session = await sign_in(client, email, password)
    if key:
        session = await client.post('/api/v1/auth/session/mfa/verify', json={'challenge': session.json()['challenge'], 'code': code_for(key)})
    assert session.status_code == 200, session.text
    client.cookies.clear()
    return bearer(session)


async def actions(factory, user_id):
    async with factory() as db:
        return list(await db.scalars(select(AuditLog.action).where(AuditLog.entity_id == user_id).order_by(AuditLog.created_at)))


def test_the_new_password_replaces_the_shared_one_everywhere(monkeypatch):
    async def check(factory, client, mails):
        for role in ('superadmin', 'admin'):
            user_id, email = await person(factory, role)
            headers, other = await signed_in(client, email), await signed_in(client, email)
            changed = await client.post(PATH, headers=headers, json={'current_password': PASSWORD, 'new_password': NEW})
            assert changed.status_code == 204, changed.text
            for session in (headers, other):
                assert (await client.get('/api/v1/auth/me', headers=session)).status_code == 401, 'Every session must end'
            assert (await sign_in(client, email)).status_code == 401
            await signed_in(client, email, NEW)
            assert 'auth.password_changed' in await actions(factory, user_id)
        assert len(mails) == 2 and all('password was changed' in message for _, message in mails)
        assert NEW not in str(mails) and PASSWORD not in str(mails)
    scenario(monkeypatch, check)


def test_with_two_step_login_a_password_alone_is_not_enough(monkeypatch):
    async def check(factory, client, mails):
        user_id, email = await person(factory)
        setup = await turn_on(factory, client, user_id, email)
        key = setup['setup_key']
        headers = await signed_in(client, email, key=key)
        await rewind(factory, user_id)
        mails.clear()
        body = {'current_password': PASSWORD, 'new_password': NEW}
        missing = await client.post(PATH, headers=headers, json=body)
        assert missing.status_code == 400 and 'code' in missing.json()['detail']
        assert (await client.post(PATH, headers=headers, json={**body, 'code': 'nonsense'})).status_code == 400
        # A wrong password must not spend a good code.
        assert (await client.post(PATH, headers=headers, json={**body, 'current_password': 'Wrong123!', 'code': code_for(key)})).status_code == 400
        assert (await client.get('/api/v1/auth/me', headers=headers)).status_code == 200
        assert mails == []
        done = await client.post(PATH, headers=headers, json={**body, 'code': setup['recovery_codes'][0]})
        assert done.status_code == 204, done.text
        # Two-step login stays on, with the new password.
        assert (await sign_in(client, email)).status_code == 401
        again = await sign_in(client, email, NEW)
        assert again.json()['status'] == 'mfa_required'
        async with factory() as db:
            used = list(await db.scalars(select(AdminMfaRecoveryCode).where(AdminMfaRecoveryCode.user_id == user_id, AdminMfaRecoveryCode.used_at.is_not(None))))
            assert len(used) == 1
        assert {'auth.password_change_refused', 'auth.mfa_failed', 'auth.password_changed'} <= set(await actions(factory, user_id))
        assert len(mails) == 2, 'One notice for the change and one for the recovery code'
    scenario(monkeypatch, check)


def test_weak_or_unchanged_passwords_and_other_people_are_refused(monkeypatch):
    async def check(factory, client, mails):
        user_id, email = await person(factory)
        headers = await signed_in(client, email)
        for weak in ('Short-123456x', 'all-lowercase-12345', 'ALL-UPPERCASE-12345', 'No-Numbers-In-Here', 'NoSpecials123456', 'A1-' + 'b' * 70, 'A1-b' + '\u20b9' * 24):
            assert (await client.post(PATH, headers=headers, json={'current_password': PASSWORD, 'new_password': weak})).status_code == 422, weak
        same = await client.post(PATH, headers=headers, json={'current_password': PASSWORD, 'new_password': PASSWORD})
        assert same.status_code == 400 and 'different' in same.json()['detail']
        _, customer = await person(factory, 'customer')
        body = {'current_password': PASSWORD, 'new_password': NEW}
        assert (await client.post(PATH, headers=await signed_in(client, customer), json=body)).status_code == 403
        assert (await client.post(PATH, json=body)).status_code == 401
        async with factory() as db:
            assert (await db.get(User, user_id)).auth_version == 0
        assert 'auth.password_changed' not in await actions(factory, user_id)
        await signed_in(client, email)
        assert mails == []
    scenario(monkeypatch, check)
