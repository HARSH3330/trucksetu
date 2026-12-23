"""Marketplace events stage the right in-app notification in the action's own transaction (no database, no network)."""
from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.api import demands
from app.services import demand_marketplace as market
from app.services import notifications
from app.services.notifications import EventType

NOW = datetime.now(UTC)


class FakeDB:
    """Records statements, staged notifications and commits in order."""

    def __init__(self, scalar=(), scalars=(), gets=None):
        self.scalar_results, self.scalars_results = list(scalar), list(scalars)
        self.gets = gets or {}
        self.log: list[tuple] = []

    async def scalar(self, query):
        self.log.append(('scalar', query))
        return self.scalar_results.pop(0)

    async def scalars(self, query):
        self.log.append(('scalars', query))
        return iter(self.scalars_results.pop(0))

    async def get(self, model, identity, **_):
        return self.gets[model.__name__]

    async def execute(self, query):
        self.log.append(('execute', query))

    def add(self, item):
        self.log.append(('add', item))

    async def flush(self):
        pass

    async def commit(self):
        self.log.append(('commit',))

    @property
    def sent(self):
        return [entry[1] for entry in self.log if entry[0] == 'notify']

    def notified_before_commit(self):
        kinds = [entry[0] for entry in self.log]
        return 'commit' not in kinds or max(i for i, k in enumerate(kinds) if k == 'notify') < kinds.index('commit')


@pytest.fixture(autouse=True)
def recorder(monkeypatch):
    """Replace only the insert: context is validated and the actor is skipped exactly like the real notify()."""
    async def record(db, *, user_id, event, entity_type, entity_id, context, dedupe_key, actor_id=None):
        notifications._validated(EventType(event), context)
        assert len(dedupe_key) <= notifications.DEDUPE_KEY_MAX
        if actor_id is not None and user_id == actor_id:
            return
        db.log.append(('notify', SimpleNamespace(user_id=user_id, event=EventType(event), entity_type=entity_type,
                                                 entity_id=entity_id, context=context, key=dedupe_key, actor=actor_id)))
    monkeypatch.setattr(notifications, 'notify', record)


def demand(**extra):
    values = dict(id=uuid.uuid4(), customer_id=uuid.uuid4(), public_id='TR-PUBLIC1', pickup_city='Delhi', destination_city='Jaipur',
                  status='published', revision=1, currency='INR', earliest_pickup_at=NOW + timedelta(hours=2),
                  latest_pickup_at=NOW + timedelta(hours=6), delivery_deadline_at=NOW + timedelta(days=2),
                  cargo=SimpleNamespace(category='Furniture', weight_tonnes=Decimal('1'), volume_m3=Decimal('1')), stops=[])
    values.update(extra)
    return SimpleNamespace(**values)


def sql(query):
    return str(query.compile(compile_kwargs={'literal_binds': True}))


# --- 1, 2: bid.received / bid.revised -------------------------------------------------------------

def bid_payload(expected_version=None):
    return demands.BidInput(expected_request_revision=1, expected_version=expected_version, vehicle_id=uuid.uuid4(), amount=Decimal('18500.00'),
                            currency='INR', pickup_at=NOW + timedelta(hours=3), delivery_at=NOW + timedelta(hours=20),
                            expires_at=NOW + timedelta(hours=1), inclusions='Loading', exclusions='Tolls')


def patch_bid_route(monkeypatch, load, provider):
    vehicle = SimpleNamespace(id=uuid.uuid4(), vehicle_category_id=uuid.uuid4(), body_type='open', maximum_payload_tonnes=Decimal('10'), maximum_volume_m3=Decimal('30'))
    for name, value in {'require_policy': lambda *a: None, 'demand_for': AsyncMock(return_value=load), 'expire_pending': AsyncMock(),
                        'provider_for': AsyncMock(return_value=provider), 'reject_contact': lambda *a: None,
                        'eligible_vehicle': AsyncMock(return_value=vehicle), 'verified_contact': AsyncMock(),
                        'read_bid': AsyncMock(), 'bid_view': lambda quote: {}, 'audit': lambda *a, **k: None}.items():
        monkeypatch.setattr(demands, name, value)


