"""Support chat API ("Chat with TransivoX"), contract 2026-12-08 v1.

Users talk to the TransivoX team in their own threads (404 for anyone else's). Admin/superadmin read and reply in
the Control Centre inbox. Everything except GET /support/config is hidden (404) while SUPPORT_CHAT_ENABLED is off.
Notifications are staged in the action's transaction; the admin email alert is sent only after commit.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.api.auth import current_user, require_roles
from app.api.communications import _booking_participants
from app.api.operations import masked_mobile
from app.core.config import settings
from app.core.database import acquire_idempotency_lock, get_db
from app.core.rate_limit import enforce_rate_limit
from app.core.routing import AuthenticationFirstRoute
from app.models import AuditLog, Booking, SupportMessage, SupportThread, User, UserRole
from app.schemas import SupportMessageCreate, SupportStatusUpdate, SupportThreadCreate, SupportTopic
from app.services import support as rules
from app.services.notifications import EventType, notify, notify_many
from app.services.support import send_admin_alert

router = APIRouter(route_class=AuthenticationFirstRoute, prefix='/api/v1', tags=['support'])

MAX_USER_THREADS = 50
MAX_MESSAGES = 500
THREAD_NOT_FOUND = 'Conversation not found'
ADMIN_ROLES = ('admin', 'superadmin')


async def require_support_enabled() -> None:
    if not settings.SUPPORT_CHAT_ENABLED:
        raise HTTPException(status.HTTP_404_NOT_FOUND, 'Not found')


ENABLED = [Depends(require_support_enabled)]


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


# ── Unread rules (SQL) ────────────────────────────────────────────────────────

def _newer_message(roles: tuple[str, ...], last_read: Any) -> ColumnElement[bool]:
    return (select(SupportMessage.id)
            .where(SupportMessage.thread_id == SupportThread.id, SupportMessage.sender_role.in_(roles),
                   or_(last_read.is_(None), SupportMessage.created_at > last_read))
            .correlate(SupportThread).exists())


def user_unread() -> ColumnElement[bool]:
    """An admin or system message the user has not read yet."""
    return _newer_message(('admin', 'system'), SupportThread.user_last_read_at)


def admin_unread() -> ColumnElement[bool]:
    """A user message the team has not read yet."""
    return _newer_message(('user',), SupportThread.admin_last_read_at)


# ── Serialisers ──────────────────────────────────────────────────────────────

def thread_out(thread: Any, booking_public_id: str | None, unread: bool) -> dict[str, object]:
    return {'id': str(thread.id), 'public_id': thread.public_id, 'topic': thread.topic, 'status': thread.status,
            'booking_id': str(thread.booking_id) if thread.booking_id else None, 'booking_public_id': booking_public_id,
            'last_message_at': _iso(thread.last_message_at), 'created_at': _iso(thread.created_at), 'unread': bool(unread)}


def message_out(message: Any) -> dict[str, object]:
    # Admin identity (sender_id) is never shown; the UI labels admin messages "TransivoX Support".
    return {'id': str(message.id), 'sender_role': message.sender_role, 'body': message.body, 'created_at': _iso(message.created_at)}


def admin_thread_out(thread: Any, owner: Any, booking_public_id: str | None, unread: bool, latest_body: str | None) -> dict[str, object]:
    # Minimal operational context: no email, full phone, KYC, OTP, auth or payment data.
    return {**thread_out(thread, booking_public_id, unread),
            'user': {'id': str(owner.id), 'name': owner.full_name, 'roles': sorted(role.role for role in owner.roles),
                     'masked_phone': masked_mobile(owner.mobile)},
            'last_message_preview': rules.preview(latest_body)}


# ── Queries (replaced by recorders in unit tests; exercised against PostgreSQL in integration tests) ──

async def _owned_thread(db: AsyncSession, thread_id: uuid.UUID, user_id: uuid.UUID, *, lock: bool = False) -> SupportThread:
    query = select(SupportThread).where(SupportThread.id == thread_id, SupportThread.user_id == user_id)
    thread = await db.scalar(query.with_for_update() if lock else query)
    if thread is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, THREAD_NOT_FOUND)
    return thread


async def _admin_thread(db: AsyncSession, thread_id: uuid.UUID, *, lock: bool = False) -> SupportThread:
    query = select(SupportThread).where(SupportThread.id == thread_id)
    thread = await db.scalar(query.with_for_update() if lock else query)
    if thread is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, THREAD_NOT_FOUND)
    return thread


async def _find_active_thread(db: AsyncSession, user_id: uuid.UUID, topic: str, booking_id: uuid.UUID | None) -> SupportThread | None:
    same_booking = SupportThread.booking_id.is_(None) if booking_id is None else SupportThread.booking_id == booking_id
    return await db.scalar(select(SupportThread)
                           .where(SupportThread.user_id == user_id, SupportThread.topic == topic, same_booking,
                                  SupportThread.status.in_(rules.ACTIVE_STATUSES))
                           .order_by(SupportThread.last_message_at.desc()).limit(1).with_for_update())


async def _unique_public_id(db: AsyncSession) -> str:
    for _ in range(8):
        candidate = rules.new_public_id()
        if not await db.scalar(select(SupportThread.id).where(SupportThread.public_id == candidate)):
            return candidate
    raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, 'Please try again in a moment.')


async def _thread_messages(db: AsyncSession, thread_id: uuid.UUID, after: datetime | None = None) -> list[SupportMessage]:
    query = select(SupportMessage).where(SupportMessage.thread_id == thread_id)
    if after is not None:
        # Incremental polling: oldest first after the cursor.
        return list(await db.scalars(query.where(SupportMessage.created_at > after)
                                     .order_by(SupportMessage.created_at, SupportMessage.id).limit(MAX_MESSAGES)))
    latest = list(await db.scalars(query.order_by(SupportMessage.created_at.desc(), SupportMessage.id.desc()).limit(MAX_MESSAGES)))
    return latest[::-1]


async def _last_system_at(db: AsyncSession, thread_id: uuid.UUID) -> datetime | None:
    return await db.scalar(select(func.max(SupportMessage.created_at))
                           .where(SupportMessage.thread_id == thread_id, SupportMessage.sender_role == 'system'))


async def _active_admin_ids(db: AsyncSession) -> list[uuid.UUID]:
    return list(await db.scalars(select(UserRole.user_id).join(User, User.id == UserRole.user_id)
                                 .where(UserRole.role.in_(ADMIN_ROLES), User.status == 'active')
                                 .group_by(UserRole.user_id).order_by(UserRole.user_id)))


async def _booking_public_id(db: AsyncSession, booking_id: uuid.UUID | None) -> str | None:
    if booking_id is None:
        return None
    booking = await db.get(Booking, booking_id)
    return booking.public_id if booking else None


async def _admin_view(db: AsyncSession, thread: SupportThread) -> dict[str, object]:
    owner = await db.get(User, thread.user_id)
    unread = await db.scalar(select(admin_unread()).select_from(SupportThread).where(SupportThread.id == thread.id))
    latest = await db.scalar(select(SupportMessage.body).where(SupportMessage.thread_id == thread.id, SupportMessage.sender_role != 'system')
                             .order_by(SupportMessage.created_at.desc(), SupportMessage.id.desc()).limit(1))
    return admin_thread_out(thread, owner, await _booking_public_id(db, thread.booking_id), bool(unread), latest)


# ── Shared write path for user messages ─────────────────────────────────────

async def _add_user_message(db: AsyncSession, thread: SupportThread, user: User, body: str, now: datetime) -> tuple[SupportMessage, bool]:
    """Append a user message (and the offline notice when due), stage admin notifications.

    Returns the message and whether the team should get an email alert (reopened, or the thread was waiting on the user)."""
    previous = thread.status
    new_status, reopened = rules.user_message_status(thread.status, thread.resolved_at, now)
    message = SupportMessage(id=uuid.uuid4(), thread_id=thread.id, sender_id=user.id, sender_role='user', body=body, created_at=now)
    db.add(message)
    latest = now
    if rules.needs_offline_notice(now, await _last_system_at(db, thread.id)):
        latest = now + timedelta(microseconds=1)
        db.add(SupportMessage(id=uuid.uuid4(), thread_id=thread.id, sender_id=None, sender_role='system',
                              body=rules.OFFLINE_MESSAGE, created_at=latest))
    thread.status = new_status
    if reopened:
        thread.resolved_at = None
        db.add(AuditLog(id=uuid.uuid4(), actor_id=user.id, action='support.thread_reopened', entity_type='support_thread',
                        entity_id=thread.id, before={'status': previous}, after={'status': new_status}))
    thread.last_message_at = latest
    thread.user_last_read_at = latest  # the sender has seen everything up to their own message
    await db.flush()
    await notify_many(db, user_ids=await _active_admin_ids(db), event=EventType.SUPPORT_USER_MESSAGE, entity_type='support_thread',
                      entity_id=thread.id, context={'reference': thread.public_id},
                      dedupe_key_prefix=f'support.user_message:{message.id}', actor_id=user.id)
    return message, reopened or previous == 'awaiting_user'


# ── User endpoints ───────────────────────────────────────────────────────────

@router.get('/support/config')
async def support_config(user: User = Depends(current_user)) -> dict[str, object]:
    return {'enabled': bool(settings.SUPPORT_CHAT_ENABLED), 'hours': rules.HOURS_TEXT, 'reply_promise': rules.REPLY_PROMISE,
            'online': rules.is_online(_now())}


@router.get('/support/threads', dependencies=ENABLED)
async def list_threads(db: AsyncSession = Depends(get_db), user: User = Depends(current_user)) -> dict[str, object]:
    rows = (await db.execute(select(SupportThread, Booking.public_id, user_unread())
                             .outerjoin(Booking, Booking.id == SupportThread.booking_id)
                             .where(SupportThread.user_id == user.id)
                             .order_by(SupportThread.last_message_at.desc(), SupportThread.id)
                             .limit(MAX_USER_THREADS))).all()
    return {'items': [thread_out(thread, booking_ref, unread) for thread, booking_ref, unread in rows]}


@router.post('/support/threads', status_code=status.HTTP_201_CREATED, dependencies=ENABLED)
async def create_thread(payload: SupportThreadCreate, request: Request, response: Response, db: AsyncSession = Depends(get_db),
                        user: User = Depends(current_user)) -> dict[str, object]:
    await enforce_rate_limit(request, 'support-thread-create', 5, 3600, str(user.id))
    booking_ref = None
    if payload.booking_id is not None:
        booking = await db.get(Booking, payload.booking_id)
        if booking is None or user.id not in await _booking_participants(db, booking):
            raise HTTPException(status.HTTP_404_NOT_FOUND, 'Booking not found')
        booking_ref = booking.public_id
    now = _now()
    # One active thread per user + topic + booking: serialise this user's creations.
    await acquire_idempotency_lock(db, f'support-thread:{user.id}')
    thread = await _find_active_thread(db, user.id, payload.topic, payload.booking_id)
    if thread is not None:
        _, alert = await _add_user_message(db, thread, user, payload.message, now)
        response.status_code = status.HTTP_200_OK
    else:
        thread = SupportThread(id=uuid.uuid4(), public_id=await _unique_public_id(db), user_id=user.id, topic=payload.topic,
                               booking_id=payload.booking_id, status='open', priority='normal', last_message_at=now, created_at=now)
        db.add(thread)
        db.add(AuditLog(id=uuid.uuid4(), actor_id=user.id, action='support.thread_created', entity_type='support_thread',
                        entity_id=thread.id, after={'topic': payload.topic, 'status': 'open', 'booking_linked': payload.booking_id is not None}))
        await db.flush()
        await _add_user_message(db, thread, user, payload.message, now)
        response.status_code = status.HTTP_201_CREATED
        alert = True
    messages = await _thread_messages(db, thread.id)
    result = {'thread': thread_out(thread, booking_ref, False), 'messages': [message_out(item) for item in messages]}
    public_id, topic = thread.public_id, thread.topic
    await db.commit()
    if alert:
        await send_admin_alert(public_id, topic)
    return result


@router.get('/support/threads/{thread_id}/messages', dependencies=ENABLED)
async def list_messages(thread_id: uuid.UUID, after: datetime | None = Query(default=None), db: AsyncSession = Depends(get_db),
                        user: User = Depends(current_user)) -> dict[str, object]:
    thread = await _owned_thread(db, thread_id, user.id)
    if after is not None and after.tzinfo is None:
        after = after.replace(tzinfo=UTC)
    items = await _thread_messages(db, thread.id, after)
    thread.user_last_read_at = _now()
    booking_ref = await _booking_public_id(db, thread.booking_id)
    result = {'thread': thread_out(thread, booking_ref, False), 'items': [message_out(item) for item in items]}
    # Commit before responding: the client refreshes the unread badge as soon as this returns.
    await db.commit()
    return result


@router.post('/support/threads/{thread_id}/messages', status_code=status.HTTP_201_CREATED, dependencies=ENABLED)
async def post_message(thread_id: uuid.UUID, payload: SupportMessageCreate, request: Request, db: AsyncSession = Depends(get_db),
                       user: User = Depends(current_user)) -> dict[str, object]:
    await enforce_rate_limit(request, 'support-message', 30, 60, str(user.id))
    thread = await _owned_thread(db, thread_id, user.id, lock=True)
    try:
        message, alert = await _add_user_message(db, thread, user, payload.body, _now())
    except rules.SupportConflict as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    result = {'thread': thread_out(thread, await _booking_public_id(db, thread.booking_id), False), 'message': message_out(message)}
    public_id, topic = thread.public_id, thread.topic
    await db.commit()
    if alert:
        await send_admin_alert(public_id, topic)
    return result


@router.get('/support/unread-count', dependencies=ENABLED)
async def unread_count(request: Request, db: AsyncSession = Depends(get_db), user: User = Depends(current_user)) -> dict[str, int]:
    await enforce_rate_limit(request, 'support-unread', 120, 60, str(user.id))
    count = await db.scalar(select(func.count(SupportThread.id)).where(SupportThread.user_id == user.id, user_unread()))
    return {'unread_count': int(count or 0)}


# ── Admin endpoints ──────────────────────────────────────────────────────────

AdminStatusFilter = Literal['active', 'open', 'awaiting_user', 'resolved', 'closed', 'all']


@router.get('/admin/support/threads', dependencies=ENABLED)
async def admin_list_threads(status_filter: AdminStatusFilter = Query(default='active', alias='status'), topic: SupportTopic | None = None,
                             q: str = Query(default='', max_length=100), unread_only: bool = False,
                             page: int = Query(default=1, ge=1, le=10000), page_size: int = Query(default=25, ge=1, le=50),
                             db: AsyncSession = Depends(get_db), _: User = Depends(require_roles(*ADMIN_ROLES))) -> dict[str, object]:
    unread = admin_unread()
    filters: list[ColumnElement[bool]] = []
    if status_filter == 'active':
        filters.append(SupportThread.status.in_(rules.ACTIVE_STATUSES))
    elif status_filter != 'all':
        filters.append(SupportThread.status == status_filter)
    if topic:
        filters.append(SupportThread.topic == topic)
    if unread_only:
        filters.append(unread)
    term = q.strip()
    if term:
        matches = [SupportThread.public_id.icontains(term, autoescape=True), User.full_name.icontains(term, autoescape=True),
                   User.email.icontains(term, autoescape=True)]
        digits = ''.join(ch for ch in term if ch.isdigit())
        if len(digits) >= 4:
            matches.append(User.mobile.contains(digits, autoescape=True))
        filters.append(or_(*matches))
    base = select(SupportThread.id).join(User, User.id == SupportThread.user_id).where(*filters)
    total = int(await db.scalar(select(func.count()).select_from(base.subquery())) or 0)
    # Preview the latest person-written message; the automatic offline notice tells the admin nothing.
    latest_body = (select(SupportMessage.body).where(SupportMessage.thread_id == SupportThread.id, SupportMessage.sender_role != 'system')
                   .order_by(SupportMessage.created_at.desc(), SupportMessage.id.desc()).limit(1)
                   .correlate(SupportThread).scalar_subquery())
    rows = (await db.execute(select(SupportThread, User, Booking.public_id, unread, latest_body)
                             .join(User, User.id == SupportThread.user_id)
                             .outerjoin(Booking, Booking.id == SupportThread.booking_id)
                             .where(*filters)
                             .order_by(case((unread, 0), else_=1), SupportThread.last_message_at.desc(), SupportThread.id)
                             .offset((page - 1) * page_size).limit(page_size))).all()
    return {'items': [admin_thread_out(thread, owner, booking_ref, flag, body) for thread, owner, booking_ref, flag, body in rows],
            'total': total, 'page': page, 'page_size': page_size}


@router.get('/admin/support/threads/{thread_id}', dependencies=ENABLED)
async def admin_thread_detail(thread_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                              _: User = Depends(require_roles(*ADMIN_ROLES))) -> dict[str, object]:
    thread = await _admin_thread(db, thread_id, lock=True)
    items = await _thread_messages(db, thread.id)
    thread.admin_last_read_at = _now()
    await db.flush()
    booking = await db.get(Booking, thread.booking_id) if thread.booking_id else None
    result = {'thread': await _admin_view(db, thread), 'booking': {'public_id': booking.public_id, 'status': booking.status} if booking else None,
              'items': [message_out(item) for item in items]}
    await db.commit()  # the inbox list refreshes right after; the read mark must already be saved
    return result


@router.post('/admin/support/threads/{thread_id}/messages', status_code=status.HTTP_201_CREATED, dependencies=ENABLED)
async def admin_reply(thread_id: uuid.UUID, payload: SupportMessageCreate, db: AsyncSession = Depends(get_db),
                      admin: User = Depends(require_roles(*ADMIN_ROLES))) -> dict[str, object]:
    thread = await _admin_thread(db, thread_id, lock=True)
    try:
        new_status = rules.admin_message_status(thread.status)
    except rules.SupportConflict as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    now = _now()
    previous = thread.status
    message = SupportMessage(id=uuid.uuid4(), thread_id=thread.id, sender_id=admin.id, sender_role='admin', body=payload.body, created_at=now)
    db.add(message)
    thread.status, thread.resolved_at = new_status, None
    thread.last_message_at = thread.admin_last_read_at = now
    db.add(AuditLog(id=uuid.uuid4(), actor_id=admin.id, action='support.admin_replied', entity_type='support_thread', entity_id=thread.id,
                    before={'status': previous}, after={'status': new_status, 'message_id': str(message.id)}))
    await db.flush()
    await notify(db, user_id=thread.user_id, event=EventType.SUPPORT_REPLY, entity_type='support_thread', entity_id=thread.id,
                 context={'reference': thread.public_id}, dedupe_key=f'support.reply:{message.id}:{thread.user_id}', actor_id=admin.id)
    result = {'thread': await _admin_view(db, thread), 'message': message_out(message)}
    await db.commit()
    return result


@router.post('/admin/support/threads/{thread_id}/status', dependencies=ENABLED)
async def admin_change_status(thread_id: uuid.UUID, payload: SupportStatusUpdate, db: AsyncSession = Depends(get_db),
                              admin: User = Depends(require_roles(*ADMIN_ROLES))) -> dict[str, object]:
    thread = await _admin_thread(db, thread_id, lock=True)
    previous = thread.status
    try:
        target = rules.admin_status_change(previous, payload.status)
    except rules.SupportConflict as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    now = _now()
    thread.status = target
    if target == 'resolved':
        thread.resolved_at = now
    elif target == 'open':
        thread.resolved_at = None
    audit = AuditLog(id=uuid.uuid4(), actor_id=admin.id, action='support.status_changed', entity_type='support_thread', entity_id=thread.id,
                     before={'status': previous}, after={'status': target, 'reason': payload.reason})
    db.add(audit)
    await db.flush()
    if target == 'resolved':
        await notify(db, user_id=thread.user_id, event=EventType.SUPPORT_RESOLVED, entity_type='support_thread', entity_id=thread.id,
                     context={'reference': thread.public_id}, dedupe_key=f'support.resolved:{audit.id}:{thread.user_id}', actor_id=admin.id)
    result = {'thread': await _admin_view(db, thread)}
    await db.commit()
    return result
