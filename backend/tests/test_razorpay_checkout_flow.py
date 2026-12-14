"""Live Razorpay checkout: honest failure reasons, recovery from a failed order, and verify-on-return (no network, no database)."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import uuid
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from app.api import demands
from app.core.config import settings
from app.services import payments
from app.services.demand_schemas import PaymentProof

SECRET = 'fictional_secret_value_1234'


@pytest.fixture(autouse=True)
def keys(monkeypatch):
    monkeypatch.setattr(settings, 'RAZORPAY_KEY_ID', 'rzp_live_FICTIONAL')
    monkeypatch.setattr(settings, 'RAZORPAY_KEY_SECRET', SECRET)


def signature(order_id, payment_id, secret=SECRET):
    return hmac.new(secret.encode(), f'{order_id}|{payment_id}'.encode(), hashlib.sha256).hexdigest()


def test_key_mode_reports_prefix_only():
    assert payments.razorpay_key_mode('rzp_live_abc') == 'live'
    assert payments.razorpay_key_mode('rzp_test_abc') == 'test'
    assert payments.razorpay_key_mode('  ') == 'missing'
    assert payments.razorpay_key_mode('abc') == 'unrecognised'


def test_gateway_error_keeps_razorpay_reason_but_never_the_secret():
    response = httpx.Response(401, json={'error': {'code': 'BAD_REQUEST_ERROR', 'description': f'Authentication failed {SECRET}'}})
    error = payments.gateway_error_from_response(response)
    assert error.details() == {'status_code': 401, 'code': 'BAD_REQUEST_ERROR', 'description': 'Authentication failed [secret]'}
    assert SECRET not in str(error.details())


def test_live_gateway_raises_typed_error_with_reason(monkeypatch):
    def handler(request):
        assert request.url.path == '/v1/orders'
        return httpx.Response(400, json={'error': {'code': 'BAD_REQUEST_ERROR', 'description': 'Your account is not activated'}})
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    with pytest.raises(payments.GatewayError) as caught:
        asyncio.run(payments.RazorpayGateway().create_order(Decimal('9.00'), 'INR', 'connect-x'))
    assert caught.value.status_code == 400 and 'not activated' in caught.value.description


def test_missing_credentials_is_a_typed_error(monkeypatch):
    monkeypatch.setattr(settings, 'RAZORPAY_KEY_SECRET', '')
    with pytest.raises(payments.GatewayError) as caught:
        asyncio.run(payments.RazorpayGateway().create_order(Decimal('9.00'), 'INR', 'connect-x'))
    assert caught.value.code == 'CREDENTIALS_MISSING'


def test_checkout_signature():
    good = signature('order_A', 'pay_B')
    assert payments.verify_checkout_signature('order_A', 'pay_B', good)
    assert not payments.verify_checkout_signature('order_A', 'pay_C', good)
    assert not payments.verify_checkout_signature('order_A', 'pay_B', signature('order_A', 'pay_B', 'other'))


# ── endpoint flows with fakes ──────────────────────────────────────────

class DB:
    def __init__(self):
        self.commits = 0

    async def commit(self):
        self.commits += 1


def selection(**extra):
    values = dict(id=uuid.uuid4(), status='pending', payment_status='pending', order_state='not_created', gateway_order_id=None,
                  credit_id=None, fee_amount=Decimal('9.00'), currency='INR')
    values.update(extra)
    return SimpleNamespace(**values)


@pytest.fixture
def wired(monkeypatch):
    """Route the endpoint's collaborators to in-memory fakes and record audits."""
    state = SimpleNamespace(item=selection(), audits=[], events=[])
    load = SimpleNamespace(customer_id='customer')

    async def selection_for(db, identity, **_):
        return state.item, load

    async def nothing(*a, **k):
        return None

    async def contact(db, item):
        return True

    async def reconcile(db, event_id, kind, entity):
        state.events.append((event_id, kind, entity))
        if kind == 'payment.captured':
            state.item.payment_status, state.item.status = 'captured', 'paid'

    async def views(db, rows, **_):
        return [{'payment_status': rows[0].payment_status}]

    fee = SimpleNamespace(test_only=False)
    monkeypatch.setattr(demands, 'selection_for', selection_for)
    monkeypatch.setattr(demands, 'enforce_rate_limit', nothing)
    monkeypatch.setattr(demands, 'selected_contact', contact)
    monkeypatch.setattr(demands, 'require_policy', lambda kind='marketplace': fee)
    monkeypatch.setattr(demands, 'audit', lambda db, actor, action, kind, identity, details=None: state.audits.append((action, details)))
    monkeypatch.setattr(demands, 'reconcile_event', reconcile)
    monkeypatch.setattr(demands, 'selection_views', views)
    monkeypatch.setattr(settings, 'ENABLE_REAL_CONNECTION_CHECKOUT', True)
    monkeypatch.setattr(settings, 'CONNECTION_FEE_TAX_CONFIRMED', True)
    return state