def test_new_bid_tells_the_customer_with_route_amount_and_reference(monkeypatch):
    load, provider = demand(), SimpleNamespace(id=uuid.uuid4(), user_id=uuid.uuid4())
    patch_bid_route(monkeypatch, load, provider)
    db = FakeDB(scalar=[None])
    asyncio.run(demands.submit_bid(load.id, bid_payload(), db=db, user=SimpleNamespace(id=provider.user_id)))
    [sent] = db.sent
    quote = next(entry[1] for entry in db.log if entry[0] == 'add' and type(entry[1]).__name__ == 'Quote')
    assert sent.user_id == load.customer_id and sent.event is EventType.BID_RECEIVED and sent.actor == provider.user_id
    assert sent.key == f'bid.received:{quote.id}:v1'
    assert sent.context == {'route': 'Delhi → Jaipur', 'amount': Decimal('18500.00'), 'reference': 'TR-PUBLIC1'}
    assert (sent.entity_type, sent.entity_id) == ('transport_request', load.id)
    assert db.notified_before_commit()


@pytest.mark.parametrize('previous,event', [('active', EventType.BID_REVISED), ('withdrawn', EventType.BID_RECEIVED), ('expired', EventType.BID_RECEIVED)])
def test_changed_bid_is_a_revision_but_a_reactivated_bid_is_new(monkeypatch, previous, event):
    load, provider = demand(), SimpleNamespace(id=uuid.uuid4(), user_id=uuid.uuid4())
    patch_bid_route(monkeypatch, load, provider)
    quote = SimpleNamespace(id=uuid.uuid4(), status=previous, version=1)
    db = FakeDB(scalar=[quote])
    asyncio.run(demands.submit_bid(load.id, bid_payload(expected_version=1), db=db, user=SimpleNamespace(id=provider.user_id)))
    [sent] = db.sent
    assert sent.event is event and sent.user_id == load.customer_id
    assert sent.key == f'{event.value}:{quote.id}:v2'
    assert db.notified_before_commit()


# --- 3: bid.withdrawn -----------------------------------------------------------------------------

def test_withdrawing_twice_tells_the_customer_once(monkeypatch):
    load, provider = demand(), SimpleNamespace(id=uuid.uuid4(), user_id=uuid.uuid4())
    quote = SimpleNamespace(id=uuid.uuid4(), request_id=load.id, provider_id=provider.id, status='active', version=3)
    for name, value in {'demand_for': AsyncMock(return_value=load), 'expire_pending': AsyncMock(),
                        'provider_for': AsyncMock(return_value=provider), 'audit': lambda *a, **k: None}.items():
        monkeypatch.setattr(demands, name, value)
    db = FakeDB(scalar=[quote, quote], gets={'Quote': quote})
    user = SimpleNamespace(id=provider.user_id)
    asyncio.run(demands.withdraw_bid(quote.id, db=db, user=user))
    asyncio.run(demands.withdraw_bid(quote.id, db=db, user=user))
    [sent] = db.sent
    assert sent.event is EventType.BID_WITHDRAWN and sent.user_id == load.customer_id and sent.actor == provider.user_id
    assert sent.key == f'bid.withdrawn:{quote.id}:v3'
    assert sent.context == {'route': 'Delhi → Jaipur', 'reference': 'TR-PUBLIC1'}
    assert db.notified_before_commit()


# --- 4, 5: bid.selected / bid.not_selected --------------------------------------------------------

def patch_select_route(monkeypatch, load):
    fee = SimpleNamespace(version='fee-v1', total=Decimal('1200.00'), tax_amount=Decimal('200.00'), currency='INR', model_dump=lambda **k: {'version': 'fee-v1'})
    policy = SimpleNamespace(selection_minutes=15)
    for name, value in {'require_policy': lambda kind=None: fee if kind == 'fee' else policy, 'require_terms': AsyncMock(),
                        'demand_for': AsyncMock(return_value=load), 'expire_pending': AsyncMock(), 'acquire_idempotency_lock': AsyncMock(),
                        'eligible_vehicle': AsyncMock(return_value=SimpleNamespace(id=uuid.uuid4(), registration_number='X')),
                        'verified_contact': AsyncMock(return_value=SimpleNamespace(kind='provider', user_id=uuid.uuid4(), phone_hash='h')),
                        'bid_view': lambda quote: {'amount': '1'}, 'selection_view': lambda item: {'id': item.id},
                        'audit': lambda *a, **k: None}.items():
        monkeypatch.setattr(demands, name, value)


def selection_payload(quote_id, key='select-key-0001'):
    return demands.SelectionInput(quote_id=quote_id, expected_quote_version=1, expected_request_revision=1, idempotency_key=key,
                                  accepted_fee_policy_version='fee-v1', accept_terms=True)


