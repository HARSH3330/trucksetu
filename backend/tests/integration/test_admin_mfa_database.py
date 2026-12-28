"""Admin two-step login and sign-in pauses against real PostgreSQL (guarded LOCAL transivox_e2e only)."""
import asyncio
import base64
import re
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import httpx
from cryptography.fernet import Fernet
from sqlalchemy import select

from _local_release_db import migrated_schema, run_local
from app.api import admin_mfa as mfa_api
from app.api import auth
from app.core import database, rate_limit
from app.core.config import settings
from app.core.security import get_password_hash
from app.main import app
from app.models import AdminMfa, AdminMfaRecoveryCode, AuditLog, RefreshSession, User, UserRole
from app.services import admin_mfa, login_guard, security_email

PASSWORD = 'FictionalOnly123!'
HEADERS = {'Origin': 'http://localhost:5173', 'X-TransivoX-CSRF': '1'}


@asynccontextmanager
async def world(monkeypatch):
    async with migrated_schema() as (_, factory):
        mails = []

        async def deliver(recipient, message):
            mails.append((recipient, message))
            return True
        monkeypatch.setattr(database, 'get_session_factory', lambda: factory)
        for module in (auth, mfa_api):
            monkeypatch.setattr(module, 'enforce_rate_limit', AsyncMock())
        # Use the in-memory counter, cleared per test, even where a real Redis is running (CI).
        monkeypatch.setattr(rate_limit, 'get_redis_pool', AsyncMock(side_effect=ConnectionError))
        monkeypatch.setattr(settings, 'REDIS_REQUIRED', False)
        monkeypatch.setattr(security_email, 'deliver', deliver)
        monkeypatch.setattr(settings, 'ALLOWED_ORIGINS', ['http://localhost:5173'])
        monkeypatch.setattr(settings, 'MFA_ENCRYPTION_KEY', Fernet.generate_key().decode())
        rate_limit._fallback.clear()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://localhost', headers=HEADERS) as client:
            yield factory, client, mails
        rate_limit._fallback.clear()


async def person(factory, role='superadmin'):
    async with factory() as db:
        user = User(id=uuid.uuid4(), email=f'mfa-{uuid.uuid4().hex}@example.com', full_name='Fictional person', email_verified=True,
                    password_hash=get_password_hash(PASSWORD), roles=[UserRole(role=role)])
        db.add(user)
        await db.commit()
        return user.id, user.email


async def sign_in(client, email, password=PASSWORD):
    return await client.post('/api/v1/auth/session/login', json={'email': email, 'password': password})


def bearer(response):
    return {'Authorization': 'Bearer ' + response.json()['access_token']}


