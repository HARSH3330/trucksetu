"""In-app marketplace notifications: one event catalogue and a transactional ``notify()`` helper.

Callers create the notification inside the same database transaction as the business action and commit it
themselves, so a failed action leaves no notification and a saved action is never left without one.
``dedupe_key`` is unique: retries, double clicks and webhook replays create at most one notification.

Text is built only from whitelisted, non-personal context (route, amount, reference, count) and passed through
``public_text``. Never pass phone numbers, emails, OTPs, exact addresses, KYC details or payment identifiers.
"""
from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Callable, Iterable
from decimal import ROUND_HALF_UP, Decimal
from enum import Enum
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert

from app.models import Notification
from app.services.demand_policy import public_text
from app.services.notification_email import queue_email

logger = logging.getLogger(__name__)

TITLE_MAX = 200
BODY_MAX = 500
CHAT_PREVIEW_MAX = 180
DEDUPE_KEY_MAX = 200
MAX_FANOUT = 200
ALLOWED_CONTEXT_KEYS = frozenset({'route', 'amount', 'reference', 'count'})
_CHAT_CONTEXT_KEYS = frozenset({'message'})
_TEXT_LIMITS = {'route': 120, 'reference': 40}
_CONTROL = re.compile(r'[\x00-\x1f\x7f]+')


class EventType(str, Enum):
    BID_RECEIVED = 'bid.received'
    BID_REVISED = 'bid.revised'
    BID_WITHDRAWN = 'bid.withdrawn'
    BID_SELECTED = 'bid.selected'
    BID_NOT_SELECTED = 'bid.not_selected'
    CONNECTION_CONFIRMED = 'connection.confirmed'
    SELECTION_EXPIRED = 'selection.expired'
    SELECTION_LAPSED = 'selection.lapsed'
    DEMAND_EDITED = 'demand.edited'
    DEMAND_CANCELLED = 'demand.cancelled'
    DEMAND_POSTED = 'demand.posted'
    ASSIGNMENT_CONFIRMED = 'assignment.confirmed'
    REFUND_PROCESSED = 'refund.processed'
    REFUND_FAILED = 'refund.failed'
    CHAT_MESSAGE = 'chat.message'
    SUPPORT_USER_MESSAGE = 'support.user_message'
    SUPPORT_REPLY = 'support.reply'
    SUPPORT_RESOLVED = 'support.resolved'


def format_inr(amount: Decimal | int) -> str:
    """₹ with Indian digit grouping (₹1,18,500). Whole rupees have no decimals; otherwise two places."""
    if isinstance(amount, bool) or not isinstance(amount, (Decimal, int)):
        raise ValueError('Notification amounts must be Decimal or int')
    value = Decimal(amount)
    if not value.is_finite() or value < 0:
        raise ValueError('Notification amounts must be finite and non-negative')
    value = value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    whole, fraction = f'{value:.2f}'.split('.')
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ','.join([*groups, tail])
    return f'₹{whole}' if fraction == '00' else f'₹{whole}.{fraction}'


def _clean_text(value: object, limit: int, key: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f'Notification context "{key}" must be text')
    cleaned = ' '.join(_CONTROL.sub(' ', value).split())
    return (public_text(cleaned) or '')[:limit].strip()


def _validated(event: EventType, context: dict[str, Any]) -> dict[str, Any]:
    allowed = ALLOWED_CONTEXT_KEYS | (_CHAT_CONTEXT_KEYS if event is EventType.CHAT_MESSAGE else frozenset())
    unknown = set(context) - allowed
    if unknown:
        raise ValueError('Notification context contains fields that are not allowed')
    safe: dict[str, Any] = {}
    for key, value in context.items():
        if value is None:
            continue
        if key == 'amount':
            safe[key] = format_inr(value)  # validates type and sign
            safe['_amount_raw'] = str(value)
        elif key == 'count':
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError('Notification count must be a non-negative integer')
            safe[key] = value
        elif key == 'message':
            safe[key] = _clean_text(value, CHAT_PREVIEW_MAX, key)
        else:
            text = _clean_text(value, _TEXT_LIMITS[key], key)
            if text:
                safe[key] = text
    return safe


def _on(route: str | None, prefix: str = ' on ') -> str:
    return f'{prefix}{route}' if route else ''


def _bid_received(c: dict[str, Any]) -> tuple[str, str]:
    amount = f' of {c["amount"]}' if 'amount' in c else ''
    title = f'New bid{amount} on your load{_on(c.get("route"), " ")}'
    count = c.get('count')
    tally = f' You now have {count} bid{"" if count == 1 else "s"} on this load.' if count else ''
    return title, f'A truck owner has placed a bid.{tally} Open your load to compare bids and pick one.'


