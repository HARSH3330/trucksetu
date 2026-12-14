"""Support chat ("Chat with TransivoX"): rules, schemas, notifications, alerts and route behaviour.

No database, no network and no SMTP: route helpers that query PostgreSQL are replaced with recorders; the real
queries are exercised in tests/integration/test_support_chat_database.py.
"""
from __future__ import annotations

import logging
import re
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.responses import Response

from app.api import support as api
from app.api.auth import current_user
from app.core.config import settings
from app.core.database import get_db
from app.core.security import create_access_token
from app.main import app
from app.models import AuditLog, SupportMessage, SupportThread
from app.schemas import SupportMessageCreate, SupportStatusUpdate, SupportThreadCreate
from app.services import support as rules
from app.services.notifications import EventType, link_view_for, render

KOLKATA = ZoneInfo('Asia/Kolkata')


def ist(year, month, day, hour, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=KOLKATA).astimezone(UTC)


# 2026-12-07 is a Monday; 2026-12-12 a Saturday; 2026-12-13 a Sunday.
MONDAY_NOON = ist(2026, 12, 7, 12)
SUNDAY_NOON = ist(2026, 12, 13, 12)


@pytest.fixture(autouse=True)
def fresh_request_budget(monkeypatch):
    """API tests must not use up the shared per-IP middleware budget that later test files rely on."""
    from collections import defaultdict, deque
    monkeypatch.setattr('app.core.middleware._requests', defaultdict(deque))


# ── Pure rules ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize('moment,online', [
    (ist(2026, 12, 7, 10, 0), True),     # Monday opening minute
    (ist(2026, 12, 7, 9, 59), False),    # Monday before opening
    (ist(2026, 12, 11, 17, 59), True),   # Friday last minute
    (ist(2026, 12, 11, 18, 0), False),   # Friday closing time
    (ist(2026, 12, 12, 12, 0), False),   # Saturday
    (SUNDAY_NOON, False),                # Sunday
    (datetime(2026, 12, 8, 4, 30, tzinfo=UTC), True),  # 10:00 IST on a Tuesday, given in UTC
])
def test_support_hours_are_monday_to_friday_ten_to_six_india_time(moment, online):
    assert rules.is_online(moment) is online


def test_support_hours_refuse_naive_times():
    with pytest.raises(ValueError):
        rules.is_online(datetime(2026, 12, 7, 12))


def test_offline_notice_is_added_at_most_once_in_twelve_hours():
    assert rules.needs_offline_notice(SUNDAY_NOON, None) is True
    assert rules.needs_offline_notice(SUNDAY_NOON, SUNDAY_NOON - timedelta(hours=11)) is False
    assert rules.needs_offline_notice(SUNDAY_NOON, SUNDAY_NOON - timedelta(hours=13)) is True
    assert rules.needs_offline_notice(MONDAY_NOON, None) is False


def test_user_message_keeps_active_threads_open_and_reopens_recently_resolved_ones():
    now = MONDAY_NOON
    assert rules.user_message_status('open', None, now) == ('open', False)
    assert rules.user_message_status('awaiting_user', None, now) == ('open', False)
    assert rules.user_message_status('resolved', now - timedelta(days=3), now) == ('open', True)
    assert rules.user_message_status('resolved', now - timedelta(days=7), now) == ('open', True)


@pytest.mark.parametrize('status,resolved_days_ago', [('resolved', 8), ('closed', None), ('closed', 1), ('resolved', None)])
def test_user_cannot_post_to_closed_or_long_resolved_threads(status, resolved_days_ago):
    resolved_at = MONDAY_NOON - timedelta(days=resolved_days_ago) if resolved_days_ago is not None else None
    with pytest.raises(rules.SupportConflict) as failure:
        rules.user_message_status(status, resolved_at, MONDAY_NOON)
    assert str(failure.value) == 'This conversation is closed. Please start a new one.'


def test_admin_replies_wait_on_the_user_unless_the_thread_is_closed():
    for status in ('open', 'awaiting_user', 'resolved'):
        assert rules.admin_message_status(status) == 'awaiting_user'
    with pytest.raises(rules.SupportConflict):
        rules.admin_message_status('closed')


def test_admin_status_change_rejects_the_same_status():
    assert rules.admin_status_change('open', 'resolved') == 'resolved'
    assert rules.admin_status_change('closed', 'open') == 'open'
    with pytest.raises(rules.SupportConflict):
        rules.admin_status_change('resolved', 'resolved')


