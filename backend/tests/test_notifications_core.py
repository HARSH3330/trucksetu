"""In-app notification catalogue, notify() helper and notification API (no database, no network)."""
from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.dialects import postgresql

from app.api.auth import current_user
from app.core.database import get_db
from app.core.security import create_access_token
from app.main import app
from app.models import Notification
from app.services import notifications as svc
from app.services.notifications import EventType, link_view_for, notify, notify_many, render


@pytest.fixture(autouse=True)
def fresh_request_budget(monkeypatch):
    """API tests here must not use up the shared per-IP middleware budget that later test files rely on."""
    from collections import defaultdict, deque
    monkeypatch.setattr('app.core.middleware._requests', defaultdict(deque))

EXPECTED_EVENTS = {
    'bid.received', 'bid.revised', 'bid.withdrawn', 'bid.selected', 'bid.not_selected',
    'connection.confirmed', 'selection.expired', 'selection.lapsed', 'demand.edited', 'demand.cancelled', 'demand.posted',
    'assignment.confirmed', 'refund.processed', 'refund.failed', 'chat.message',
    'support.user_message', 'support.reply', 'support.resolved',
}


def test_event_types_are_exactly_the_approved_catalogue():
    assert {event.value for event in EventType} == EXPECTED_EVENTS
    for event in EventType:
        title, body = render(event, {})
        assert title and body


def test_customer_sees_the_bid_amount_and_route_in_indian_rupees():
    title, body = render(EventType.BID_RECEIVED, {'route': 'Delhi → Jaipur', 'amount': Decimal('18500'), 'count': 3})
    assert title == 'New bid of ₹18,500 on your load Delhi → Jaipur'
    assert '3' in body


@pytest.mark.parametrize('amount,expected', [
    (Decimal('118500'), '₹1,18,500'), (Decimal('999'), '₹999'), (Decimal('12345678.5'), '₹1,23,45,678.50'),
    (Decimal('0'), '₹0'), (17900, '₹17,900'),
])
def test_amounts_use_indian_grouping_without_floats(amount, expected):
    assert svc.format_inr(amount) == expected


@pytest.mark.parametrize('bad', [18500.0, True, Decimal('-1'), Decimal('NaN'), '18500'])
def test_amount_must_be_an_exact_non_negative_number(bad):
    with pytest.raises(ValueError):
        render(EventType.BID_RECEIVED, {'amount': bad})


def test_missing_optional_context_degrades_gracefully():
    assert render(EventType.BID_RECEIVED, {})[0] == 'New bid on your load'
    assert render(EventType.BID_RECEIVED, {'route': 'Delhi → Jaipur'})[0] == 'New bid on your load Delhi → Jaipur'
    assert render(EventType.BID_REVISED, {'amount': Decimal('17900')})[0] == 'A truck owner changed their bid to ₹17,900'
    assert render(EventType.BID_REVISED, {})[0] == 'A truck owner changed their bid'
    assert 'None' not in ' '.join(render(EventType.ASSIGNMENT_CONFIRMED, {}))
    assert 'TX-1234' in render(EventType.ASSIGNMENT_CONFIRMED, {'reference': 'TX-1234'})[0]


@pytest.mark.parametrize('key', ['phone', 'email', 'otp', 'address', 'mobile', 'message_html'])
def test_context_outside_the_whitelist_is_rejected(key):
    with pytest.raises(ValueError):
        render(EventType.BID_RECEIVED, {key: 'anything'})


def test_chat_text_is_only_accepted_for_chat_messages_and_is_truncated():
    with pytest.raises(ValueError):
        render(EventType.BID_RECEIVED, {'message': 'hello'})
    title, body = render(EventType.CHAT_MESSAGE, {'message': 'x' * 400})
    assert title == 'New booking message' and len(body) == 180


def test_contact_details_and_length_bounds_are_enforced():
    title, body = render(EventType.BID_RECEIVED, {'route': 'Call 9876543210 now ' + 'A' * 400})
    assert '9876543210' not in title + body
    assert len(title) <= 200 and len(body) <= 500
    _, chat = render(EventType.CHAT_MESSAGE, {'message': 'mail me at someone@example.com'})
    assert 'someone@example.com' not in chat


def test_link_views_send_people_to_the_right_screen():
    customer = {EventType.BID_RECEIVED, EventType.BID_REVISED, EventType.BID_WITHDRAWN, EventType.REFUND_PROCESSED, EventType.REFUND_FAILED, EventType.SELECTION_LAPSED}
    provider = {EventType.BID_SELECTED, EventType.BID_NOT_SELECTED, EventType.CONNECTION_CONFIRMED, EventType.SELECTION_EXPIRED,
                EventType.DEMAND_EDITED, EventType.DEMAND_CANCELLED, EventType.DEMAND_POSTED}
    for event in EventType:
        support = {EventType.SUPPORT_USER_MESSAGE: 'admin-support', EventType.SUPPORT_REPLY: 'support', EventType.SUPPORT_RESOLVED: 'support'}
        expected = ('requirements' if event in customer else 'loads' if event in provider
                    else 'bookings' if event is EventType.ASSIGNMENT_CONFIRMED else support.get(event, 'communications'))
        assert link_view_for(event) == expected


