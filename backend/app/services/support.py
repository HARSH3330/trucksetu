"""Support chat ("Chat with TransivoX") rules (design 2026-12-08, contract v1).

The pure functions here hold the business rules (status transitions, the 7-day reopen window, support hours,
message-text cleaning, public ids) and are unit tested without a database. ``send_admin_alert`` is the only
side effect: a best-effort, content-free email to the team inbox that never raises.
"""
from __future__ import annotations

import asyncio
import logging
import secrets
import unicodedata
from datetime import datetime, time, timedelta
from typing import Final

from app.core.config import settings
from app.core.time import INDIA
from app.services.communications import SmtpEmailProvider

logger = logging.getLogger(__name__)

TOPICS: Final = ('booking', 'payment', 'verification', 'account', 'other')
STATUSES: Final = ('open', 'awaiting_user', 'resolved', 'closed')
ACTIVE_STATUSES: Final = frozenset({'open', 'awaiting_user'})
ADMIN_TARGET_STATUSES: Final = frozenset({'resolved', 'closed', 'open'})

BODY_MAX: Final = 2000
PREVIEW_MAX: Final = 120
REOPEN_WINDOW: Final = timedelta(days=7)
OFFLINE_NOTICE_GAP: Final = timedelta(hours=12)
OPENS_AT: Final = time(10, 0)
CLOSES_AT: Final = time(18, 0)

HOURS_TEXT: Final = 'Mon–Fri, 10am–6pm IST'
REPLY_PROMISE: Final = 'We usually reply within 2 hours.'
OFFLINE_MESSAGE: Final = "We're offline right now. We'll reply after 10am IST on the next working day."
CLOSED_DETAIL: Final = 'This conversation is closed. Please start a new one.'
ADMIN_CLOSED_DETAIL: Final = 'This conversation is closed.'
SAME_STATUS_DETAIL: Final = 'This conversation already has that status.'
ALERT_SUBJECT: Final = 'TransivoX support: new message'
ALERT_TIMEOUT_SECONDS: Final = 20

# Bidirectional-text overrides can disguise what an admin reads; they are format (Cf) characters, not Cc.
_BIDI_CONTROLS: Final = frozenset('‪‫‬‭‮⁦⁧⁨⁩')


class SupportConflict(ValueError):
    """The requested change is not allowed in the thread's current state (HTTP 409)."""


def is_online(now: datetime) -> bool:
    """Support hours: Monday–Friday, 10:00–18:00 Asia/Kolkata (same as the site footer)."""
    if now.tzinfo is None:
        raise ValueError('Support hours need a timezone-aware time')
    local = now.astimezone(INDIA)
    return local.weekday() < 5 and OPENS_AT <= local.time() < CLOSES_AT


def needs_offline_notice(now: datetime, last_system_message_at: datetime | None) -> bool:
    """Add the offline notice when outside hours, unless the thread already got one in the last 12 hours."""
    if is_online(now):
        return False
    return last_system_message_at is None or now - last_system_message_at >= OFFLINE_NOTICE_GAP


def clean_body(value: str) -> str:
    """Drop control characters (keeping line breaks) and surrounding whitespace."""
    text = value.replace('\r\n', '\n').replace('\r', '\n')
    kept = ''.join(ch for ch in text if ch == '\n' or (unicodedata.category(ch) != 'Cc' and ch not in _BIDI_CONTROLS))
    return kept.strip()


def user_message_status(status: str, resolved_at: datetime | None, now: datetime) -> tuple[str, bool]:
    """Status after a user message and whether that message reopened a resolved thread."""
    if status in ACTIVE_STATUSES:
        return 'open', False
    if status == 'resolved' and resolved_at is not None and now - resolved_at <= REOPEN_WINDOW:
        return 'open', True
    raise SupportConflict(CLOSED_DETAIL)


def admin_message_status(status: str) -> str:
    if status == 'closed':
        raise SupportConflict(ADMIN_CLOSED_DETAIL)
    return 'awaiting_user'


def admin_status_change(current: str, target: str) -> str:
    if target not in ADMIN_TARGET_STATUSES:
        raise ValueError('Unsupported support status')
    if current == target:
        raise SupportConflict(SAME_STATUS_DETAIL)
    return target


def new_public_id() -> str:
    return 'SUP-' + secrets.token_hex(3).upper()


def preview(body: str | None) -> str:
    return (body or '')[:PREVIEW_MAX]


def alert_body(public_id: str, topic: str) -> str:
    return (f'A support conversation needs a reply.\n\nReference: {public_id}\nTopic: {topic}\n\n'
            'Open the Control Centre support inbox to read and reply.')


async def send_admin_alert(public_id: str, topic: str) -> None:
    """Best-effort email to SUPPORT_ALERT_EMAIL after commit. Never raises; never includes message text."""
    recipient = settings.SUPPORT_ALERT_EMAIL.strip()
    if not recipient or not settings.SMTP_HOST or not settings.EMAIL_FROM:
        return
    try:
        sender = SmtpEmailProvider()
        sender.subject = ALERT_SUBJECT
        await asyncio.wait_for(sender.send(recipient, alert_body(public_id, topic)), timeout=ALERT_TIMEOUT_SECONDS)
    except Exception as exc:  # noqa: BLE001 - the alert must never fail the user's request
        logger.warning('Support alert email failed: reference=%s error=%s', public_id, type(exc).__name__)