def test_public_ids_are_sup_plus_six_uppercase_hex():
    ids = {rules.new_public_id() for _ in range(50)}
    assert all(re.fullmatch(r'SUP-[0-9A-F]{6}', value) for value in ids)
    assert len(ids) > 1


def test_message_text_loses_control_characters_and_surrounding_space():
    assert rules.clean_body('  hi\x00\x07 there‮ \r\n next  ') == 'hi there \n next'
    assert rules.clean_body('\x00\x1b\t ') == ''


# ── Schemas ───────────────────────────────────────────────────────────────────

def test_thread_create_bounds_topic_and_message():
    good = SupportThreadCreate(topic='payment', message='  Refund not received \x00 ')
    assert good.message == 'Refund not received' and good.booking_id is None
    assert len(SupportThreadCreate(topic='other', message='x' * 2000).message) == 2000
    for bad in [dict(topic='legal', message='hello'), dict(topic='other', message='   \x00 '),
                dict(topic='other', message='x' * 2001), dict(topic='other', message='hi', booking_id='not-a-uuid')]:
        with pytest.raises(ValidationError):
            SupportThreadCreate(**bad)


def test_message_body_bounds():
    assert SupportMessageCreate(body=' ok ').body == 'ok'
    for bad in ['', ' \t ', 'x' * 2001]:
        with pytest.raises(ValidationError):
            SupportMessageCreate(body=bad)


def test_status_update_requires_a_reason_to_close():
    assert SupportStatusUpdate(status='resolved').reason is None
    assert SupportStatusUpdate(status='closed', reason='  Duplicate of SUP-ABC123  ').reason == 'Duplicate of SUP-ABC123'
    for bad in [dict(status='closed'), dict(status='closed', reason='ab'), dict(status='closed', reason='x' * 501),
                dict(status='awaiting_user'), dict(status='open', reason='no')]:
        with pytest.raises(ValidationError):
            SupportStatusUpdate(**bad)


# ── Notifications ─────────────────────────────────────────────────────────────

def test_support_notifications_use_only_the_reference():
    title, body = render(EventType.SUPPORT_USER_MESSAGE, {'reference': 'SUP-7F3A9C'})
    assert title == 'New support message'
    assert body.startswith('Open the support inbox to reply.') and 'SUP-7F3A9C' in body
    assert render(EventType.SUPPORT_REPLY, {'reference': 'SUP-7F3A9C'})[0] == 'TransivoX Support replied'
    assert all(render(EventType.SUPPORT_RESOLVED, {'reference': 'SUP-7F3A9C'}))
    assert EventType.SUPPORT_USER_MESSAGE.value == 'support.user_message'
    assert EventType.SUPPORT_REPLY.value == 'support.reply' and EventType.SUPPORT_RESOLVED.value == 'support.resolved'
    assert link_view_for(EventType.SUPPORT_USER_MESSAGE) == 'admin-support'
    assert link_view_for(EventType.SUPPORT_REPLY) == 'support' and link_view_for(EventType.SUPPORT_RESOLVED) == 'support'
    for event in (EventType.SUPPORT_USER_MESSAGE, EventType.SUPPORT_REPLY, EventType.SUPPORT_RESOLVED):
        with pytest.raises(ValueError):
            render(event, {'message': 'my phone is 9876543210'})


# ── Admin email alert ─────────────────────────────────────────────────────────

class RecordingSmtp:
    sent: list[tuple[str, str, str]] = []
    failure: Exception | None = None

    def __init__(self):
        self.subject = 'unset'

    async def send(self, recipient, message):
        if RecordingSmtp.failure:
            raise RecordingSmtp.failure
        RecordingSmtp.sent.append((self.subject, recipient, message))
        return 'accepted'


@pytest.fixture
def smtp(monkeypatch):
    RecordingSmtp.sent, RecordingSmtp.failure = [], None
    monkeypatch.setattr(rules, 'SmtpEmailProvider', RecordingSmtp)
    monkeypatch.setattr(settings, 'SMTP_HOST', 'smtp.invalid')
    monkeypatch.setattr(settings, 'EMAIL_FROM', 'noreply@example.com')
    monkeypatch.setattr(settings, 'SUPPORT_ALERT_EMAIL', 'support-team@example.com')
    return RecordingSmtp