class FakeSession:
    """Non-PostgreSQL session double: exercises the select-then-add fallback."""

    def __init__(self, dialect='sqlite'):
        self.added: list[Notification] = []
        self.executed: list[object] = []
        self.dialect = dialect
        self.commit = AsyncMock()

    def get_bind(self):
        return SimpleNamespace(dialect=SimpleNamespace(name=self.dialect))

    def add(self, item):
        self.added.append(item)

    async def scalar(self, query):
        key = query.compile(dialect=postgresql.dialect()).params['dedupe_key_1']
        return next((item.id for item in self.added if item.dedupe_key == key), None)

    async def execute(self, statement):
        self.executed.append(statement)


async def test_notify_stores_safe_fields_and_never_commits():
    db, recipient, actor, load = FakeSession(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    await notify(db, user_id=recipient, event=EventType.BID_RECEIVED, entity_type='transport_request', entity_id=load,
                 context={'route': 'Delhi → Jaipur', 'amount': Decimal('18500'), 'reference': 'LD-1001'},
                 dedupe_key='bid.received:q1:v1', actor_id=actor)
    [item] = db.added
    assert item.user_id == recipient and item.actor_id == actor and item.event_type == 'bid.received'
    assert item.entity_type == 'transport_request' and item.entity_id == load and item.dedupe_key == 'bid.received:q1:v1'
    assert item.data == {'link_view': 'requirements', 'route': 'Delhi → Jaipur', 'amount': '18500', 'reference': 'LD-1001'}
    db.commit.assert_not_awaited()


async def test_actor_is_never_notified_about_their_own_action():
    db, person = FakeSession(), uuid.uuid4()
    await notify(db, user_id=person, event=EventType.BID_WITHDRAWN, entity_type=None, entity_id=None, context={},
                 dedupe_key='bid.withdrawn:q1', actor_id=person)
    assert db.added == [] and db.executed == []


async def test_duplicate_dedupe_key_creates_one_notification_without_postgres():
    db, person = FakeSession(), uuid.uuid4()
    for _ in range(3):
        await notify(db, user_id=person, event=EventType.BID_SELECTED, entity_type=None, entity_id=None, context={},
                     dedupe_key='bid.selected:s1')
    assert len(db.added) == 1


async def test_postgres_uses_insert_on_conflict_do_nothing():
    db = FakeSession('postgresql')
    await notify(db, user_id=uuid.uuid4(), event=EventType.BID_SELECTED, entity_type=None, entity_id=None, context={},
                 dedupe_key='bid.selected:s2')
    [statement] = db.executed
    sql = str(statement.compile(dialect=postgresql.dialect()))
    assert 'INSERT INTO notifications' in sql and 'ON CONFLICT (dedupe_key) DO NOTHING' in sql
    assert db.added == []


@pytest.mark.parametrize('key', ['', 'x' * 201, None])
async def test_dedupe_key_is_required_and_bounded(key):
    with pytest.raises(ValueError):
        await notify(FakeSession(), user_id=uuid.uuid4(), event=EventType.BID_SELECTED, entity_type=None, entity_id=None,
                     context={}, dedupe_key=key)


async def test_notify_many_deduplicates_recipients_skips_actor_and_caps_fan_out(caplog):
    db, actor = FakeSession(), uuid.uuid4()
    people = [uuid.uuid4() for _ in range(250)]
    with caplog.at_level(logging.WARNING, logger=svc.logger.name):
        sent = await notify_many(db, user_ids=[actor, people[0], people[0], *people], event=EventType.DEMAND_CANCELLED,
                                 entity_type='transport_request', entity_id=uuid.uuid4(), context={'route': 'Delhi → Jaipur'},
                                 dedupe_key_prefix='demand.cancelled:d1', actor_id=actor)
    assert sent == 200 == len(db.added)
    assert len({item.user_id for item in db.added}) == 200 and actor not in {item.user_id for item in db.added}
    assert {item.dedupe_key for item in db.added} == {f'demand.cancelled:d1:{person}' for person in people[:200]}
    assert any('capped' in record.getMessage() for record in caplog.records)
    assert not any(str(person) in record.getMessage() for record in caplog.records for person in people)


# ---------------------------------------------------------------- API ----------------------------------------------------


class ApiSession:
    def __init__(self, user_id):
        self.user_id = user_id
        self.statements: list[object] = []
        self.items: list[object] = []
        self.unread = (0, None)
        self.updated = 0
        self.added: list[object] = []

    def _record(self, statement):
        self.statements.append(statement)
        compiled = statement.compile(dialect=postgresql.dialect())
        user_params = [value for name, value in compiled.params.items() if name.startswith('user_id')]
        assert user_params == [self.user_id], str(compiled)
        return compiled

    async def scalars(self, statement):
        self._record(statement)
        return iter(self.items)

    async def scalar(self, statement):
        compiled = self._record(statement)
        if 'count(' in str(compiled):
            return self.unread[0]
        wanted = next(value for name, value in compiled.params.items() if name.startswith('id_'))
        return next((item for item in self.items if item.id == wanted), None)

    async def execute(self, statement):
        compiled = self._record(statement)
        if str(compiled).startswith('UPDATE'):
            return SimpleNamespace(rowcount=self.updated)
        return SimpleNamespace(one=lambda: self.unread)


@pytest.fixture
def api(monkeypatch):
    from app.api import communications
    limiter = AsyncMock()
    monkeypatch.setattr(communications, 'enforce_rate_limit', limiter)
    user = SimpleNamespace(id=uuid.uuid4(), roles=[SimpleNamespace(role='customer')])
    db = ApiSession(user.id)

    async def session():
        yield db
    previous = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = session
    app.dependency_overrides[current_user] = lambda: user
    try:
        token = create_access_token({'sub': str(user.id)})
        with TestClient(app, base_url='http://localhost', headers={'Authorization': f'Bearer {token}'}) as client:
            yield client, db, user, limiter
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)


