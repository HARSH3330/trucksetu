"""Two-step login for administrators: authenticator-app codes (RFC 6238) and single-use recovery codes.

The app secret is stored encrypted with MFA_ENCRYPTION_KEY and tied to its owner; recovery codes are stored hashed.
Callers hold the user's row lock, so a code or recovery code is spent once even under simultaneous requests.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import struct
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote, urlencode

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException
from sqlalchemy import delete, func, select, update

from app.core import alerts
from app.core.config import settings
from app.core.security import hash_token
from app.models import AdminMfa, AdminMfaRecoveryCode, RefreshSession, User

PRIVILEGED_ROLES = frozenset({'admin', 'superadmin'})
STEP_SECONDS = 30
MAX_WRONG_CODES = 5
PAUSE = timedelta(minutes=15)
RECOVERY_CODES = 10
SETUP_REQUIRED = 'Set up two-step login in Account help before using admin tools.'
WRONG_CODE = 'That code is wrong or was already used. Try the next code from your app, or a recovery code.'
# All an administrator can reach until this session has passed the second step.
ALLOWED_BEFORE_SECOND_STEP = frozenset({
    '/api/v1/auth/me', '/api/v1/auth/mfa', '/api/v1/auth/mfa/setup', '/api/v1/auth/mfa/enable', '/api/v1/auth/logout-all',
})


def is_privileged(user: User) -> bool:
    return any(role.role in PRIVILEGED_ROLES for role in user.roles)


def needs_second_step(user: User, claims: dict[str, Any], path: str) -> bool:
    return bool(settings.ADMIN_MFA_REQUIRED and is_privileged(user) and not claims.get('mfa')
                and path.rstrip('/') not in ALLOWED_BEFORE_SECOND_STEP)


def _cipher() -> Fernet:
    try:
        return Fernet(settings.MFA_ENCRYPTION_KEY.encode())
    except ValueError as exc:
        raise HTTPException(503, 'Two-step login is not configured on the server') from exc


def available() -> bool:
    try:
        _cipher()
    except HTTPException:
        return False
    return True


def encrypt_secret(user_id: uuid.UUID, secret: bytes) -> str:
    return _cipher().encrypt(user_id.bytes + secret).decode()


def decrypt_secret(user_id: uuid.UUID, stored: str) -> bytes:
    try:
        value = _cipher().decrypt(stored.encode())
    except InvalidToken as exc:
        raise HTTPException(503, 'Two-step login could not be checked. Contact the platform operator.') from exc
    if value[:16] != user_id.bytes:
        raise HTTPException(503, 'Two-step login could not be checked. Contact the platform operator.')
    return value[16:]


def totp(secret: bytes, step: int) -> str:
    digest = hmac.new(secret, struct.pack('>Q', step), hashlib.sha1).digest()
    offset = digest[-1] & 15
    return f'{(int.from_bytes(digest[offset:offset + 4], "big") & 0x7FFFFFFF) % 1_000_000:06d}'


def matching_step(secret: bytes, code: str, now: datetime, last_used: int) -> int | None:
    """The unused time step this code belongs to, allowing one step of clock drift either way."""
    current = int(now.timestamp()) // STEP_SECONDS
    found = None
    for step in (current - 1, current, current + 1):
        if hmac.compare_digest(totp(secret, step).encode(), code.encode()) and step > last_used:
            found = step
    return found


def _recovery_hash(code: str) -> str:
    return hash_token(re.sub(r'[\s-]', '', code).upper())


async def active(db: Any, user_id: uuid.UUID, *, lock: bool = False) -> AdminMfa | None:
    query = select(AdminMfa).where(AdminMfa.user_id == user_id, AdminMfa.enabled_at.is_not(None))
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    return await db.scalar(query)


async def begin_setup(db: Any, user: User) -> dict[str, Any]:
    """Replace any unfinished setup. Nothing is enforced until ``enable`` proves the app works."""
    secret = secrets.token_bytes(20)
    encrypted = encrypt_secret(user.id, secret)
    await remove(db, user.id)
    db.add(AdminMfa(user_id=user.id, secret_encrypted=encrypted))
    await db.flush()
    codes = []
    for _ in range(RECOVERY_CODES):
        raw = base64.b32encode(secrets.token_bytes(10)).decode()
        codes.append('-'.join(raw[i:i + 4] for i in range(0, 16, 4)))
        db.add(AdminMfaRecoveryCode(id=uuid.uuid4(), user_id=user.id, code_hash=_recovery_hash(raw)))
    key = base64.b32encode(secret).decode()
    link = f'otpauth://totp/{quote("TransivoX:" + user.email, safe=":")}?' + urlencode({'secret': key, 'issuer': 'TransivoX'})
    return {'setup_key': ' '.join(key[i:i + 4] for i in range(0, 32, 4)), 'app_link': link, 'recovery_codes': codes}


async def check_code(db: Any, item: AdminMfa, code: str, now: datetime) -> str | None:
    """Spend an app code or recovery code. Returns how it matched, or None after counting a wrong one.

    Recovery codes are too long to guess, so they work during a pause: someone who knows the password can keep
    app codes paused, but cannot keep the owner out.
    """
    typed = re.sub(r'\s', '', code)
    app_code = re.fullmatch(r'[0-9]{6}', typed) is not None
    if not app_code and item.enabled_at is not None:
        spent = await db.execute(update(AdminMfaRecoveryCode).where(
            AdminMfaRecoveryCode.user_id == item.user_id, AdminMfaRecoveryCode.code_hash == _recovery_hash(typed),
            AdminMfaRecoveryCode.used_at.is_(None)).values(used_at=now))
        if spent.rowcount == 1:
            item.failed_attempts, item.paused_until = 0, None
            return 'recovery_code'
    if item.paused_until and item.paused_until > now:
        raise HTTPException(429, 'Too many wrong codes. Wait 15 minutes, or use a recovery code.')
    if app_code:
        try:
            secret = decrypt_secret(item.user_id, item.secret_encrypted)
        except HTTPException as exc:
            # Usually a changed or missing MFA_ENCRYPTION_KEY, which stops every administrator signing in.
            await alerts.report(exc.__cause__ or exc, request_id='unknown', method='', route='two-step login')
            raise
        step = matching_step(secret, typed, now, item.last_used_step or 0)
        if step is not None:
            item.last_used_step, item.failed_attempts, item.paused_until = step, 0, None
            return 'app'
    item.failed_attempts = (item.failed_attempts or 0) + 1
    if item.failed_attempts >= MAX_WRONG_CODES:
        item.failed_attempts, item.paused_until = 0, now + PAUSE
    return None


async def codes_left(db: Any, user_id: uuid.UUID) -> int:
    return int(await db.scalar(select(func.count()).select_from(AdminMfaRecoveryCode).where(
        AdminMfaRecoveryCode.user_id == user_id, AdminMfaRecoveryCode.used_at.is_(None))) or 0)


async def remove(db: Any, user_id: uuid.UUID) -> bool:
    """Delete two-step login for one person. True when it had been switched on."""
    was_on = await active(db, user_id) is not None
    await db.execute(delete(AdminMfaRecoveryCode).where(AdminMfaRecoveryCode.user_id == user_id))
    await db.execute(delete(AdminMfa).where(AdminMfa.user_id == user_id))
    return was_on


async def end_sessions(db: Any, user: User) -> None:
    """End every session, including access tokens already handed out."""
    user.auth_version = int(user.auth_version or 0) + 1
    await db.execute(update(RefreshSession).where(
        RefreshSession.user_id == user.id, RefreshSession.revoked_at.is_(None)).values(revoked_at=datetime.now(UTC)))