async def test_alert_email_is_generic(smtp):
    await rules.send_admin_alert('SUP-7F3A9C', 'payment')
    [(subject, recipient, message)] = smtp.sent
    assert subject == 'TransivoX support: new message' and recipient == 'support-team@example.com'
    assert 'SUP-7F3A9C' in message and 'payment' in message and 'Open the Control Centre support inbox' in message


@pytest.mark.parametrize('setting', ['SUPPORT_ALERT_EMAIL', 'SMTP_HOST', 'EMAIL_FROM'])
async def test_alert_email_is_skipped_when_not_configured(smtp, monkeypatch, setting):
    monkeypatch.setattr(settings, setting, '')
    await rules.send_admin_alert('SUP-7F3A9C', 'payment')
    assert smtp.sent == []


async def test_alert_email_failure_never_raises_and_logs_no_detail(smtp, caplog):
    smtp.failure = RuntimeError('relay said: password=hunter2 for support-team@example.com')
    with caplog.at_level(logging.WARNING):
        await rules.send_admin_alert('SUP-7F3A9C', 'payment')
    assert 'SUP-7F3A9C' in caplog.text
    assert 'hunter2' not in caplog.text and 'support-team@example.com' not in caplog.text


# ── Route behaviour with recorded side effects ───────────────────────────────

class FakeDB:
    def __init__(self, scalar=(), gets=None):
        self.scalar_results = list(scalar)
        self.gets = gets or {}
        self.log: list[tuple[str, object]] = []
        self.queries: list[object] = []

    def add(self, item):
        self.log.append(('add', item))

    async def flush(self):
        pass

    async def commit(self):
        self.log.append(('commit', None))

    async def execute(self, statement, *args, **kwargs):
        self.log.append(('execute', statement))

    async def scalar(self, statement):
        self.queries.append(statement)
        return self.scalar_results.pop(0) if self.scalar_results else None

    async def get(self, model, identity, **_):
        return self.gets.get((model.__name__, identity))

    def added(self, kind):
        return [item for entry, item in self.log if entry == 'add' and isinstance(item, kind)]

    def kinds(self):
        return [entry for entry, _ in self.log]


def person(role='customer', **extra):
    values = dict(id=uuid.uuid4(), full_name='Fictional Person', email='fictional@example.com', mobile='+919876543210',
                  status='active', roles=[SimpleNamespace(role=role)])
    values.update(extra)
    return SimpleNamespace(**values)


def thread_for(owner, **extra):
    values = dict(id=uuid.uuid4(), public_id='SUP-7F3A9C', user_id=owner.id, topic='payment', booking_id=None, status='open',
                  priority='normal', assigned_admin_id=None, last_message_at=MONDAY_NOON - timedelta(hours=1),
                  user_last_read_at=None, admin_last_read_at=None, resolved_at=None, created_at=MONDAY_NOON - timedelta(days=1))
    values.update(extra)
    return SimpleNamespace(**values)


ADMINS = [uuid.uuid4(), uuid.uuid4()]


@pytest.fixture
def side_effects(monkeypatch):
    """Record notifications, the admin alert and rate limits in the FakeDB log; fix the clock to Monday noon IST."""
    state = SimpleNamespace(db=None, now=MONDAY_NOON, last_system_at=None, existing=None, participants={}, messages=None)
    limiter = AsyncMock()

    async def record_notify(db, **kwargs):
        db.log.append(('notify', kwargs))

    async def record_notify_many(db, **kwargs):
        db.log.append(('notify_many', kwargs))
        return len(list(kwargs['user_ids']))

    async def record_alert(public_id, topic):
        state.db.log.append(('email', (public_id, topic)))

    async def find_active(db, user_id, topic, booking_id):
        return state.existing

    async def thread_messages(db, thread_id, after=None):
        return state.messages if state.messages is not None else [item for item in db.added(SupportMessage) if item.thread_id == thread_id]

    async def participants(db, booking):
        return state.participants

    async def admin_ids(db):
        return list(ADMINS)

    async def last_system(db, thread_id):
        return state.last_system_at

    async def unique_id(db):
        return 'SUP-ABC123'

    monkeypatch.setattr(api, 'notify', record_notify)
    monkeypatch.setattr(api, 'notify_many', record_notify_many)
    monkeypatch.setattr(api, 'send_admin_alert', record_alert)
    monkeypatch.setattr(api, 'enforce_rate_limit', limiter)
    monkeypatch.setattr(api, '_find_active_thread', find_active)
    monkeypatch.setattr(api, '_thread_messages', thread_messages)
    monkeypatch.setattr(api, '_booking_participants', participants)
    monkeypatch.setattr(api, '_active_admin_ids', admin_ids)
    monkeypatch.setattr(api, '_last_system_at', last_system)
    monkeypatch.setattr(api, '_unique_public_id', unique_id)
    monkeypatch.setattr(api, '_now', lambda: state.now)
    state.limiter = limiter
    return state


