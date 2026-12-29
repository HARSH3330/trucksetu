"""Security notices to an administrator. No codes, tokens or links, and never a reason for an action to fail.

Notices are queued by the request and sent after its reply, so a slow mail server never slows a reply.
"""
from __future__ import annotations

import asyncio
import contextvars
import logging
import uuid
from typing import Any

from fastapi import HTTPException

from app.core import database
from app.models import AuditLog, User
from app.services.dependencies import get_account_email_delivery

logger = logging.getLogger(__name__)
SEND_TIMEOUT_SECONDS = 10.0
NOTICES = {
    'mfa_enabled': 'Two-step login was turned on for your administrator account.',
    'mfa_disabled': 'Two-step login was turned off for your administrator account.',
    'recovery_code_used': 'A recovery code was used to sign in to your administrator account. That code will not work again.',
    'password_recovered': 'Your administrator password was reset using the server recovery token.',
    'password_recovered_mfa_reset': 'Your administrator password was reset using the server recovery token, and two-step login was turned off.',
    'failed_sign_ins': 'There were many failed sign-in attempts on your administrator account within an hour.',
    'wrong_codes': 'Someone entered your administrator password correctly, then entered five wrong two-step login codes.',
    'password_changed': 'Your administrator password was changed, and you were signed out everywhere.',
    'gave_admin_access': 'Administrator access was given to another account from your administrator account.',
    'removed_admin_access': 'Administrator access was removed from another account, using your administrator account.',
    'became_admin': 'Your TransivoX account was given administrator access. Sign in again with your email and password, not Google. '
                    'Then turn on two-step login in Account help.',
    'no_longer_admin': 'Your TransivoX administrator access was removed. You can still sign in to your normal account.',
}
IF_NOT_YOU = 'If this was not you, change your password and check the audit log in the Control centre.'
# These go to someone who did not take the action themselves.
ENDINGS = dict.fromkeys(('became_admin', 'no_longer_admin'), 'If you did not expect this, contact the owner of the website.')
ENDINGS['password_changed'] = 'If this was not you, someone else may have your password. Contact whoever runs the server to reset it.'
_queued: contextvars.ContextVar[list[tuple[uuid.UUID, str, str]] | None] = contextvars.ContextVar('security_notices', default=None)


async def deliver(recipient: str, message: str) -> bool:
    sender = get_account_email_delivery()
    return bool(await asyncio.wait_for(sender.send(recipient, message), timeout=SEND_TIMEOUT_SECONDS))


def notify_admin(user: User, notice: str) -> None:
    """Queue a notice. Call only after the action it describes is committed."""
    queue = _queued.get()
    if queue is None:
        logger.warning('Security email not queued outside a request: notice=%s', notice)
        return
    queue.append((user.id, user.email, notice))


async def _send(user_id: uuid.UUID, recipient: str, notice: str) -> None:
    message = NOTICES[notice] + '\n\n' + ENDINGS.get(notice, IF_NOT_YOU)
    error = 'NoAcknowledgement'
    try:
        if await deliver(recipient, message):
            return
    except HTTPException:
        error = 'NotConfigured'
    except Exception as exc:  # noqa: BLE001 - class name only; provider text may hold private data
        error = type(exc).__name__
    logger.warning('Security email not sent: notice=%s error=%s', notice, error)
    async with database.get_session_factory()() as db:
        db.add(AuditLog(actor_id=user_id, action='auth.security_email_unacknowledged', entity_type='user', entity_id=user_id,
                        after={'notice': notice, 'error': error}))
        await db.commit()


class SecurityNoticeMiddleware:
    """Pure ASGI: send queued notices once the reply has gone out."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope.get('type') != 'http':
            await self.app(scope, receive, send)
            return
        queue: list[tuple[uuid.UUID, str, str]] = []
        token = _queued.set(queue)
        try:
            await self.app(scope, receive, send)
        finally:
            _queued.reset(token)
            for item in queue:
                try:
                    await _send(*item)
                except Exception as exc:  # noqa: BLE001 - a notice must never break the API
                    logger.warning('Security email audit failed: error=%s', type(exc).__name__)