def test_selection_tells_only_the_chosen_owner_until_the_connection_is_confirmed(monkeypatch):
    load = demand()
    patch_select_route(monkeypatch, load)
    chosen_user = uuid.uuid4()
    quote = SimpleNamespace(id=uuid.uuid4(), status='active', version=1, expires_at=NOW + timedelta(hours=1), provider_id=uuid.uuid4(),
                            provider=SimpleNamespace(active=True, kyc_status='verified', user_id=chosen_user), final_price=Decimal('18500'),
                            currency='INR', estimated_pickup=NOW + timedelta(hours=3), estimated_delivery=NOW + timedelta(hours=20),
                            versions=[SimpleNamespace(version=1, snapshot={'request_revision': 1, 'vehicle_id': str(uuid.uuid4())})])
    db = FakeDB(scalar=[None, None, quote])
    customer = SimpleNamespace(id=load.customer_id, full_name='Fictional customer')
    result = asyncio.run(demands.select_bid(load.id, selection_payload(quote.id), db=db, user=customer))
    selection_id = result['id']
    by_event = {}
    for sent in db.sent:
        by_event.setdefault(sent.event, []).append(sent)
    [picked] = by_event[EventType.BID_SELECTED]
    assert picked.user_id == chosen_user and picked.key == f'bid.selected:{selection_id}' and picked.actor == customer.id
    assert (picked.entity_type, picked.entity_id) == ('demand_selection', selection_id)
    # A selection can lapse and reopen the load, so other bidders are told only once the connection is confirmed.
    assert EventType.BID_NOT_SELECTED not in by_event and set(by_event) == {EventType.BID_SELECTED}
    assert db.notified_before_commit()


def test_replayed_selection_sends_nothing_new(monkeypatch):
    load = demand()
    patch_select_route(monkeypatch, load)
    quote_id = uuid.uuid4()
    existing = SimpleNamespace(id=uuid.uuid4(), customer_id=load.customer_id, request_id=load.id, quote_id=quote_id, quote_version=1)
    db = FakeDB(scalar=[existing])
    asyncio.run(demands.select_bid(load.id, selection_payload(quote_id), db=db, user=SimpleNamespace(id=load.customer_id)))
    assert db.sent == []


# --- 6: connection.confirmed ----------------------------------------------------------------------

def settle_fixture(monkeypatch, status='pending'):
    load = demand(status='selection_pending')
    provider = SimpleNamespace(active=True, kyc_status='verified', user_id=uuid.uuid4())
    quote = SimpleNamespace(id=uuid.uuid4(), status='selected', version=1, provider_id=uuid.uuid4(), estimated_pickup=NOW, estimated_delivery=NOW)
    item = SimpleNamespace(id=uuid.uuid4(), status=status, expires_at=NOW + timedelta(minutes=5), quote_id=quote.id, quote_version=1,
                           request_revision=1, vehicle_id=uuid.uuid4(), customer_id=load.customer_id)
    booking = SimpleNamespace(status='connection_fee_pending')
    from app.api import connection_fee_policy
    from app.services import contact_access
    monkeypatch.setattr(contact_access, 'selected_contact', AsyncMock(return_value=True))
    monkeypatch.setattr(market, 'eligible_vehicle', AsyncMock())
    monkeypatch.setattr(connection_fee_policy, 'redeem_captured_credit', AsyncMock(return_value=True))
    item.request_id = load.id
    others = [uuid.uuid4(), uuid.uuid4()]
    return FakeDB(scalar=[quote], scalars=[others], gets={'ProviderProfile': provider}), item, load, booking, provider


def test_settled_connection_tells_the_chosen_owner_once(monkeypatch):
    db, item, load, booking, provider = settle_fixture(monkeypatch)
    assert asyncio.run(market.settle_connection(db, item, load, booking)) is True
    [sent] = [s for s in db.sent if s.event is EventType.CONNECTION_CONFIRMED]
    assert sent.user_id == provider.user_id
    assert sent.key == f'connection.confirmed:{item.id}' and (sent.entity_type, sent.entity_id) == ('demand_selection', item.id)
    assert sent.context == {'route': 'Delhi → Jaipur', 'reference': 'TR-PUBLIC1'}