def attach(state, db):
    state.db = db
    return db


async def test_new_thread_is_created_open_with_audit_notifications_and_alert_after_commit(side_effects):
    user = person()
    db = attach(side_effects, FakeDB())
    response = Response()
    payload = SupportThreadCreate(topic='payment', message='My refund for last week is missing')
    result = await api.create_thread(payload, SimpleNamespace(), response, db, user)

    assert response.status_code == 201
    [thread] = db.added(SupportThread)
    assert thread.user_id == user.id and thread.status == 'open' and thread.public_id == 'SUP-ABC123' and thread.topic == 'payment'
    [message] = db.added(SupportMessage)
    assert message.sender_role == 'user' and message.sender_id == user.id and message.body == 'My refund for last week is missing'
    assert result['thread']['public_id'] == 'SUP-ABC123' and result['thread']['status'] == 'open'
    assert result['thread']['unread'] is False and result['thread']['booking_id'] is None
    assert [item['sender_role'] for item in result['messages']] == ['user']
    assert set(result['messages'][0]) == {'id', 'sender_role', 'body', 'created_at'}

    [audit] = db.added(AuditLog)
    assert audit.action == 'support.thread_created' and audit.actor_id == user.id and audit.entity_id == thread.id
    assert 'refund' not in str(audit.before) + str(audit.after)

    [(_, fanout)] = [entry for entry in db.log if entry[0] == 'notify_many']
    assert fanout['event'] is EventType.SUPPORT_USER_MESSAGE and list(fanout['user_ids']) == ADMINS
    assert fanout['context'] == {'reference': 'SUP-ABC123'} and fanout['actor_id'] == user.id
    assert fanout['dedupe_key_prefix'] == f'support.user_message:{message.id}'

    kinds = db.kinds()
    assert kinds.index('notify_many') < kinds.index('commit') < kinds.index('email')
    assert [item for kind, item in db.log if kind == 'email'] == [('SUP-ABC123', 'payment')]
    side_effects.limiter.assert_awaited_once()
    assert side_effects.limiter.await_args.args[1:] == ('support-thread-create', 5, 3600, str(user.id))


async def test_offline_creation_adds_one_system_notice(side_effects):
    side_effects.now = SUNDAY_NOON
    db = attach(side_effects, FakeDB())
    result = await api.create_thread(SupportThreadCreate(topic='account', message='Cannot change my name'), SimpleNamespace(), Response(), db, person())
    messages = db.added(SupportMessage)
    assert [item.sender_role for item in messages] == ['user', 'system']
    assert messages[1].body == "We're offline right now. We'll reply after 10am IST on the next working day."
    assert messages[1].sender_id is None and messages[1].created_at > messages[0].created_at
    assert [item['sender_role'] for item in result['messages']] == ['user', 'system']
    assert result['thread']['unread'] is False


async def test_offline_notice_is_not_repeated_within_twelve_hours(side_effects):
    owner = person()
    side_effects.now, side_effects.last_system_at = SUNDAY_NOON, SUNDAY_NOON - timedelta(hours=2)
    thread = thread_for(owner)
    db = attach(side_effects, FakeDB(scalar=[thread]))
    await api.post_message(thread.id, SupportMessageCreate(body='Any update?'), SimpleNamespace(), db, owner)
    assert [item.sender_role for item in db.added(SupportMessage)] == ['user']


async def test_an_active_thread_for_the_same_topic_and_booking_is_reused(side_effects):
    owner = person()
    existing = thread_for(owner, status='awaiting_user')
    side_effects.existing = existing
    db = attach(side_effects, FakeDB())
    response = Response()
    result = await api.create_thread(SupportThreadCreate(topic='payment', message='Still waiting'), SimpleNamespace(), response, db, owner)
    assert response.status_code == 200
    assert db.added(SupportThread) == [] and [a.action for a in db.added(AuditLog)] == []
    [message] = db.added(SupportMessage)
    assert message.thread_id == existing.id and existing.status == 'open'
    assert result['thread']['id'] == str(existing.id)
    # A reply to a thread that was waiting on the user alerts the team by email.
    assert [item for kind, item in db.log if kind == 'email'] == [('SUP-7F3A9C', 'payment')]


