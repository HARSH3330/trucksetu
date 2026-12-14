"""Protected trigger for the notification-email retry sweep (for a cron job). Disabled unless a token is set."""
from __future__ import annotations

import secrets

from fastapi import APIRouter, Header, HTTPException

from app.core.config import settings
from app.core.database import get_session_factory
from app.services.notification_email import send_due_emails

router = APIRouter(prefix='/api/v1', tags=['notification emails'])


def _authorized(authorization: str | None) -> bool:
    token = settings.NOTIFICATION_EMAIL_SWEEP_TOKEN
    if len(token) < 32 or not authorization or not authorization.startswith('Bearer '):
        return False
    return secrets.compare_digest(authorization.removeprefix('Bearer ').encode(), token.encode())


@router.post('/internal/notification-emails/send')
async def send_notification_emails(authorization: str | None = Header(default=None)) -> dict[str, int]:
    if not _authorized(authorization):
        raise HTTPException(404, 'Not found')
    return await send_due_emails(get_session_factory())