def test_settled_connection_tells_the_other_active_bidders_they_were_not_picked(monkeypatch):
    db, item, load, booking, _ = settle_fixture(monkeypatch)
    others = list(db.scalars_results[0])
    assert asyncio.run(market.settle_connection(db, item, load, booking)) is True
    not_picked = [s for s in db.sent if s.event is EventType.BID_NOT_SELECTED]
    assert {s.user_id for s in not_picked} == set(others)
    assert {s.key for s in not_picked} == {f'bid.not_selected:{load.id}:{u}' for u in others}
    recipients_query = sql(next(entry[1] for entry in db.log if entry[0] == 'scalars'))
    assert "quotes.status IN ('active')" in recipients_query and str(item.quote_id).replace('-', '') in recipients_query.replace('-', '')


def test_failed_settlement_sends_nothing(monkeypatch):
    db, item, load, booking, _ = settle_fixture(monkeypatch, status='expired')
    assert asyncio.run(market.settle_connection(db, item, load, booking)) is False
    assert db.sent == []


# --- 7: selection.expired -------------------------------------------------------------------------

def test_lapsed_selection_tells_the_chosen_owner_in_the_expiring_transaction(monkeypatch):
    load = demand(status='selection_pending')
    provider = SimpleNamespace(id=uuid.uuid4(), user_id=uuid.uuid4())
    item = SimpleNamespace(id=uuid.uuid4(), status='pending', expires_at=NOW - timedelta(seconds=1), booking_id=uuid.uuid4(),
                           quote_id=uuid.uuid4(), customer_id=load.customer_id)
    quote = SimpleNamespace(status='selected', expires_at=NOW + timedelta(hours=1), provider_id=provider.id)
    from app.services import connection_fee_rules
    monkeypatch.setattr(connection_fee_rules, 'release_unused_credit', AsyncMock())
    db = FakeDB(scalars=[[item], []], gets={'Booking': SimpleNamespace(id=item.booking_id, status='connection_fee_pending'),
                                            'Quote': quote, 'ProviderProfile': provider})
    asyncio.run(market.expire_pending(db, load))
    assert item.status == 'expired'
    by_event = {s.event: s for s in db.sent}
    assert set(by_event) == {EventType.SELECTION_EXPIRED, EventType.SELECTION_LAPSED}
    sent = by_event[EventType.SELECTION_EXPIRED]
    assert sent.user_id == provider.user_id and sent.actor is None
    assert sent.key == f'selection.expired:{item.id}' and (sent.entity_type, sent.entity_id) == ('demand_selection', item.id)
    told = by_event[EventType.SELECTION_LAPSED]
    assert told.user_id == load.customer_id and told.actor is None
    assert told.key == f'selection.lapsed:{item.id}' and (told.entity_type, told.entity_id) == ('transport_request', load.id)


# --- 8: demand.edited -----------------------------------------------------------------------------

def test_edit_tells_only_owners_whose_bids_were_active_before_expiring_them(monkeypatch):
    load = demand()
    load.cargo = SimpleNamespace()
    load.stops = []
    from app.services import customer_kyc
    monkeypatch.setattr(customer_kyc, 'require_customer_kyc', AsyncMock())
    for name, value in {'require_customer_policy': lambda user: None, 'demand_for': AsyncMock(return_value=load), 'expire_pending': AsyncMock(),
                        'reject_contact': lambda *a: None, 'fill_route_distances': AsyncMock(), 'demand_view': lambda *a: {},
                        'audit': lambda *a, **k: None}.items():
        monkeypatch.setattr(demands, name, value)
    fields = {key: None for key in ['pickup_address', 'pickup_city', 'destination_address', 'destination_city', 'pickup_date', 'pickup_time',
                                    'flexible_schedule', 'earliest_pickup_at', 'latest_pickup_at', 'delivery_deadline_at', 'budget_amount', 'special_instructions']}
    fields.update(pickup_city='Delhi', destination_city='Agra')
    payload = SimpleNamespace(expected_revision=1, cargo=SimpleNamespace(category='Furniture', description='Cartons', model_dump=lambda: {}),
                              stops=[], pickup_location=None, destination_location=None, share_instructions=False, **fields)
    bidders = [uuid.uuid4(), uuid.uuid4()]
    db = FakeDB(scalars=[bidders])
    asyncio.run(demands.edit_demand(load.id, payload, db=db, user=SimpleNamespace(id=load.customer_id)))
    kinds = [entry[0] for entry in db.log]
    assert kinds.index('scalars') < kinds.index('execute'), 'bidders must be read before their bids are expired'
    assert "quotes.status IN ('active')" in sql(db.log[kinds.index('scalars')][1])
    assert {s.user_id for s in db.sent} == set(bidders)
    assert all(s.event is EventType.DEMAND_EDITED and s.actor == load.customer_id for s in db.sent)
    assert {s.key for s in db.sent} == {f'demand.edited:{load.id}:r2:{u}' for u in bidders}
    assert db.sent[0].context['route'] == 'Delhi → Agra'
    assert db.notified_before_commit()