async def test_booking_must_belong_to_the_user(side_effects):
    owner = person()
    booking = SimpleNamespace(id=uuid.uuid4(), public_id='BK-1', status='confirmed', customer_id=uuid.uuid4())
    payload = SupportThreadCreate(topic='booking', booking_id=booking.id, message='Driver late')
    # Missing booking and somebody else's booking look the same.
    for gets, participants in [({}, {}), ({('Booking', booking.id): booking}, {booking.customer_id: 'customer'})]:
        side_effects.participants = participants
        db = attach(side_effects, FakeDB(gets=gets))
        with pytest.raises(HTTPException) as failure:
            await api.create_thread(payload, SimpleNamespace(), Response(), db, owner)
        assert failure.value.status_code == 404 and failure.value.detail == 'Booking not found'
        assert db.added(SupportThread) == [] and 'commit' not in db.kinds()
    # An allocated provider on the booking may link it.
    side_effects.participants = {booking.customer_id: 'customer', owner.id: 'provider'}
    db = attach(side_effects, FakeDB(gets={('Booking', booking.id): booking}))
    result = await api.create_thread(payload, SimpleNamespace(), Response(), db, owner)
    assert result['thread']['booking_id'] == str(booking.id) and result['thread']['booking_public_id'] == 'BK-1'


async def test_another_users_thread_is_not_found(side_effects):
    owner = person()
    db = attach(side_effects, FakeDB(scalar=[None]))
    with pytest.raises(HTTPException) as failure:
        await api.post_message(uuid.uuid4(), SupportMessageCreate(body='hello'), SimpleNamespace(), db, owner)
    assert failure.value.status_code == 404 and failure.value.detail == 'Conversation not found'
    compiled = db.queries[0].compile()
    assert owner.id in compiled.params.values()  # the lookup is scoped to the caller
    db = attach(side_effects, FakeDB(scalar=[None]))
    with pytest.raises(HTTPException) as failure:
        await api.list_messages(uuid.uuid4(), None, db, owner)
    assert failure.value.status_code == 404 and failure.value.detail == 'Conversation not found'


async def test_posting_reopens_a_recently_resolved_thread_and_alerts(side_effects):
    owner = person()
    thread = thread_for(owner, status='resolved', resolved_at=MONDAY_NOON - timedelta(days=2))
    db = attach(side_effects, FakeDB(scalar=[thread]))
    result = await api.post_message(thread.id, SupportMessageCreate(body='It happened again'), SimpleNamespace(), db, owner)
    assert thread.status == 'open' and thread.resolved_at is None
    [audit] = db.added(AuditLog)
    assert audit.action == 'support.thread_reopened' and audit.before == {'status': 'resolved'} and audit.after == {'status': 'open'}
    assert result['message']['sender_role'] == 'user' and result['thread']['status'] == 'open'
    kinds = db.kinds()
    assert kinds.index('notify_many') < kinds.index('commit') < kinds.index('email')
    assert side_effects.limiter.await_args.args[1:] == ('support-message', 30, 60, str(owner.id))


async def test_posting_to_an_open_thread_does_not_email_again(side_effects):
    owner = person()
    thread = thread_for(owner, status='open')
    db = attach(side_effects, FakeDB(scalar=[thread]))
    await api.post_message(thread.id, SupportMessageCreate(body='One more detail'), SimpleNamespace(), db, owner)
    assert 'email' not in db.kinds() and 'notify_many' in db.kinds() and db.added(AuditLog) == []


@pytest.mark.parametrize('status,days', [('closed', None), ('resolved', 8)])
async def test_posting_to_a_closed_thread_conflicts(side_effects, status, days):
    owner = person()
    thread = thread_for(owner, status=status, resolved_at=MONDAY_NOON - timedelta(days=days) if days else None)
    db = attach(side_effects, FakeDB(scalar=[thread]))
    with pytest.raises(HTTPException) as failure:
        await api.post_message(thread.id, SupportMessageCreate(body='Hello?'), SimpleNamespace(), db, owner)
    assert failure.value.status_code == 409 and failure.value.detail == 'This conversation is closed. Please start a new one.'
    assert db.added(SupportMessage) == [] and 'commit' not in db.kinds() and 'notify_many' not in db.kinds()


