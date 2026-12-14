"""Email copies of marketplace notifications (bids, picks, lapses, cancellations).

Flow:
1. ``notify()`` stores the in-app notification and, for events in ``EMAIL_EVENTS``, calls ``queue_email`` in the
   SAME transaction. That inserts one ``notification_deliveries`` row (channel ``email``) addressed to the
   recipient's verified, active email unless they turned email off. A rolled-back action therefore queues nothing,
   and a replayed event (same dedupe key) never queues a second email.
2. After each HTTP response, ``EmailDispatchMiddleware`` sends what is due (``send_due_emails``) when the request
   queued something. The same sweep can be triggered by the protected ``/internal`` endpoint so retries also go out.

Emails contain only the already-sanitised notification title/body and a link to the app; never phone numbers,
addresses, OTPs, KYC or payment identifiers.
"""
from __future__ import annotations

import asyncio
import contextvars
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import exists, func, insert, literal, or_, select, true

from app.core.config import settings
from app.models import Notification, NotificationDelivery, NotificationPreference, User
from app.services.communications import SmtpEmailProvider

logger = logging.getLogger(__name__)

EMAIL_EVENTS = frozenset({
    'bid.received',           # customer: a truck owner bid on your load
    'bid.selected',           # truck owner: your bid was picked
    'bid.not_selected',       # truck owner: customer picked another bid (you lost this load)
    'connection.confirmed',   # truck owner: customer paid, assign driver and truck
    'selection.expired',      # truck owner: customer didn't pay in time (you lost this load)
    'selection.lapsed',       # customer: your payment time ran out, load is open again
    'demand.cancelled',       # truck owner: customer cancelled the load you bid on
    'demand.posted',          # every truck owner: a customer posted a new load
})
MAX_ATTEMPTS = 5
RETRY_DELAYS = (timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=30), timedelta(hours=2))
CLAIM_FOR = timedelta(minutes=10)
BATCH = 20
SEND_TIMEOUT_SECONDS = 20.0
SWEEP_BUDGET_SECONDS = 40.0  # keep one request's sweep well inside the serverless time limit; later sweeps send the rest

_queued: contextvars.ContextVar[list[bool] | None] = contextvars.ContextVar('notification_emails_queued', default=None)


def email_enabled() -> bool:
    return bool(settings.NOTIFICATION_EMAILS_ENABLED and settings.SMTP_HOST and settings.EMAIL_FROM)


async def queue_email(db: Any, *, dedupe_key: str, event: str) -> None:
    """Queue one email copy of the notification stored under ``dedupe_key``. Runs in the caller's transaction."""
    if event not in EMAIL_EVENTS or not email_enabled() or db.get_bind().dialect.name != 'postgresql':
        return
    already = exists().where(NotificationDelivery.notification_id == Notification.id, NotificationDelivery.channel == 'email')
    source = (
        select(func.gen_random_uuid(), Notification.id, literal('email'), User.email, literal('queued'), literal(0), func.now())
        .select_from(Notification)
        .join(User, User.id == Notification.user_id)
        .outerjoin(NotificationPreference, NotificationPreference.user_id == User.id)
        .where(Notification.dedupe_key == dedupe_key, User.status == 'active', User.email_verified.is_(true()),
               func.coalesce(NotificationPreference.email, true()).is_(true()), ~already)
    )
    await db.execute(insert(NotificationDelivery).from_select(
        ['id', 'notification_id', 'channel', 'recipient', 'status', 'attempts', 'next_attempt_at'], source))
    marker = _queued.get()
    if marker is not None:
        marker.append(True)


def email_text(title: str, body: str) -> str:
    link = f'\n\nOpen TransivoX: {settings.PUBLIC_FRONTEND_URL}' if settings.PUBLIC_FRONTEND_URL else ''
    return (f'{body}{link}\n\nYou are getting this email because of activity on your TransivoX account. '
            'You can also see this update under Notifications in the app.')