# --- 9: demand.cancelled --------------------------------------------------------------------------

def test_cancel_tells_owners_with_live_bids(monkeypatch):
    load = demand()
    monkeypatch.setattr(demands, 'demand_for', AsyncMock(return_value=load))
    monkeypatch.setattr(demands, 'audit', lambda *a, **k: None)
    bidders = [uuid.uuid4()]
    db = FakeDB(scalars=[[], bidders])
    asyncio.run(demands.cancel_demand(load.id, demands.CancelInput(reason='Plans changed'), db=db, user=SimpleNamespace(id=load.customer_id)))
    [sent] = db.sent
    assert sent.event is EventType.DEMAND_CANCELLED and sent.user_id == bidders[0] and sent.actor == load.customer_id
    assert sent.key == f'demand.cancelled:{load.id}:{bidders[0]}'
    query = sql([entry[1] for entry in db.log if entry[0] == 'scalars'][1])
    assert "'active'" in query and "'selected'" in query
    assert db.notified_before_commit()


# --- 10: assignment.confirmed ---------------------------------------------------------------------

@pytest.mark.parametrize('trip_status', ['driver_assigned', 'booking_confirmed'])
def test_assignment_tells_the_customer_with_the_booking_reference_only(monkeypatch, trip_status):
    load = demand(status='allocated')
    provider = SimpleNamespace(id=uuid.uuid4(), user_id=uuid.uuid4())
    driver = SimpleNamespace(id=uuid.uuid4())
    item = SimpleNamespace(id=uuid.uuid4(), quote_id=uuid.uuid4(), booking_id=uuid.uuid4(), vehicle_id=uuid.uuid4(), driver_id=None,
                           customer_id=load.customer_id, status='paid', payment_status='captured', order_state='created',
                           expires_at=NOW, quote_snapshot={}, fee_snapshot={}, contact_revealed_at=None, credit_id=None,
                           contact_kind='provider', request_id=load.id)
    order = []
    async def assign(*args):
        order.append('assign_driver')
    for name, value in {'selection_for': AsyncMock(return_value=(item, load)), 'provider_for': AsyncMock(return_value=provider),
                        'settled': lambda x: True, 'eligible_vehicle': AsyncMock(), 'eligible_driver': AsyncMock(return_value=driver),
                        'assign_driver': assign, 'audit': lambda *a, **k: None}.items():
        monkeypatch.setattr(demands, name, value)
    quote = SimpleNamespace(provider_id=provider.id, estimated_pickup=NOW, estimated_delivery=NOW)
    db = FakeDB(scalar=[SimpleNamespace(id=uuid.uuid4(), status=trip_status)],
                gets={'Quote': quote, 'Booking': SimpleNamespace(id=item.booking_id, public_id='TX-BOOKING1')})
    asyncio.run(demands.confirm_assignment(item.id, demands.AssignmentInput(driver_id=driver.id, vehicle_id=item.vehicle_id),
                                           db=db, user=SimpleNamespace(id=provider.user_id)))
    [sent] = db.sent
    assert sent.event is EventType.ASSIGNMENT_CONFIRMED and sent.user_id == load.customer_id and sent.actor == provider.user_id
    assert sent.key == f'assignment.confirmed:{item.id}:{driver.id}'
    assert sent.context == {'route': 'Delhi → Jaipur', 'reference': 'TX-BOOKING1'}
    assert (sent.entity_type, sent.entity_id) == ('booking', item.booking_id)
    assert db.notified_before_commit()


# --- 11: refund.processed / refund.failed ---------------------------------------------------------

@pytest.mark.parametrize('outcome,event', [('refund_processed', EventType.REFUND_PROCESSED), ('refund_failed', EventType.REFUND_FAILED),
                                           ('refund_pending', None), ('duplicate_or_stale_refund', None), ('refund_amount_mismatch', None)])
