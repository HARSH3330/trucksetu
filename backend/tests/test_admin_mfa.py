"""Admin two-step login rules that need no database."""
import re
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.database import get_db
from app.core.middleware import _requests
from app.core.security import create_access_token, create_mfa_challenge, verify_token
from app.main import app
from app.models import User, UserRole
from app.services import admin_mfa

@pytest.fixture(autouse=True)
def own_request_budget():
    _requests.clear()
    yield
    _requests.clear()


RFC_SECRET = b'12345678901234567890'


@pytest.mark.parametrize(('unix', 'code'), [
    (59, '287082'), (1111111109, '081804'), (1111111111, '050471'),
    (1234567890, '005924'), (2000000000, '279037'), (20000000000, '353130'),
])
def test_codes_match_the_published_rfc_6238_values(unix, code):
    assert admin_mfa.totp(RFC_SECRET, unix // 30) == code


def test_one_step_of_clock_drift_is_accepted_and_a_used_step_is_not():
    now = datetime.fromtimestamp(1111111111, UTC)
    step = 1111111111 // 30
    for offset in (-1, 0, 1):
        assert admin_mfa.matching_step(RFC_SECRET, admin_mfa.totp(RFC_SECRET, step + offset), now, 0) == step + offset
    for offset in (-2, 2):
        assert admin_mfa.matching_step(RFC_SECRET, admin_mfa.totp(RFC_SECRET, step + offset), now, 0) is None
    assert admin_mfa.matching_step(RFC_SECRET, admin_mfa.totp(RFC_SECRET, step), now, step) is None
    assert admin_mfa.matching_step(RFC_SECRET, 'abcdef', now, 0) is None


def test_stored_secret_is_encrypted_and_tied_to_one_person(monkeypatch):
    monkeypatch.setattr(settings, 'MFA_ENCRYPTION_KEY', Fernet.generate_key().decode())
    owner, other = uuid.uuid4(), uuid.uuid4()
    stored = admin_mfa.encrypt_secret(owner, RFC_SECRET)
    assert RFC_SECRET.decode() not in stored
    assert admin_mfa.decrypt_secret(owner, stored) == RFC_SECRET
    with pytest.raises(HTTPException) as moved:
        admin_mfa.decrypt_secret(other, stored)
    assert moved.value.status_code == 503


@pytest.mark.parametrize('key', ['', 'not-a-key'])
def test_a_missing_or_invalid_key_refuses_setup_without_details(monkeypatch, key):
    monkeypatch.setattr(settings, 'MFA_ENCRYPTION_KEY', key)
    assert admin_mfa.available() is False
    with pytest.raises(HTTPException) as refused:
        admin_mfa.encrypt_secret(uuid.uuid4(), RFC_SECRET)
    assert refused.value.status_code == 503 and (not key or key not in refused.value.detail)


def test_challenge_cannot_be_used_as_a_session():
    token = create_mfa_challenge(str(uuid.uuid4()), 3)
    claims = verify_token(token, 'mfa')
    assert claims['sv'] == 3 and claims['exp'] - claims['iat'] <= 300
    for kind in ('access', 'refresh'):
        with pytest.raises(Exception):
            verify_token(token, kind)


def signed_in(role, **claims):
    user = User(id=uuid.uuid4(), email='fictional@example.com', full_name='Fictional', password_hash='unused', auth_version=0,
                status='active', email_verified=True, mobile_verified=False, roles=[UserRole(role=role)])

    class Database:
        async def get(self, model, identity, **_):
            return user if model is User and identity == user.id else None

        def __getattr__(self, name):
            raise AssertionError(f'Business code reached the database ({name}) before the second step')

    async def database():
        yield Database()
    return database, {'Authorization': 'Bearer ' + create_access_token({'sub': str(user.id), 'sv': 0, **claims})}


ALLOWED = {'/api/v1/auth/me', '/api/v1/auth/mfa', '/api/v1/auth/mfa/setup', '/api/v1/auth/mfa/enable', '/api/v1/auth/logout-all'}


def authenticated_routes():
    from app.core.routing import _bearer_dependency
    found = []

    def walk(routes, prefix=''):
        for route in routes:
            if hasattr(route, 'dependant') and _bearer_dependency(route.dependant):
                for method in route.methods - {'HEAD', 'OPTIONS'}:
                    found.append((method, prefix + route.path))
            elif hasattr(route, 'original_router'):
                walk(route.original_router.routes, prefix)
            elif hasattr(route, 'routes') and route.routes:
                walk(route.routes, prefix)
    walk(app.routes)
    return sorted(set(found))


def test_every_signed_in_route_refuses_an_admin_without_the_second_step(monkeypatch):
    """Walks the real application, so an endpoint added later is covered without editing this test."""
    monkeypatch.setattr(settings, 'ADMIN_MFA_REQUIRED', True)
    monkeypatch.setattr(settings, 'RATE_LIMIT_PER_MINUTE', 100000)
    # Features that are off refuse before the sign-in check, so turn them on to reach it.
    monkeypatch.setattr(settings, 'ENABLE_LEGACY_PROVIDER_MARKETPLACE', True)
    monkeypatch.setattr(settings, 'ENABLE_PROVIDER_FIRST_PUBLICATION', True)
    monkeypatch.setattr(settings, 'SUPPORT_CHAT_ENABLED', True)  # while off, its routes answer 404 to everyone
    database, headers = signed_in('superadmin')
    routes = authenticated_routes()
    assert len(routes) > 100
    app.dependency_overrides[get_db] = database
    leaks = []
    try:
        with TestClient(app, base_url='http://localhost', raise_server_exceptions=False) as client:
            for method, path in routes:
                if path in ALLOWED:
                    continue
                url = re.sub(r'\{[^}]+\}', str(uuid.uuid4()), path)
                response = client.request(method, url, headers=headers, json={} if method not in {'GET', 'DELETE'} else None)
                if response.status_code != 403 or response.json().get('detail') != admin_mfa.SETUP_REQUIRED:
                    leaks.append((method, path, response.status_code))
            assert client.get('/api/v1/auth/me', headers=headers).status_code == 200
    finally:
        app.dependency_overrides.pop(get_db, None)
    assert leaks == []


@pytest.mark.parametrize(('role', 'required', 'claims', 'blocked'), [
    ('admin', True, {}, True), ('admin', True, {'mfa': True}, False), ('admin', False, {}, False), ('customer', True, {}, False),
])
def test_only_admins_without_the_second_step_are_held_back(monkeypatch, role, required, claims, blocked):
    monkeypatch.setattr(settings, 'ADMIN_MFA_REQUIRED', required)
    user = User(id=uuid.uuid4(), roles=[UserRole(role=role)])
    assert admin_mfa.needs_second_step(user, claims, '/api/v1/admin/users') is blocked
    assert admin_mfa.needs_second_step(user, claims, '/api/v1/auth/me') is False


@pytest.mark.parametrize('typed', ['a\x00b', '\ud800'])
def test_a_password_bcrypt_cannot_hash_is_simply_wrong(typed):
    from app.services.login_guard import password_matches
    assert password_matches(None, typed) is False


def test_new_failure_window_starts_after_an_hour():
    from app.services.login_guard import register_failure
    now = datetime.now(UTC)
    user = User(failed_login_attempts=49, login_failures_since=now - timedelta(minutes=61))
    assert register_failure(user, now, second_step=False) is False
    assert user.failed_login_attempts == 1 and user.login_failures_since == now and user.locked_until is None