async def test_reading_messages_marks_the_thread_read_for_the_user(side_effects):
    owner = person()
    thread = thread_for(owner, status='awaiting_user')
    side_effects.messages = [SimpleNamespace(id=uuid.uuid4(), sender_role='admin', sender_id=uuid.uuid4(), body='Refund sent',
                                             created_at=MONDAY_NOON - timedelta(minutes=5))]
    db = attach(side_effects, FakeDB(scalar=[thread, None]))
    result = await api.list_messages(thread.id, None, db, owner)
    assert thread.user_last_read_at == MONDAY_NOON and result['thread']['unread'] is False
    # Committed before responding, so the Help badge refresh that follows sees the thread as read.
    assert db.kinds()[-1] == 'commit'
    [item] = result['items']
    assert item == {'id': str(side_effects.messages[0].id), 'sender_role': 'admin', 'body': 'Refund sent',
                    'created_at': side_effects.messages[0].created_at.isoformat()}  # admin identity never shown


async def test_admin_reply_waits_on_user_audits_and_notifies_the_owner(side_effects, monkeypatch):
    owner, admin = person(), person('admin')
    thread = thread_for(owner, status='resolved', resolved_at=MONDAY_NOON - timedelta(days=1))
    monkeypatch.setattr(api, '_admin_view', AsyncMock(return_value={'id': str(thread.id)}))
    db = attach(side_effects, FakeDB(scalar=[thread]))
    result = await api.admin_reply(thread.id, SupportMessageCreate(body='We have refunded you'), db, admin)
    assert thread.status == 'awaiting_user' and thread.resolved_at is None and thread.admin_last_read_at == MONDAY_NOON
    [message] = db.added(SupportMessage)
    assert message.sender_role == 'admin' and message.sender_id == admin.id
    [audit] = db.added(AuditLog)
    assert audit.action == 'support.admin_replied' and audit.actor_id == admin.id
    assert 'refunded' not in str(audit.before) + str(audit.after)
    [(_, sent)] = [entry for entry in db.log if entry[0] == 'notify']
    assert sent['user_id'] == owner.id and sent['event'] is EventType.SUPPORT_REPLY and sent['context'] == {'reference': 'SUP-7F3A9C'}
    assert sent['dedupe_key'] == f'support.reply:{message.id}:{owner.id}' and sent['actor_id'] == admin.id
    assert db.kinds().index('notify') < db.kinds().index('commit') and 'email' not in db.kinds()
    assert result['message']['sender_role'] == 'admin' and result['thread'] == {'id': str(thread.id)}


async def test_admin_cannot_reply_to_a_closed_thread(side_effects):
    owner, admin = person(), person('admin')
    thread = thread_for(owner, status='closed')
    db = attach(side_effects, FakeDB(scalar=[thread]))
    with pytest.raises(HTTPException) as failure:
        await api.admin_reply(thread.id, SupportMessageCreate(body='Hi'), db, admin)
    assert failure.value.status_code == 409 and db.added(SupportMessage) == []


async def test_admin_missing_thread_is_not_found(side_effects):
    db = attach(side_effects, FakeDB(scalar=[None]))
    with pytest.raises(HTTPException) as failure:
        await api.admin_reply(uuid.uuid4(), SupportMessageCreate(body='Hi'), db, person('admin'))
    assert failure.value.status_code == 404 and failure.value.detail == 'Conversation not found'


async def test_resolving_is_audited_with_reason_and_tells_the_owner(side_effects, monkeypatch):
    owner, admin = person(), person('superadmin')
    thread = thread_for(owner, status='awaiting_user')
    monkeypatch.setattr(api, '_admin_view', AsyncMock(return_value={'id': str(thread.id), 'status': 'resolved'}))
    db = attach(side_effects, FakeDB(scalar=[thread]))
    result = await api.admin_change_status(thread.id, SupportStatusUpdate(status='resolved', reason='Refund confirmed'), db, admin)
    assert result == {'thread': {'id': str(thread.id), 'status': 'resolved'}}
    assert thread.status == 'resolved' and thread.resolved_at == MONDAY_NOON
    [audit] = db.added(AuditLog)
    assert audit.action == 'support.status_changed' and audit.before == {'status': 'awaiting_user'}
    assert audit.after == {'status': 'resolved', 'reason': 'Refund confirmed'}
    [(_, sent)] = [entry for entry in db.log if entry[0] == 'notify']
    assert sent['event'] is EventType.SUPPORT_RESOLVED and sent['user_id'] == owner.id and sent['context'] == {'reference': 'SUP-7F3A9C'}
    assert sent['dedupe_key'] == f'support.resolved:{audit.id}:{owner.id}'
    assert db.kinds().index('notify') < db.kinds().index('commit')