def stored(user_id, **changes):
    values = dict(id=uuid.uuid4(), user_id=user_id, event_type='bid.received', title='New bid on your load', body='Open it',
                  entity_type='transport_request', entity_id=uuid.uuid4(), data={'link_view': 'requirements'}, read_at=None,
                  created_at=datetime(2026, 12, 8, 10, 0, tzinfo=UTC))
    values.update(changes)
    return SimpleNamespace(**values)


def test_list_includes_entity_and_link_view_for_the_current_user_only(api):
    client, db, user, _ = api
    linked, legacy = stored(user.id), stored(user.id, data={}, entity_type=None, entity_id=None, event_type='chat.message')
    db.items, db.unread = [linked, legacy], (1, None)
    body = client.get('/api/v1/notifications').json()
    first, second = body['items']
    assert body['unread_count'] == 1
    assert first['entity_type'] == 'transport_request' and first['entity_id'] == str(linked.entity_id)
    assert first['link_view'] == 'requirements'
    assert {'id', 'event_type', 'title', 'body', 'read', 'created_at'} <= first.keys()
    assert second['entity_type'] is None and second['entity_id'] is None and second['link_view'] is None


def test_unread_count_returns_count_and_latest_time_with_a_light_rate_limit(api):
    client, db, user, limiter = api
    latest = datetime(2026, 12, 8, 11, 30, tzinfo=UTC)
    db.unread = (4, latest)
    response = client.get('/api/v1/notifications/unread-count')
    assert response.status_code == 200
    assert response.json() == {'unread_count': 4, 'latest_at': latest.isoformat()}
    limiter.assert_awaited_once()
    args = limiter.await_args.args
    assert args[1] == 'notifications-unread' and args[2] == 120 and args[3] == 60 and args[4] == str(user.id)
    db.unread = (0, None)
    assert client.get('/api/v1/notifications/unread-count').json() == {'unread_count': 0, 'latest_at': None}


def test_read_all_marks_only_the_current_users_unread_items(api):
    client, db, _, _ = api
    db.updated = 3
    response = client.post('/api/v1/notifications/read-all')
    assert response.status_code == 200 and response.json() == {'updated': 3}
    sql = str(db.statements[-1].compile(dialect=postgresql.dialect()))
    assert sql.startswith('UPDATE notifications') and 'read_at IS NULL' in sql


def test_another_users_notification_cannot_be_marked_read(api):
    client, db, _, _ = api
    db.items = []
    assert client.post(f'/api/v1/notifications/{uuid.uuid4()}/read').status_code == 404


def test_new_notification_routes_require_authentication():
    with TestClient(app, base_url='http://localhost') as client:
        assert client.get('/api/v1/notifications/unread-count').status_code == 401
        assert client.post('/api/v1/notifications/read-all').status_code == 401


async def test_chat_message_notifies_other_participants_through_notify(monkeypatch):
    from app.api import communications
    sender, other = uuid.uuid4(), uuid.uuid4()
    conversation = SimpleNamespace(id=uuid.uuid4(), status='active', booking_id=uuid.uuid4())
    booking = SimpleNamespace(id=conversation.booking_id, status='booking_confirmed', customer_id=sender)
    calls = []

    async def fake_notify(db, **kwargs):
        calls.append(kwargs)
    monkeypatch.setattr(communications, 'notify', fake_notify)
    monkeypatch.setattr(communications, '_booking_participants', AsyncMock(return_value={sender: 'customer', other: 'provider'}))

    async def get(model, key):
        return conversation if model.__name__ == 'Conversation' else booking
    db = SimpleNamespace(get=get, add=lambda item: setattr(item, 'id', uuid.uuid4()), flush=AsyncMock())
    payload = communications.MessageCreate(body='Truck reaches the gate at 7 AM ' + 'y' * 300)
    result = await communications.send_message(conversation.id, payload, db=db, user=SimpleNamespace(id=sender))
    [call] = calls
    assert call['user_id'] == other and call['actor_id'] == sender and call['event'] is EventType.CHAT_MESSAGE
    assert call['dedupe_key'] == f"chat.message:{result['id']}:{other}"
    assert call['entity_type'] == 'conversation' and call['entity_id'] == conversation.id
    assert len(call['context']['message']) <= 180