USER = SimpleNamespace(id='customer')


class Gateway(payments.RazorpayGateway):
    def __init__(self, *, fail=None, orders=(), payment=None):
        self.fail, self.orders, self.payment, self.created, self.captured = fail, list(orders), payment, [], []

    async def create_order(self, amount, currency, receipt):
        if self.fail:
            raise self.fail
        self.created.append(receipt)
        return {'id': 'order_NEW', 'amount': int(amount * 100), 'currency': currency}

    async def orders_for_receipt(self, receipt):
        return self.orders

    async def fetch_payment(self, payment_id):
        return dict(self.payment)

    async def capture_payment(self, payment_id, amount, currency):
        self.captured.append((payment_id, amount, currency))
        return {**self.payment, 'status': 'captured'}


def test_order_failure_records_razorpay_reason_and_says_no_money_taken(wired):
    gateway = Gateway(fail=payments.GatewayError('x', status_code=401, code='BAD_REQUEST_ERROR', description='Authentication failed'))
    with pytest.raises(HTTPException) as caught:
        asyncio.run(demands.checkout_order(wired.item.id, SimpleNamespace(), DB(), USER, gateway))
    assert caught.value.status_code == 503 and 'No money was taken' in caught.value.detail
    assert wired.item.order_state == 'unknown'
    action, details = wired.audits[-1]
    assert action == 'connection.order_needs_reconciliation'
    assert details['gateway'] == {'status_code': 401, 'code': 'BAD_REQUEST_ERROR', 'description': 'Authentication failed', 'key_mode': 'live'}


def test_failed_order_with_nothing_at_razorpay_can_be_retried(wired):
    wired.item.order_state = 'unknown'
    gateway = Gateway(orders=[])
    result = asyncio.run(demands.checkout_order(wired.item.id, SimpleNamespace(), DB(), USER, gateway))
    assert result['order_id'] == 'order_NEW' and result['amount'] == 900
    assert gateway.created == ['connect-' + wired.item.id.hex[:24]]
    assert ('connection.order_reconciled', {'order_found': False}) in wired.audits


def test_lost_order_answer_adopts_the_existing_razorpay_order(wired):
    wired.item.order_state = 'unknown'
    gateway = Gateway(orders=[{'id': 'order_OLD', 'amount': 900, 'currency': 'INR'}])
    result = asyncio.run(demands.checkout_order(wired.item.id, SimpleNamespace(), DB(), USER, gateway))
    assert result['order_id'] == 'order_OLD' and gateway.created == []


def test_order_with_a_different_amount_is_left_for_review(wired):
    wired.item.order_state = 'unknown'
    gateway = Gateway(orders=[{'id': 'order_OLD', 'amount': 9900, 'currency': 'INR'}])
    with pytest.raises(HTTPException) as caught:
        asyncio.run(demands.checkout_order(wired.item.id, SimpleNamespace(), DB(), USER, gateway))
    assert caught.value.status_code == 409 and gateway.created == []


def proof(order='order_NEW', payment='pay_P1', sig=None):
    return PaymentProof(razorpay_order_id=order, razorpay_payment_id=payment, razorpay_signature=sig or signature(order, payment))


def test_verify_captures_an_authorised_payment_and_unlocks(wired):
    wired.item.gateway_order_id, wired.item.order_state = 'order_NEW', 'created'
    gateway = Gateway(payment={'id': 'pay_P1', 'order_id': 'order_NEW', 'amount': 900, 'currency': 'INR', 'status': 'authorized'})
    result = asyncio.run(demands.verify_payment(wired.item.id, proof(), SimpleNamespace(), DB(), USER, gateway))
    assert gateway.captured == [('pay_P1', Decimal('9.00'), 'INR')]
    assert wired.events[0][:2] == ('client-verify:pay_P1:captured', 'payment.captured')
    assert result == {'payment_status': 'captured'}


def test_verify_rejects_a_forged_signature_without_calling_razorpay(wired):
    wired.item.gateway_order_id = 'order_NEW'
    gateway = Gateway(payment=None)
    with pytest.raises(HTTPException) as caught:
        asyncio.run(demands.verify_payment(wired.item.id, proof(sig='0' * 64), SimpleNamespace(), DB(), USER, gateway))
    assert caught.value.status_code == 400 and not wired.events