async def test_closing_and_reopening_do_not_notify_and_same_status_conflicts(side_effects, monkeypatch):
    owner, admin = person(), person('admin')
    monkeypatch.setattr(api, '_admin_view', AsyncMock(return_value={}))
    thread = thread_for(owner, status='resolved', resolved_at=MONDAY_NOON)
    db = attach(side_effects, FakeDB(scalar=[thread]))
    await api.admin_change_status(thread.id, SupportStatusUpdate(status='closed', reason='Spam message'), db, admin)
    assert thread.status == 'closed' and 'notify' not in db.kinds()
    db = attach(side_effects, FakeDB(scalar=[thread]))
    with pytest.raises(HTTPException) as failure:
        await api.admin_change_status(thread.id, SupportStatusUpdate(status='closed', reason='Spam again'), db, admin)
    assert failure.value.status_code == 409 and db.added(AuditLog) == []
    db = attach(side_effects, FakeDB(scalar=[thread]))
    await api.admin_change_status(thread.id, SupportStatusUpdate(status='open'), db, admin)
    assert thread.status == 'open' and thread.resolved_at is None


def test_admin_thread_shape_masks_the_phone_and_omits_email():
    owner = person('provider', mobile='+919876543210', email='private.person@example.com')
    thread = thread_for(owner)
    item = api.admin_thread_out(thread, owner, 'BK-1', True, 'x' * 300)
    assert item['user'] == {'id': str(owner.id), 'name': 'Fictional Person', 'roles': ['provider'], 'masked_phone': '••••3210'}
    assert item['last_message_preview'] == 'x' * 120 and item['unread'] is True and item['booking_public_id'] == 'BK-1'
    assert set(item) == {'id', 'public_id', 'topic', 'status', 'booking_id', 'booking_public_id', 'last_message_at',
                         'created_at', 'unread', 'user', 'last_message_preview'}
    flat = str(item)
    assert 'private.person@example.com' not in flat and '9876543210' not in flat
    assert api.admin_thread_out(thread, person(mobile=None), None, False, '')['user']['masked_phone'] is None


# ── HTTP boundary: feature flag, roles, validation and rate limits ───────────

class HttpDB(FakeDB):
    async def scalars(self, statement):
        return iter([])

    async def execute(self, statement, *args, **kwargs):
        self.log.append(('execute', statement))
        return SimpleNamespace(all=lambda: [], one=lambda: (0,))


USER_ROUTES = [('get', '/api/v1/support/threads'), ('post', '/api/v1/support/threads'),
               ('get', f'/api/v1/support/threads/{uuid.uuid4()}/messages'), ('post', f'/api/v1/support/threads/{uuid.uuid4()}/messages'),
               ('get', '/api/v1/support/unread-count')]
ADMIN_ROUTES = [('get', '/api/v1/admin/support/threads'), ('get', f'/api/v1/admin/support/threads/{uuid.uuid4()}'),
                ('post', f'/api/v1/admin/support/threads/{uuid.uuid4()}/messages'),
                ('post', f'/api/v1/admin/support/threads/{uuid.uuid4()}/status')]
BODIES = {'/api/v1/support/threads': {'topic': 'other', 'message': 'hello'}}


def call(client, method, path):
    if method == 'get':
        return client.get(path)
    body = BODIES.get(path) or ({'status': 'resolved'} if path.endswith('/status') else {'body': 'hello'})
    return client.post(path, json=body)


@pytest.fixture
def http(monkeypatch):
    holder = SimpleNamespace(user=person(), db=HttpDB())
    limiter = AsyncMock()
    monkeypatch.setattr(api, 'enforce_rate_limit', limiter)

    async def session():
        yield holder.db
    previous = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = session
    app.dependency_overrides[current_user] = lambda: holder.user
    try:
        token = create_access_token({'sub': str(holder.user.id)})
        with TestClient(app, base_url='http://localhost', headers={'Authorization': f'Bearer {token}'}) as client:
            holder.client, holder.limiter = client, limiter
            yield holder
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)