def _bid_revised(c: dict[str, Any]) -> tuple[str, str]:
    amount = f' to {c["amount"]}' if 'amount' in c else ''
    return (f'A truck owner changed their bid{amount}',
            f'Open your load{_on(c.get("route"), " ")} to see the updated bid.')


_TEMPLATES: dict[EventType, Callable[[dict[str, Any]], tuple[str, str]]] = {
    EventType.BID_RECEIVED: _bid_received,
    EventType.BID_REVISED: _bid_revised,
    EventType.BID_WITHDRAWN: lambda c: (
        f'A truck owner withdrew their bid{_on(c.get("route"))}',
        'You can still pick from the other bids on this load.'),
    EventType.BID_SELECTED: lambda c: (
        f'Your bid was picked{_on(c.get("route"), " for ")}',
        'Waiting for the customer to pay the connection fee. We will tell you once it is confirmed.'),
    EventType.BID_NOT_SELECTED: lambda c: (
        f'The customer picked another bid{_on(c.get("route"))}',
        'Thank you for bidding. You can keep bidding on other open loads.'),
    EventType.CONNECTION_CONFIRMED: lambda c: (
        f'Connection confirmed{_on(c.get("route"), " for ")}',
        'The customer has confirmed your bid. Please assign a driver and truck.'),
    EventType.SELECTION_EXPIRED: lambda c: (
        "The customer didn't finish payment in time",
        f'The selection{_on(c.get("route"))} has lapsed. You can bid on other open loads.'),
    EventType.SELECTION_LAPSED: lambda c: (
        'Your payment time ran out',
        f'The connection fee for your chosen bid{_on(c.get("route"))} was not paid in time. '
        'Your load is open again, so you can pick a bid.'),
    EventType.DEMAND_EDITED: lambda c: (
        f'The customer changed the load{_on(c.get("route"), " ")}',
        'Your earlier bid is no longer active. Please check the new details and bid again.'),
    EventType.DEMAND_CANCELLED: lambda c: (
        f'The customer cancelled the load{_on(c.get("route"), " ")}',
        'No further action is needed from you for this load.'),
    EventType.DEMAND_POSTED: lambda c: (
        f'New load posted{_on(c.get("route"), ": ")}',
        'A customer has posted a new load. Open Loads to see the details and place your bid.'),
    EventType.ASSIGNMENT_CONFIRMED: lambda c: (
        f'Driver assigned for your booking{_on(c.get("reference"), " ")}',
        'The truck owner has assigned a driver and truck. Open your booking to see the details.'),
    EventType.REFUND_PROCESSED: lambda c: (
        f'Your refund{" of " + c["amount"] if "amount" in c else ""} has been processed',
        f'The refund{_on(c.get("reference"), " for ")} has been sent to your original payment method.'),
    EventType.REFUND_FAILED: lambda c: (
        'Your refund could not be completed',
        f'The refund{_on(c.get("reference"), " for ")} did not go through. Our team will look into it.'),
    EventType.CHAT_MESSAGE: lambda c: (
        'New booking message',
        c.get('message') or 'You have a new message about your booking.'),
    # Support chat: context is only the conversation reference; message text never goes into notifications.
    EventType.SUPPORT_USER_MESSAGE: lambda c: (
        'New support message',
        f'Open the support inbox to reply.{" Reference: " + c["reference"] + "." if "reference" in c else ""}'),
    EventType.SUPPORT_REPLY: lambda c: (
        'TransivoX Support replied',
        f'Open your support chat{_on(c.get("reference"), " ")} to read the reply.'),
    EventType.SUPPORT_RESOLVED: lambda c: (
        'Your support conversation was resolved',
        f'We have marked your conversation{_on(c.get("reference"), " ")} as resolved. Reply within 7 days if you still need help.'),
}

_LINK_VIEWS: dict[EventType, str] = {
    EventType.BID_RECEIVED: 'requirements',
    EventType.BID_REVISED: 'requirements',
    EventType.BID_WITHDRAWN: 'requirements',
    EventType.SELECTION_LAPSED: 'requirements',
    EventType.REFUND_PROCESSED: 'requirements',
    EventType.REFUND_FAILED: 'requirements',
    EventType.BID_SELECTED: 'loads',
    EventType.BID_NOT_SELECTED: 'loads',
    EventType.CONNECTION_CONFIRMED: 'loads',
    EventType.SELECTION_EXPIRED: 'loads',
    EventType.DEMAND_EDITED: 'loads',
    EventType.DEMAND_CANCELLED: 'loads',
    EventType.DEMAND_POSTED: 'loads',
    EventType.ASSIGNMENT_CONFIRMED: 'bookings',
    EventType.CHAT_MESSAGE: 'communications',
    EventType.SUPPORT_USER_MESSAGE: 'admin-support',
    EventType.SUPPORT_REPLY: 'support',
    EventType.SUPPORT_RESOLVED: 'support',
}