def retry_at(attempts: int, now: datetime) -> datetime | None:
    """When to try again after ``attempts`` failed sends, or None once the email should be marked failed."""
    if attempts >= MAX_ATTEMPTS:
        return None
    return now + RETRY_DELAYS[min(attempts, len(RETRY_DELAYS)) - 1]


async def _claim(db: Any, now: datetime) -> list[tuple[uuid.UUID, str, str, str, int]]:
    """Lock due rows, push their next attempt out so a crash mid-send retries later, and commit the claim."""
    rows = (await db.execute(
        select(NotificationDelivery.id, NotificationDelivery.recipient, Notification.title, Notification.body,
               NotificationDelivery.attempts)
        .join(Notification, Notification.id == NotificationDelivery.notification_id)
        .where(NotificationDelivery.channel == 'email', NotificationDelivery.status == 'queued',
               or_(NotificationDelivery.next_attempt_at.is_(None), NotificationDelivery.next_attempt_at <= now))
        .order_by(NotificationDelivery.next_attempt_at).limit(BATCH)
        .with_for_update(of=NotificationDelivery, skip_locked=True))).all()
    for row in rows:
        item = await db.get(NotificationDelivery, row[0])
        item.attempts = row[4] + 1
        item.next_attempt_at = now + CLAIM_FOR
    await db.commit()
    return [(row[0], row[1], row[2], row[3], row[4] + 1) for row in rows]


async def _send_one(db: Any, claim: tuple, sender_factory: Any, result: dict[str, int]) -> None:
    identity, recipient, title, body, attempts = claim
    error = reference = None
    try:
        sender = sender_factory()
        sender.subject = f'TransivoX: {title}'[:200]
        reference = await asyncio.wait_for(sender.send(recipient, email_text(title, body)), timeout=SEND_TIMEOUT_SECONDS)
    except Exception as exc:  # noqa: BLE001 - one failure must not stop the batch
        error = type(exc).__name__
    item = await db.get(NotificationDelivery, identity)
    now = datetime.now(UTC)
    if error is None:
        item.status, item.sent_at, item.next_attempt_at = 'sent', now, None
        item.provider_reference, item.last_error = str(reference)[:200], None
        result['sent'] += 1
    else:
        item.last_error = error
        item.next_attempt_at = retry_at(attempts, now)
        if item.next_attempt_at is None:
            item.status = 'failed'
            result['failed'] += 1
        else:
            result['retrying'] += 1
        logger.warning('Notification email failed: delivery=%s attempt=%d error=%s', identity, attempts, error)
    await db.commit()


async def send_due_emails(session_factory: Any, *, sender_factory: Any = SmtpEmailProvider) -> dict[str, int]:
    """Send due emails in batches until none are left or the time budget is spent. Never raises for one bad send."""
    result = {'sent': 0, 'retrying': 0, 'failed': 0}
    if not email_enabled():
        return result
    clock = asyncio.get_running_loop().time
    started = clock()
    async with session_factory() as db:
        while clock() - started < SWEEP_BUDGET_SECONDS:
            claimed = await _claim(db, datetime.now(UTC))
            if not claimed:
                break
            for claim in claimed:
                await _send_one(db, claim, sender_factory, result)
    return result


class EmailDispatchMiddleware:
    """Pure ASGI: once a response that queued emails has been sent, deliver what is due."""

    def __init__(self, app: Any, session_factory: Any = None) -> None:
        self.app = app
        self.session_factory = session_factory

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope.get('type') != 'http':
            await self.app(scope, receive, send)
            return
        marker: list[bool] = []
        token = _queued.set(marker)
        try:
            await self.app(scope, receive, send)
        finally:
            _queued.reset(token)
        if marker:
            try:
                from app.core.database import get_session_factory
                await send_due_emails(self.session_factory or get_session_factory())
            except Exception as exc:  # noqa: BLE001 - email trouble must never break the API
                logger.warning('Notification email sweep failed: error=%s', type(exc).__name__)
