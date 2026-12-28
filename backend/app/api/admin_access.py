"""The superadmin gives administrator access to an existing account, or takes it away. Never creates a superadmin."""
from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.admin_mfa import _confirm_password, _locked_self
from app.api.auth import require_roles
from app.core.config import settings
from app.core.database import get_db
from app.core.rate_limit import enforce_rate_limit
from app.core.routing import AuthenticationFirstRoute
from app.models import AuditLog, User, UserRole
from app.services import admin_mfa
from app.services.security_email import notify_admin

router = APIRouter(route_class=AuthenticationFirstRoute, prefix='/api/v1/admin/users', tags=['administrator access'])
# An administrator approves trucks and drivers, so these accounts could approve themselves.
TRUCK_ROLES = frozenset({'provider', 'fleet_owner', 'driver'})

PASSWORD_EVENTS = ('auth.password_reset', 'auth.google_signup', 'auth.google_signin')


class AdminAccess(BaseModel):
    access: Literal['grant', 'remove']
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=2000)]
    password: str = Field(min_length=1, max_length=72)


def _refusal(target: User, roles: set[str], access: str) -> str | None:
    if access == 'remove':
        return None if 'admin' in roles else 'This account does not have admin access.'
    if 'admin' in roles:
        return 'This account already has admin access.'
    if target.status != 'active':
        return 'This account is suspended. Reactivate it before giving admin access.'
    if not target.email_verified:
        return 'This account has not verified its email yet. Ask them to verify it first.'
    if roles & TRUCK_ROLES:
        return 'Truck owners and drivers cannot be admins, because admins approve trucks and drivers.'
    return None


async def _google_only(db: AsyncSession, user_id: uuid.UUID) -> bool:
    """Google sign-up, or Google taking over an unverified account, leaves a random password nobody knows."""
    rows = await db.scalars(select(AuditLog).where(AuditLog.entity_id == user_id, AuditLog.action.in_(PASSWORD_EVENTS)).order_by(AuditLog.created_at.desc()))
    for row in rows:
        if row.action == 'auth.password_reset':
            return False
        if row.action == 'auth.google_signup' or (row.after or {}).get('unverified_account_secured'):
            return True
    return False


@router.post('/{user_id}/admin-access')
async def change_admin_access(user_id: uuid.UUID, payload: AdminAccess, request: Request, owner: User = Depends(require_roles('superadmin')),
                              db: AsyncSession = Depends(get_db)) -> dict[str, object]:
    await enforce_rate_limit(request, 'admin-access', settings.VERIFICATION_RATE_LIMIT, 600, str(owner.id))
    record = await _locked_self(db, owner)
    second_step = await admin_mfa.active(db, record.id) is not None
    await _confirm_password(db, record, payload.password, request, second_step=second_step, refused='admin.access_password_refused')
    target = await db.scalar(select(User).options(selectinload(User.roles)).where(User.id == user_id)
                             .with_for_update().execution_options(populate_existing=True))
    if target is None:
        raise HTTPException(404, 'Account not found')
    before = {role.role for role in target.roles}
    if target.id == record.id or 'superadmin' in before:
        raise HTTPException(403, 'The owner account cannot be changed here')
    refusal = _refusal(target, before, payload.access)
    if refusal:
        raise HTTPException(409, refusal)
    if payload.access == 'grant' and await _google_only(db, target.id):
        raise HTTPException(409, 'This person only signs in with Google, and admins need a password. Ask them to open Account help, then Recover password, to set one first.')

    details: dict[str, object] = {'reason': payload.reason, 'sessions_revoked': True}
    if payload.access == 'grant':
        target.roles.append(UserRole(role='admin'))
        after = before | {'admin'}
    else:
        target.roles[:] = [role for role in target.roles if role.role != 'admin']
        after = before - {'admin'}
        details['two_step_login_removed'] = await admin_mfa.remove(db, target.id)
    # Sign in again either way, so no session keeps the old access.
    await admin_mfa.end_sessions(db, target)
    given = payload.access == 'grant'
    db.add(AuditLog(actor_id=record.id, action='admin.access_given' if given else 'admin.access_removed', entity_type='user', entity_id=target.id,
                    before={'roles': sorted(before)}, after={'roles': sorted(after), **details},
                    request_id=getattr(request.state, 'request_id', None), ip_address=request.client.host if request.client else None))
    await db.commit()
    notify_admin(record, 'gave_admin_access' if given else 'removed_admin_access')
    notify_admin(target, 'became_admin' if given else 'no_longer_admin')
    return {'id': str(target.id), 'roles': sorted(after)}