def test_refund_outcome_tells_the_customer(monkeypatch, outcome, event):
    from app.core import database
    from app.services import connection_refunds
    load = demand()
    item = SimpleNamespace(id=uuid.uuid4(), booking_id=uuid.uuid4(), customer_id=load.customer_id, gateway_payment_id='pay_x',
                           status='refund_requested', payment_status='captured', cancelled_at=None, contact_revealed_at=None)
    refund = SimpleNamespace(id=uuid.uuid4(), gateway_payment_id='pay_x', amount=Decimal('1200.00'), attempt_count=2)
    monkeypatch.setattr(database, 'acquire_idempotency_lock', AsyncMock())
    monkeypatch.setattr(market, 'selection_for', AsyncMock(return_value=(item, load)))
    monkeypatch.setattr(connection_refunds, 'apply_refund_entity', lambda db, item, refund, entity: outcome)
    db = FakeDB(scalar=[None, SimpleNamespace(id=item.id), SimpleNamespace(), refund])
    status = {'refund.processed': 'processed', 'refund.failed': 'failed'}
    kind = 'refund.failed' if outcome == 'refund_failed' else 'refund.processed'
    asyncio.run(market.reconcile_event(db, 'evt-1234567', kind, {'id': 'rfnd_1', 'payment_id': 'pay_x', 'status': status[kind]}))
    if event is None:
        assert db.sent == []
        return
    [sent] = db.sent
    assert sent.event is event and sent.user_id == load.customer_id and sent.actor is None
    assert sent.context == {'amount': Decimal('1200.00'), 'reference': 'TR-PUBLIC1'}
    expected_key = f'refund.processed:{refund.id}' if event is EventType.REFUND_PROCESSED else f'refund.failed:{refund.id}:a2'
    assert sent.key == expected_key
    assert 'pay_x' not in sent.key and 'rfnd' not in sent.key


# --- 11 via the refund executor: the executor and the webhook share one keyed notice ------------------

@pytest.mark.parametrize('status,event', [('processed', EventType.REFUND_PROCESSED), ('failed', EventType.REFUND_FAILED), ('pending', None)])
def test_refund_executor_outcome_tells_the_customer(monkeypatch, status, event):
    from app.services import connection_refunds
    load = demand()
    item = SimpleNamespace(id=uuid.uuid4(), request_id=load.id, customer_id=load.customer_id, cancelled_at=NOW, contact_revealed_at=None,
                           gateway_payment_id='pay_x', gateway_order_id='order_x', payment_status='captured', fee_amount=Decimal('1200.00'),
                           currency='INR', status='refund_requested')
    refund = SimpleNamespace(id=uuid.uuid4(), status='pending', gateway_refund_id='rfnd_1', amount=Decimal('1200.00'), currency='INR',
                             request_payload=None, gateway_payment_id='pay_x', idempotency_key=None, attempt_count=0, last_attempt_at=None,
                             last_error_code=None)
    dbs = []

    class Session:
        async def __aenter__(self):
            db = FakeDB(gets={'TransportRequest': load})
            dbs.append(db)
            return db

        async def __aexit__(self, *exc):
            return False

    def apply(db, item_, refund_, entity):
        refund_.status = entity['status']
        return 'refund_' + entity['status']
    monkeypatch.setattr(connection_refunds, 'locked_refund', AsyncMock(return_value=(item, refund)))
    monkeypatch.setattr(connection_refunds, 'audit', lambda *a, **k: None)
    monkeypatch.setattr(connection_refunds, 'apply_refund_entity', apply)
    gateway = SimpleNamespace(fetch_payment=AsyncMock(return_value={'id': 'pay_x', 'order_id': 'order_x', 'amount': 120000, 'currency': 'INR', 'status': 'captured'}),
                              fetch_refund=AsyncMock(return_value={'id': 'rfnd_1', 'payment_id': 'pay_x', 'status': status}))
    asyncio.run(connection_refunds.execute_refund(lambda: Session(), refund.id, gateway))
    sent = [s for db in dbs for s in db.sent]
    if event is None:
        assert sent == []
        return
    [notice] = sent
    assert notice.event is event and notice.user_id == load.customer_id and notice.actor is None
    assert notice.context == {'amount': Decimal('1200.00'), 'reference': 'TR-PUBLIC1'}
    expected_key = f'refund.processed:{refund.id}' if event is EventType.REFUND_PROCESSED else f'refund.failed:{refund.id}:a1'
    assert notice.key == expected_key
    final = dbs[-1]
    assert final.notified_before_commit()