def code_for(key, shift=0):
    raw = base64.b32decode(key.replace(' ', ''))
    return admin_mfa.totp(raw, int(datetime.now(UTC).timestamp()) // 30 + shift)


async def rewind(factory, user_id):
    """Allow the same 30-second code again, as if time had passed."""
    async with factory() as db:
        (await db.get(AdminMfa, user_id)).last_used_step = 0
        await db.commit()


async def turn_on(factory, client, user_id, email):
    session = await sign_in(client, email)
    headers = bearer(session)
    setup = await client.post('/api/v1/auth/mfa/setup', headers=headers, json={'password': PASSWORD})
    assert setup.status_code == 200, setup.text
    enabled = await client.post('/api/v1/auth/mfa/enable', headers=headers, json={'code': code_for(setup.json()['setup_key'])})
    assert enabled.status_code == 200, enabled.text
    assert (await client.get('/api/v1/auth/me', headers=headers)).status_code == 401, 'Older sessions must end'
    await rewind(factory, user_id)
    client.cookies.clear()
    return setup.json()


async def step_two(client, challenge, code):
    return await client.post('/api/v1/auth/session/mfa/verify', json={'challenge': challenge, 'code': code})


def test_setup_sign_in_rotation_replay_and_recovery_code(monkeypatch):
    async def exercise():
        async with world(monkeypatch) as (factory, client, mails):
            user_id, email = await person(factory)
            wrong = await client.post('/api/v1/auth/mfa/setup', headers=bearer(await sign_in(client, email)), json={'password': 'Wrong123!'})
            assert wrong.status_code == 400
            setup = await turn_on(factory, client, user_id, email)
            assert len(setup['recovery_codes']) == 10 and email.replace('@', '%40') in setup['app_link']
            async with factory() as db:
                stored = await db.get(AdminMfa, user_id)
                assert setup['setup_key'].replace(' ', '') not in stored.secret_encrypted
                hashes = list(await db.scalars(select(AdminMfaRecoveryCode.code_hash)))
                assert len(hashes) == 10 and not set(hashes) & set(setup['recovery_codes'])

            first = await sign_in(client, email)
            assert first.status_code == 200 and first.json()['status'] == 'mfa_required'
            assert 'access_token' not in first.json() and 'set-cookie' not in first.headers
            async with factory() as db:
                live = await db.scalars(select(RefreshSession).where(RefreshSession.user_id == user_id, RefreshSession.revoked_at.is_(None)))
                assert not list(live)
            challenge = first.json()['challenge']
            assert (await client.get('/api/v1/auth/me', headers={'Authorization': 'Bearer ' + challenge})).status_code == 401

            code = code_for(setup['setup_key'])
            done = await step_two(client, challenge, code)
            assert done.status_code == 200 and 'refresh_token' not in done.json() and client.cookies.get('transivox_refresh')
            assert (await step_two(client, challenge, code)).status_code == 400, 'A used code must not work again'

            monkeypatch.setattr(settings, 'ADMIN_MFA_REQUIRED', True)
            assert (await client.get('/api/v1/admin/users', headers=bearer(done))).status_code == 200
            rotated = await client.post('/api/v1/auth/session/refresh')
            assert (await client.get('/api/v1/admin/users', headers=bearer(rotated))).status_code == 200

            spare = setup['recovery_codes'][0]
            attempts = await asyncio.gather(*[step_two(client, challenge, spare.lower().replace('-', ' ')) for _ in range(4)])
            assert sorted(item.status_code for item in attempts) == [200, 400, 400, 400]
            state = await client.get('/api/v1/auth/mfa', headers=bearer(rotated))
            assert state.json() == {'available': True, 'required': True, 'enabled': True, 'recovery_codes_left': 9}
            text = '\n'.join(body for _, body in mails)
            assert 'turned on' in text and 'recovery code was used' in text
            assert spare not in text and setup['setup_key'] not in text and not re.search(r'\b\d{6}\b', text)
    run_local(exercise())


def test_wrong_codes_pause_the_second_step_only(monkeypatch):
    async def exercise():
        async with world(monkeypatch) as (factory, client, mails):
            user_id, email = await person(factory)
            setup = await turn_on(factory, client, user_id, email)
            challenge = (await sign_in(client, email)).json()['challenge']
            good = code_for(setup['setup_key'])
            bad = '000000' if good != '000000' else '111111'
            assert [(await step_two(client, challenge, bad)).status_code for _ in range(5)] == [400] * 5
            assert (await step_two(client, challenge, good)).status_code == 429
            async with factory() as db:
                failures = list(await db.scalars(select(AuditLog.after).where(AuditLog.action == 'auth.mfa_failed')))
                assert [item['paused'] for item in failures].count(True) == 1 and len(failures) == 5
            assert (await step_two(client, challenge, 'WRONG-RECOVERY-CODE')).status_code == 429
            assert (await step_two(client, challenge, setup['recovery_codes'][0])).status_code == 200, 'The owner always has a way in'
            assert sum('five wrong two-step login codes' in body for _, body in mails) == 1
    run_local(exercise())


def test_password_change_ends_a_waiting_second_step(monkeypatch):
    async def exercise():
        async with world(monkeypatch) as (factory, client, _):
            user_id, email = await person(factory)
            setup = await turn_on(factory, client, user_id, email)
            challenge = (await sign_in(client, email)).json()['challenge']
            async with factory() as db:
                (await db.get(User, user_id)).auth_version += 1
                await db.commit()
            assert (await step_two(client, challenge, code_for(setup['setup_key']))).status_code == 401
    run_local(exercise())


def test_turning_off_needs_password_and_code_and_recovery_keeps_it_unless_asked(monkeypatch):
    async def exercise():
        async with world(monkeypatch) as (factory, client, mails):
            token = 'fictional-recovery-token-' + 'x' * 32
            monkeypatch.setattr(settings, 'ADMIN_BOOTSTRAP_TOKEN', token)
            user_id, email = await person(factory)
            await turn_on(factory, client, user_id, email)
            body = {'email': email, 'password': 'FictionalAdmin456!'}
            recovered = await client.post('/api/v1/auth/recover-admin', headers={'X-Bootstrap-Token': token}, json=body)
            assert recovered.status_code == 200 and recovered.json()['two_step_login_reset'] is False
            assert (await sign_in(client, email, body['password'])).json()['status'] == 'mfa_required'
            reset = await client.post('/api/v1/auth/recover-admin', headers={'X-Bootstrap-Token': token}, json={**body, 'password': PASSWORD, 'reset_mfa': True})
            assert reset.json()['two_step_login_reset'] is True
            assert 'access_token' in (await sign_in(client, email)).json()

            setup = await turn_on(factory, client, user_id, email)
            challenge = (await sign_in(client, email)).json()['challenge']
            headers = bearer(await step_two(client, challenge, code_for(setup['setup_key'])))
            await rewind(factory, user_id)
            code = code_for(setup['setup_key'])
            assert (await client.post('/api/v1/auth/mfa/disable', headers=headers, json={'password': 'Wrong123!', 'code': code})).status_code == 400
            assert (await client.post('/api/v1/auth/mfa/disable', headers=headers, json={'password': PASSWORD, 'code': 'nonsense'})).status_code == 400
            assert (await client.post('/api/v1/auth/mfa/disable', headers=headers, json={'password': PASSWORD, 'code': code})).status_code == 204
            assert (await client.get('/api/v1/auth/me', headers=headers)).status_code == 401
            async with factory() as db:
                assert await db.get(AdminMfa, user_id) is None
                actions = set(await db.scalars(select(AuditLog.action).where(AuditLog.entity_id == user_id)))
            assert {'auth.mfa_enabled', 'auth.mfa_disabled', 'auth.mfa_reset', 'auth.admin_password_recovered'} <= actions
            assert any('turned off' in body for _, body in mails) and any('password was reset' in body for _, body in mails)
    run_local(exercise())


def test_customers_sign_in_as_before_and_cannot_use_two_step_setup(monkeypatch):
    async def exercise():
        async with world(monkeypatch) as (factory, client, _):
            monkeypatch.setattr(settings, 'ADMIN_MFA_REQUIRED', True)
            _, email = await person(factory, 'customer')
            session = await sign_in(client, email)
            assert session.status_code == 200 and session.json()['access_token']
            assert (await client.post('/api/v1/auth/mfa/setup', headers=bearer(session), json={'password': PASSWORD})).status_code == 403
            assert (await client.post('/api/v1/auth/logout-all', headers=bearer(session))).status_code == 204
            assert (await client.get('/api/v1/auth/me', headers=bearer(session))).status_code == 401
    run_local(exercise())


def test_paused_account_answers_the_same_for_right_and_wrong_passwords(monkeypatch):
    async def exercise():
        async with world(monkeypatch) as (factory, client, mails):
            user_id, email = await person(factory, 'customer')
            monkeypatch.setattr(settings, 'LOGIN_ACCOUNT_FAILURE_LIMIT', 6)
            wrong = [await sign_in(client, email, 'Wrong123!') for _ in range(6)]
            right = await sign_in(client, email)
            unknown = await sign_in(client, 'nobody-' + uuid.uuid4().hex + '@example.com')
            assert {item.status_code for item in [*wrong, right, unknown]} == {401}
            assert len({item.text for item in [*wrong, right, unknown]}) == 1
            async with factory() as db:
                user = await db.get(User, user_id)
                assert user.locked_until > datetime.now(UTC)
                user.locked_until = datetime.now(UTC) - timedelta(seconds=1)
                await db.commit()
            assert (await sign_in(client, email)).status_code == 200
            assert mails == []
    run_local(exercise())


def test_strangers_cannot_pause_an_admin_with_two_step_login(monkeypatch):
    async def exercise():
        async with world(monkeypatch) as (factory, client, mails):
            user_id, email = await person(factory)
            await turn_on(factory, client, user_id, email)
            mails.clear()
            monkeypatch.setattr(settings, 'LOGIN_ACCOUNT_FAILURE_LIMIT', 6)
            for _ in range(9):
                assert (await sign_in(client, email, 'Wrong123!')).status_code == 401
            assert (await sign_in(client, email)).json()['status'] == 'mfa_required'
            assert len(mails) == 1 and 'failed sign-in' in mails[0][1]
    run_local(exercise())


def test_one_address_cannot_try_many_accounts(monkeypatch):
    async def exercise():
        async with world(monkeypatch) as (factory, client, _):
            _, email = await person(factory, 'customer')
            monkeypatch.setattr(settings, 'LOGIN_ADDRESS_FAILURE_LIMIT', 3)
            for _ in range(5):
                assert (await sign_in(client, email)).status_code == 200, 'Successful sign-ins are never counted'
            for _ in range(3):
                assert (await sign_in(client, uuid.uuid4().hex + '@example.com')).status_code == 401
            limited = await sign_in(client, uuid.uuid4().hex + '@example.com')
            assert limited.status_code == 429 and int(limited.headers['retry-after']) > 0
    run_local(exercise())


def test_password_guesses_from_a_stolen_session_count_like_failed_sign_ins(monkeypatch):
    async def exercise():
        async with world(monkeypatch) as (factory, client, mails):
            _, email = await person(factory)
            monkeypatch.setattr(settings, 'LOGIN_ACCOUNT_FAILURE_LIMIT', 3)
            headers = bearer(await sign_in(client, email))
            tries = [await client.post('/api/v1/auth/mfa/setup', headers=headers, json={'password': guess}) for guess in ('a', 'b', 'c', PASSWORD)]
            assert [item.status_code for item in tries] == [400, 400, 400, 429]
            assert len(mails) == 1 and 'failed sign-in' in mails[0][1]
            replies = [await client.post('/api/v1/auth/mfa/disable', headers=headers, json={'password': guess, 'code': '000000'}) for guess in ('a', PASSWORD)]
            assert [item.status_code for item in replies] == [409, 409], 'Turning off must not confirm a guess'
    run_local(exercise())


def test_a_session_ended_while_waiting_cannot_change_two_step_login(monkeypatch):
    async def exercise():
        async with world(monkeypatch) as (factory, client, _):
            user_id, email = await person(factory)
            headers = bearer(await sign_in(client, email))
            real = mfa_api._locked

            async def ended_first(db, ident):
                async with factory() as other:
                    (await other.get(User, ident)).auth_version += 1
                    await other.commit()
                return await real(db, ident)
            monkeypatch.setattr(mfa_api, '_locked', ended_first)
            reply = await client.post('/api/v1/auth/mfa/setup', headers=headers, json={'password': PASSWORD})
            assert reply.status_code == 401
            async with factory() as db:
                assert await db.get(AdminMfa, user_id) is None
    run_local(exercise())


def test_sign_out_everywhere_also_ends_a_session_refreshing_at_that_moment(monkeypatch):
    async def exercise():
        async with world(monkeypatch) as (factory, client, _):
            user_id, email = await person(factory, 'customer')
            headers = bearer(await sign_in(client, email))
            real = auth.issue_session

            async def slow(*args, **kwargs):
                result = await real(*args, **kwargs)
                await asyncio.sleep(1)
                return result
            monkeypatch.setattr(auth, 'issue_session', slow)
            refreshing = asyncio.create_task(client.post('/api/v1/auth/session/refresh'))
            await asyncio.sleep(.4)
            ended = await client.post('/api/v1/auth/logout-all', headers=headers)
            assert ended.status_code == 204 and (await refreshing).status_code == 200
            async with factory() as db:
                live = await db.scalars(select(RefreshSession).where(RefreshSession.user_id == user_id, RefreshSession.revoked_at.is_(None)))
                assert list(live) == []
    run_local(exercise())


def test_a_session_without_the_second_step_cannot_outlive_its_setup(monkeypatch):
    async def exercise():
        async with world(monkeypatch) as (factory, client, _):
            user_id, email = await person(factory)
            await sign_in(client, email)
            async with factory() as db:
                db.add(AdminMfa(user_id=user_id, secret_encrypted='fictional', enabled_at=datetime.now(UTC)))
                await db.commit()
            assert (await client.post('/api/v1/auth/session/refresh')).status_code == 401
    run_local(exercise())


def test_a_failed_notice_never_breaks_the_action(monkeypatch):
    async def exercise():
        async with world(monkeypatch) as (factory, client, _):
            user_id, email = await person(factory)

            async def broken(*_):
                raise RuntimeError('fictional mail outage')
            monkeypatch.setattr(security_email, 'deliver', broken)
            await turn_on(factory, client, user_id, email)
            async with factory() as db:
                failed = await db.scalar(select(AuditLog.after).where(AuditLog.action == 'auth.security_email_unacknowledged'))
            assert failed == {'notice': 'mfa_enabled', 'error': 'RuntimeError'}
    run_local(exercise())


def test_a_missing_key_leaves_password_sign_in_working_for_admins_not_set_up(monkeypatch):
    async def exercise():
        async with world(monkeypatch) as (factory, client, _):
            _, email = await person(factory)
            monkeypatch.setattr(settings, 'MFA_ENCRYPTION_KEY', '')
            monkeypatch.setattr(settings, 'ADMIN_MFA_REQUIRED', False)
            headers = bearer(await sign_in(client, email))
            assert (await client.get('/api/v1/admin/users', headers=headers)).status_code == 200
            assert (await client.post('/api/v1/auth/session/refresh')).status_code == 200
            setup = await client.post('/api/v1/auth/mfa/setup', headers=headers, json={'password': PASSWORD})
            assert setup.status_code == 503
    run_local(exercise())


def test_unknown_email_does_the_same_password_work(monkeypatch):
    async def exercise():
        async with world(monkeypatch) as (_, client, _mails):
            checked = []
            real = login_guard.verify_password
            monkeypatch.setattr(login_guard, 'verify_password', lambda password, stored: checked.append(stored) or real(password, stored))
            assert (await sign_in(client, uuid.uuid4().hex + '@example.com')).status_code == 401
            assert len(checked) == 1 and checked[0].split('$')[:3] == get_password_hash('x').split('$')[:3]
    run_local(exercise())