def link_view_for(event: EventType) -> str:
    return _LINK_VIEWS[EventType(event)]


def _render_safe(event: EventType, safe: dict[str, Any]) -> tuple[str, str]:
    title, body = _TEMPLATES[event](safe)
    return (public_text(title) or '')[:TITLE_MAX], (public_text(body) or '')[:BODY_MAX]


def render(event: EventType, context: dict[str, Any]) -> tuple[str, str]:
    """Return (title, body) for an event. Raises ValueError for non-whitelisted or malformed context."""
    event = EventType(event)
    return _render_safe(event, _validated(event, context))


def _stored_context(safe: dict[str, Any]) -> dict[str, str]:
    stored: dict[str, str] = {}
    for key in ('route', 'reference'):
        if key in safe:
            stored[key] = safe[key]
    if '_amount_raw' in safe:
        stored['amount'] = safe['_amount_raw']
    if 'count' in safe:
        stored['count'] = str(safe['count'])
    return stored


def _check_dedupe_key(dedupe_key: object) -> str:
    if not isinstance(dedupe_key, str) or not dedupe_key.strip() or len(dedupe_key) > DEDUPE_KEY_MAX:
        raise ValueError(f'dedupe_key is required and must be at most {DEDUPE_KEY_MAX} characters')
    return dedupe_key


async def notify(db: Any, *, user_id: uuid.UUID, event: EventType, entity_type: str | None, entity_id: uuid.UUID | None,
                 context: dict[str, Any], dedupe_key: str, actor_id: uuid.UUID | None = None) -> None:
    """Stage one in-app notification in the caller's transaction. Does not commit."""
    dedupe_key = _check_dedupe_key(dedupe_key)
    event = EventType(event)
    safe = _validated(event, context)
    if actor_id is not None and user_id == actor_id:
        return
    title, body = _render_safe(event, safe)
    values = {
        'id': uuid.uuid4(), 'user_id': user_id, 'event_type': event.value, 'title': title, 'body': body,
        'entity_type': entity_type, 'entity_id': entity_id,
        'data': {'link_view': link_view_for(event), **_stored_context(safe)},
        'dedupe_key': dedupe_key, 'actor_id': actor_id,
    }
    if db.get_bind().dialect.name == 'postgresql':
        await db.execute(postgresql_insert(Notification).values(**values).on_conflict_do_nothing(index_elements=['dedupe_key']))
        await queue_email(db, dedupe_key=dedupe_key, event=event.value)
        return
    existing = await db.scalar(select(Notification.id).where(Notification.dedupe_key == dedupe_key))
    if existing is None:
        db.add(Notification(**values))


async def notify_many(db: Any, *, user_ids: Iterable[uuid.UUID], event: EventType, entity_type: str | None,
                      entity_id: uuid.UUID | None, context: dict[str, Any], dedupe_key_prefix: str,
                      actor_id: uuid.UUID | None = None) -> int:
    """Notify distinct recipients (never the actor), at most MAX_FANOUT. Each gets key ``{prefix}:{user_id}``.

    Returns the number of recipients staged (existing duplicates are silently skipped by the unique key)."""
    if not isinstance(dedupe_key_prefix, str) or not dedupe_key_prefix.strip() or len(dedupe_key_prefix) > DEDUPE_KEY_MAX - 37:
        raise ValueError('dedupe_key_prefix is required and must leave room for the recipient id')
    recipients: list[uuid.UUID] = []
    seen: set[uuid.UUID] = set()
    for user_id in user_ids:
        if user_id in seen or (actor_id is not None and user_id == actor_id):
            continue
        seen.add(user_id)
        recipients.append(user_id)
    if len(recipients) > MAX_FANOUT:
        logger.warning('Notification fan-out capped: event=%s recipients=%d cap=%d', EventType(event).value, len(recipients), MAX_FANOUT)
        recipients = recipients[:MAX_FANOUT]
    for user_id in recipients:
        await notify(db, user_id=user_id, event=event, entity_type=entity_type, entity_id=entity_id, context=context,
                     dedupe_key=f'{dedupe_key_prefix}:{user_id}', actor_id=actor_id)
    return len(recipients)