def test_verify_rejects_a_payment_for_another_order(wired):
    wired.item.gateway_order_id = 'order_NEW'
    gateway = Gateway(payment={'id': 'pay_P1', 'order_id': 'order_OTHER', 'amount': 900, 'currency': 'INR', 'status': 'captured'})
    with pytest.raises(HTTPException) as caught:
        asyncio.run(demands.verify_payment(wired.item.id, proof(), SimpleNamespace(), DB(), USER, gateway))
    assert caught.value.status_code == 409 and not wired.events


def test_verify_is_a_no_op_once_the_webhook_already_confirmed(wired):
    wired.item.gateway_order_id, wired.item.payment_status = 'order_NEW', 'captured'
    result = asyncio.run(demands.verify_payment(wired.item.id, proof(), SimpleNamespace(), DB(), USER, Gateway()))
    assert result == {'payment_status': 'captured'} and not wired.events


def test_free_connection_cannot_be_spent_before_pan_is_verified(wired, monkeypatch):
    from app.services import free_connections

    async def unverified(db, user_id):
        return False
    monkeypatch.setattr(free_connections, 'customer_verified', unverified)
    wired.item.credit_id = uuid.uuid4()
    with pytest.raises(HTTPException) as caught:
        asyncio.run(demands.checkout_order(wired.item.id, SimpleNamespace(), DB(), USER, Gateway()))
    assert caught.value.status_code == 403 and 'Verify your PAN' in caught.value.detail
    assert wired.item.payment_status == 'pending'


# ── production refuses Razorpay test keys (2026-12-14: live site had rzp_test_ keys) ──

def test_production_with_test_keys_turns_real_checkout_off(monkeypatch):
    monkeypatch.setattr(settings, 'APP_ENV', 'production')
    monkeypatch.setattr(settings, 'RAZORPAY_KEY_ID', 'rzp_test_FICTIONAL')
    assert demands.live_payment_keys_ready() is False
    monkeypatch.setattr(settings, 'RAZORPAY_KEY_ID', 'rzp_live_FICTIONAL')
    assert demands.live_payment_keys_ready() is True


def test_test_keys_are_fine_outside_production(monkeypatch):
    monkeypatch.setattr(settings, 'APP_ENV', 'test')
    monkeypatch.setattr(settings, 'RAZORPAY_KEY_ID', 'rzp_test_FICTIONAL')
    assert demands.live_payment_keys_ready() is True


def test_checkout_with_test_keys_in_production_is_refused_before_any_gateway_call(wired, monkeypatch):
    monkeypatch.setattr(settings, 'APP_ENV', 'production')
    monkeypatch.setattr(settings, 'RAZORPAY_KEY_ID', 'rzp_test_FICTIONAL')
    gateway = Gateway()
    with pytest.raises(HTTPException) as caught:
        asyncio.run(demands.checkout_order(wired.item.id, SimpleNamespace(), DB(), USER, gateway))
    assert caught.value.status_code == 503 and 'No money was taken' in caught.value.detail
    assert gateway.created == [] and wired.item.order_state == 'not_created'


def test_site_config_reports_checkout_off_with_test_keys_in_production(monkeypatch):
    fee = SimpleNamespace(test_only=False, total=Decimal('9.00'), tax_amount=Decimal('1.37'),
                          model_dump=lambda mode=None: {'amount': '9.00'})
    monkeypatch.setattr(demands, 'read_policy', lambda kind='marketplace': fee if kind == 'fee' else SimpleNamespace(driver_assignment='x'))
    monkeypatch.setattr(settings, 'ENABLE_CUSTOMER_DEMAND_MARKETPLACE', True)
    monkeypatch.setattr(settings, 'ENABLE_REAL_CONNECTION_CHECKOUT', True)
    monkeypatch.setattr(settings, 'CONNECTION_FEE_TAX_CONFIRMED', True)
    monkeypatch.setattr(settings, 'APP_ENV', 'production')
    monkeypatch.setattr(settings, 'RAZORPAY_KEY_ID', 'rzp_test_FICTIONAL')
    config = asyncio.run(demands.marketplace_config())
    assert config['checkout_available'] is False and config['real_checkout_available'] is False
    monkeypatch.setattr(settings, 'RAZORPAY_KEY_ID', 'rzp_live_FICTIONAL')
    config = asyncio.run(demands.marketplace_config())
    assert config['checkout_available'] is True and config['real_checkout_available'] is True
