"""An administrator changes their own password. The public password reset refuses administrators."""
from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.admin_mfa import _audit, _confirm_password, _locked_self, _wrong_code, administrator
from app.api.auth import strong_admin_password
from app.core.config import settings
from app.core.database import get_db
from app.core.rate_limit import enforce_rate_limit
from app.core.routing import AuthenticationFirstRoute
from app.core.security import get_password_hash
from app.models import User
from app.services import admin_mfa, login_guard
from app.services.security_email import notify_admin

router = APIRouter(route_class=AuthenticationFirstRoute, prefix='/api/v1/auth', tags=['administrator password'])


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=72)
    new_password: str = Field(min_length=14, max_length=72)
    # Needed only while two-step login is on.
    code: str = Field(default='', max_length=40)

    @field_validator('new_password')
    @classmethod
    def strong(cls, value: str) -> str:
        return strong_admin_password(value)


@router.post('/admin-password', status_code=204)
async def change_password(payload: PasswordChange, request: Request, user: User = Depends(administrator), db: AsyncSession = Depends(get_db)) -> None:
    await enforce_rate_limit(request, 'admin-password', settings.VERIFICATION_RATE_LIMIT, 600, str(user.id))
    record = await _locked_self(db, user)
    item = await admin_mfa.active(db, record.id, lock=True)
    await _confirm_password(db, record, payload.current_password, request, second_step=item is not None, refused='auth.password_change_refused')
    if payload.new_password == payload.current_password:
        raise HTTPException(400, 'Choose a new password that is different from the current one.')
    method = None
    if item is not None:
        if not payload.code.strip():
            raise HTTPException(400, 'Enter a code from your authenticator app, or a recovery code.')
        now = datetime.now(UTC)
        method = await admin_mfa.check_code(db, item, payload.code, now)
        if method is None:
            raise await _wrong_code(db, record, item, request, now)
    record.password_hash = get_password_hash(payload.new_password)
    login_guard.clear_failures(record)
    await admin_mfa.end_sessions(db, record)
    _audit(db, record, 'auth.password_changed', request, sessions_revoked=True)
    await db.commit()
    notify_admin(record, 'password_changed')
    if method == 'recovery_code':
        notify_admin(record, 'recovery_code_used')
