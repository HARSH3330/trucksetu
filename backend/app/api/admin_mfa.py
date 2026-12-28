"""Set up, use and turn off two-step login for administrators."""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from jwt import PyJWTError
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import issue_session, require_roles
from app.core.config import settings
from app.core.database import get_db
from app.core.rate_limit import enforce_rate_limit
from app.core.routing import AuthenticationFirstRoute
from app.core.security import verify_password, verify_token
from app.models import AdminMfa, AuditLog, User
from app.services import admin_mfa, login_guard
from app.services.security_email import notify_admin

router = APIRouter(route_class=AuthenticationFirstRoute, prefix='/api/v1/auth/mfa', tags=['two-step login'])
administrator = require_roles('admin', 'superadmin')
WRONG_PASSWORD = "We could not confirm it's you. Check your password and try again."
TIMED_OUT = 'Your sign-in timed out. Enter your email and password again.'


class PasswordInput(BaseModel):
    password: str = Field(min_length=1, max_length=72)


class CodeInput(BaseModel):
    code: str = Field(min_length=6, max_length=40)


class DisableInput(PasswordInput, CodeInput):
    pass


class VerifyInput(CodeInput):
    challenge: str = Field(min_length=20, max_length=2048)


async def _locked(db: AsyncSession, user_id: Any) -> User | None:
    return await db.scalar(select(User).where(User.id == user_id).with_for_update().execution_options(populate_existing=True))


async def _locked_self(db: AsyncSession, user: User) -> User:
    """Lock the signed-in person, refusing a session that was ended while this request waited for the lock."""
    version = user.auth_version  # read first: the locked read refreshes this same object
    record = await _locked(db, user.id)
    if record is None or record.auth_version != version:
        raise HTTPException(401, 'Your session has ended. Please sign in again.')
    return record


def _audit(db: AsyncSession, user: User, action: str, request: Request, **details: object) -> None:
    db.add(AuditLog(actor_id=user.id, action=action, entity_type='user', entity_id=user.id, after=details or None,
                    request_id=getattr(request.state, 'request_id', None), ip_address=request.client.host if request.client else None))


async def _confirm_password(db: AsyncSession, user: User, password: str, request: Request, *, second_step: bool,
                            refused: str = 'auth.mfa_password_refused') -> None:
    """A stolen session must not become a quiet way to guess the password, so misses count like failed sign-ins."""
    now = datetime.now(UTC)
    if not second_step and user.locked_until and user.locked_until > now:
        raise HTTPException(429, 'Too many attempts. Wait 15 minutes and try again.')
    if verify_password(password, user.password_hash):
        return
    limit_reached = login_guard.register_failure(user, now, second_step=second_step)
    _audit(db, user, refused, request)
    await db.commit()
    if limit_reached:
        notify_admin(user, 'failed_sign_ins')
    raise HTTPException(400, WRONG_PASSWORD)


async def _wrong_code(db: AsyncSession, user: User, item: AdminMfa, request: Request, now: datetime) -> HTTPException:
    paused = bool(item.paused_until and item.paused_until > now)
    _audit(db, user, 'auth.mfa_failed', request, paused=paused)
    await db.commit()
    if paused:
        notify_admin(user, 'wrong_codes')
    return HTTPException(400, admin_mfa.WRONG_CODE)


@router.get('')
async def status(user: User = Depends(administrator), db: AsyncSession = Depends(get_db)) -> dict[str, object]:
    enabled = await admin_mfa.active(db, user.id) is not None
    return {'available': admin_mfa.available(), 'required': settings.ADMIN_MFA_REQUIRED, 'enabled': enabled,
            'recovery_codes_left': await admin_mfa.codes_left(db, user.id) if enabled else 0}