def test_flag_off_hides_every_support_endpoint_except_config(http, monkeypatch):
    monkeypatch.setattr(settings, 'SUPPORT_CHAT_ENABLED', False)
    for role in ('customer', 'admin'):
        http.user.roles = [SimpleNamespace(role=role)]
        for method, path in USER_ROUTES + ADMIN_ROUTES:
            response = call(http.client, method, path)
            assert response.status_code == 404 and response.json() == {'detail': 'Not found'}, (role, path)
    config = http.client.get('/api/v1/support/config')
    assert config.status_code == 200
    body = config.json()
    assert body['enabled'] is False and body['hours'] == 'Mon–Fri, 10am–6pm IST'
    assert body['reply_promise'] == 'We usually reply within 2 hours.' and isinstance(body['online'], bool)
    http.limiter.assert_not_awaited()


def test_config_reports_enabled_and_online_state(http, monkeypatch):
    monkeypatch.setattr(settings, 'SUPPORT_CHAT_ENABLED', True)
    monkeypatch.setattr(api, '_now', lambda: MONDAY_NOON)
    assert http.client.get('/api/v1/support/config').json() == {
        'enabled': True, 'hours': 'Mon–Fri, 10am–6pm IST', 'reply_promise': 'We usually reply within 2 hours.', 'online': True}


def test_support_endpoints_require_sign_in():
    with TestClient(app, base_url='http://localhost') as client:
        assert client.get('/api/v1/support/config').status_code == 401
        assert client.get('/api/v1/support/threads').status_code == 401
        assert client.get('/api/v1/admin/support/threads').status_code == 401


@pytest.mark.parametrize('role', ['customer', 'provider', 'fleet_owner', 'driver'])
def test_admin_support_endpoints_are_forbidden_for_other_roles(http, monkeypatch, role):
    monkeypatch.setattr(settings, 'SUPPORT_CHAT_ENABLED', True)
    http.user.roles = [SimpleNamespace(role=role)]
    for method, path in ADMIN_ROUTES:
        assert call(http.client, method, path).status_code == 403, path


def test_admin_list_query_is_bounded(http, monkeypatch):
    monkeypatch.setattr(settings, 'SUPPORT_CHAT_ENABLED', True)
    http.user.roles = [SimpleNamespace(role='admin')]
    for query in ['page_size=51', 'page_size=0', 'page=0', 'q=' + 'x' * 101, 'status=deleted', 'topic=legal']:
        assert http.client.get('/api/v1/admin/support/threads?' + query).status_code == 422, query
    ok = http.client.get('/api/v1/admin/support/threads')
    assert ok.status_code == 200 and ok.json() == {'items': [], 'total': 0, 'page': 1, 'page_size': 25}


def test_user_body_validation_returns_422(http, monkeypatch):
    monkeypatch.setattr(settings, 'SUPPORT_CHAT_ENABLED', True)
    assert http.client.post('/api/v1/support/threads', json={'topic': 'other', 'message': ' '}).status_code == 422
    assert http.client.post(f'/api/v1/support/threads/{uuid.uuid4()}/messages', json={'body': 'x' * 2001}).status_code == 422


def test_unread_count_is_rate_limited_per_user(http, monkeypatch):
    monkeypatch.setattr(settings, 'SUPPORT_CHAT_ENABLED', True)
    http.db.scalar_results = [3]
    response = http.client.get('/api/v1/support/unread-count')
    assert response.status_code == 200 and response.json() == {'unread_count': 3}
    assert http.limiter.await_args.args[1:] == ('support-unread', 120, 60, str(http.user.id))
    http.limiter.side_effect = HTTPException(429, 'Too many attempts. Please try again later.')
    assert http.client.get('/api/v1/support/unread-count').status_code == 429
    assert http.client.post('/api/v1/support/threads', json={'topic': 'other', 'message': 'hello'}).status_code == 429
    assert http.client.post(f'/api/v1/support/threads/{uuid.uuid4()}/messages', json={'body': 'hello'}).status_code == 429


async def test_admin_opening_a_thread_commits_the_read_mark_before_responding(side_effects, monkeypatch):
    owner = person()
    thread = thread_for(owner, status='open')
    monkeypatch.setattr(api, '_admin_view', AsyncMock(return_value={'id': str(thread.id)}))
    db = attach(side_effects, FakeDB(scalar=[thread]))
    await api.admin_thread_detail(thread.id, db, person('admin'))
    assert thread.admin_last_read_at == MONDAY_NOON and db.kinds()[-1] == 'commit'