@router.post('/setup')
async def setup(payload: PasswordInput, request: Request, user: User = Depends(administrator), db: AsyncSession = Depends(get_db)) -> dict[str, object]:
    await enforce_rate_limit(request, 'mfa-manage', settings.VERIFICATION_RATE_LIMIT, 600, str(user.id))
    record = await _locked_self(db, user)
    await _confirm_password(db, record, payload.password, request, second_step=False)
    if await admin_mfa.active(db, record.id):
        raise HTTPException(409, 'Two-step login is already on. Turn it off first to use a different phone.')
    result = await admin_mfa.begin_setup(db, record)
    _audit(db, record, 'auth.mfa_setup_started', request)
    await db.commit()
    return result


@router.post('/enable')
async def enable(payload: CodeInput, request: Request, user: User = Depends(administrator), db: AsyncSession = Depends(get_db)) -> dict[str, str]:
    await enforce_rate_limit(request, 'mfa-manage', settings.VERIFICATION_RATE_LIMIT, 600, str(user.id))
    record = await _locked_self(db, user)
    item = await db.scalar(select(AdminMfa).where(AdminMfa.user_id == user.id).with_for_update())
    if item is None:
        raise HTTPException(409, 'Start the setup again.')
    if item.enabled_at:
        raise HTTPException(409, 'Two-step login is already on.')
    now = datetime.now(UTC)
    if await admin_mfa.check_code(db, item, payload.code, now) is None:
        await db.commit()
        raise HTTPException(400, 'That code is wrong. Check the setup key and enter the current code from your app.')
    item.enabled_at = now
    await admin_mfa.end_sessions(db, record)
    _audit(db, record, 'auth.mfa_enabled', request)
    await db.commit()
    notify_admin(record, 'mfa_enabled')
    return {'status': 'enabled'}


@router.post('/disable', status_code=204)
async def disable(payload: DisableInput, request: Request, user: User = Depends(administrator), db: AsyncSession = Depends(get_db)) -> None:
    await enforce_rate_limit(request, 'mfa-manage', settings.VERIFICATION_RATE_LIMIT, 600, str(user.id))
    record = await _locked_self(db, user)
    item = await admin_mfa.active(db, record.id, lock=True)
    if item is None:  # before the password check, which would otherwise confirm guesses without a pause
        raise HTTPException(409, 'Two-step login is not on.')
    await _confirm_password(db, record, payload.password, request, second_step=True)
    now = datetime.now(UTC)
    if await admin_mfa.check_code(db, item, payload.code, now) is None:
        raise await _wrong_code(db, record, item, request, now)
    await admin_mfa.remove(db, record.id)
    await admin_mfa.end_sessions(db, record)
    _audit(db, record, 'auth.mfa_disabled', request)
    await db.commit()
    notify_admin(record, 'mfa_disabled')


@router.post('/verify')
async def verify(payload: VerifyInput, request: Request, db: AsyncSession = Depends(get_db)) -> dict[str, object]:
    """Second step of sign-in. 401 means start again; 400 means try another code."""
    try:
        claims = verify_token(payload.challenge, 'mfa')
    except PyJWTError as exc:
        raise HTTPException(401, TIMED_OUT) from exc
    await enforce_rate_limit(request, 'mfa-verify', settings.LOGIN_RATE_LIMIT, 900, str(claims.get('sub')))
    user = await _locked(db, claims['sub'])
    item = await admin_mfa.active(db, claims['sub'], lock=True) if user else None
    if user is None or item is None or user.status != 'active' or claims.get('sv') != int(user.auth_version or 0) or not admin_mfa.is_privileged(user):
        raise HTTPException(401, TIMED_OUT)
    now = datetime.now(UTC)
    method = await admin_mfa.check_code(db, item, payload.code, now)
    if method is None:
        raise await _wrong_code(db, user, item, request, now)
    user.last_login_at = now
    result = await issue_session(user, request, db, mfa_verified_at=now)
    _audit(db, user, 'auth.mfa_passed', request, method=method)
    await db.commit()
    if method == 'recovery_code':
        notify_admin(user, 'recovery_code_used')
    return result


