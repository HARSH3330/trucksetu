"""Free connections (owner decisions 2026-12-10): welcome credit at sign-up, credits usable only after PAN
verification, referral invite details and the admin provider-failure credit. Fakes only; no database."""
import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException, Response

from app.api import connection_fee_policy as policy
from app.api import referrals
from app.core.config import settings
from app.services import customer_kyc, free_connections


def run(coroutine):
    return asyncio.run(coroutine)


def kyc(monkeypatch, status):
    application = SimpleNamespace(status=status) if status else None
    monkeypatch.setattr(customer_kyc, 'current_application', AsyncMock(return_value=application))
    monkeypatch.setattr(settings, 'CUSTOMER_KYC_TEST_SIMULATION', False)


def customer(*roles, mobile=None):
    return SimpleNamespace(id=uuid.uuid4(), mobile=mobile, roles=[SimpleNamespace(role=r) for r in roles or ('customer',)])


@pytest.mark.parametrize('status,usable', [(None, False), ('under_review', False), ('rejected', False), ('suspended', False), ('verified', True)])
def test_credits_are_usable_only_after_pan_verification(monkeypatch, status, usable):
    kyc(monkeypatch, status)
    use = run(free_connections.credit_use_status(object(), uuid.uuid4()))
    assert use['can_use_credits'] is usable
    assert use['verification_required_reason'] == (None if usable else 'Verify your PAN to use your free connection.')


def test_explicit_test_simulation_counts_as_verified_only_in_test_env(monkeypatch):
    kyc(monkeypatch, None)
    monkeypatch.setattr(settings, 'CUSTOMER_KYC_TEST_SIMULATION', True)
    monkeypatch.setattr(settings, 'APP_ENV', 'production')
    assert run(free_connections.customer_verified(object(), uuid.uuid4())) is False
    monkeypatch.setattr(settings, 'APP_ENV', 'test')
    assert run(free_connections.customer_verified(object(), uuid.uuid4())) is True


def test_signup_welcome_credit_is_for_customers_and_behind_the_switch(monkeypatch):
    issued = AsyncMock(return_value='credit')
    monkeypatch.setattr(free_connections, 'issue_welcome_credit', issued)
    monkeypatch.setattr(settings, 'ENABLE_WELCOME_CREDIT', False)
    assert run(free_connections.issue_signup_welcome_credit(object(), customer())) is None
    monkeypatch.setattr(settings, 'ENABLE_WELCOME_CREDIT', True)
    assert run(free_connections.issue_signup_welcome_credit(object(), customer('truck_owner'))) is None
    issued.assert_not_awaited()
    user = customer()
    assert run(free_connections.issue_signup_welcome_credit('db', user)) == 'credit'
    issued.assert_awaited_once_with('db', user, None)


def welcome_db(existing_for_account=None, existing_for_phone=None):
    db = SimpleNamespace(added=[])
    db.scalar = AsyncMock(side_effect=[existing_for_account, existing_for_phone])
    db.add = db.added.append
    db.flush = AsyncMock()
    return db


def test_welcome_credit_once_per_account_and_per_phone(monkeypatch):
    monkeypatch.setattr(free_connections, 'acquire_idempotency_lock', AsyncMock())
    user = customer(mobile='+919811100001')
    credit = run(free_connections.issue_welcome_credit(welcome_db(), user, None))
    assert credit.customer_id == user.id and credit.source_kind == 'welcome'
    assert timedelta(days=89) < credit.expires_at - datetime.now(UTC) <= timedelta(days=90)
    assert run(free_connections.issue_welcome_credit(welcome_db(existing_for_account=uuid.uuid4()), user, None)) is None
    db = welcome_db(existing_for_phone=uuid.uuid4())
    assert run(free_connections.issue_welcome_credit(db, user, None)) is None
    assert [getattr(row, 'action', None) for row in db.added] == ['credit.welcome_skipped_same_phone']


def test_signup_issues_welcome_credit_and_records_referral(monkeypatch):
    from starlette.requests import Request
    from app.api import auth
    record, welcome = AsyncMock(), AsyncMock()
    monkeypatch.setattr(free_connections, 'record_referral', record)
    monkeypatch.setattr(free_connections, 'issue_signup_welcome_credit', welcome)
    monkeypatch.setattr(auth, 'enforce_rate_limit', AsyncMock())
    monkeypatch.setattr(auth, 'issue_session', AsyncMock(return_value={'user': {}}))
    db = SimpleNamespace(scalar=AsyncMock(return_value=None), add=MagicMock(), flush=AsyncMock(), commit=AsyncMock())
    payload = auth.SignupInput(full_name='Fictional Shipper', email='shipper@example.com', password='FictionalOnly123', referral_code='AB12CD34')
    run(auth.signup(payload, Request({'type': 'http', 'headers': [], 'client': ('127.0.0.1', 1)}), db=db, sender=None))
    user = record.await_args.args[1]
    assert record.await_args.args[2] == 'AB12CD34' and {r.role for r in user.roles} == {'customer'}
    welcome.assert_awaited_once_with(db, user)


def selection(customer_id):
    return SimpleNamespace(id=uuid.uuid4(), customer_id=customer_id, status='pending', order_state='not_created', gateway_order_id=None,
                           credit_id=None, fee_snapshot={})


def credit_row(customer_id, **changes):
    values = dict(id=uuid.uuid4(), customer_id=customer_id, source_kind='welcome', status='available', source_selection_id=None,
                  reserved_selection_id=None, redeemed_selection_id=None, expires_at=datetime.now(UTC) + timedelta(days=30))
    return SimpleNamespace(**{**values, **changes})


def apply_setup(monkeypatch, status):
    kyc(monkeypatch, status)
    user = SimpleNamespace(id=uuid.uuid4())
    item, credit = selection(user.id), credit_row(user.id)
    monkeypatch.setattr(policy, 'selection_for', AsyncMock(return_value=(item, object())))
    monkeypatch.setattr(policy, 'acquire_idempotency_lock', AsyncMock())
    monkeypatch.setattr(policy, 'selection_view', lambda row: {'id': str(row.id), 'credit_id': str(row.credit_id)})
    db = SimpleNamespace(scalar=AsyncMock(return_value=credit), add=MagicMock(), commit=AsyncMock())
    return user, item, credit, db


def test_unverified_customer_cannot_reserve_a_credit(monkeypatch):
    user, item, credit, db = apply_setup(monkeypatch, 'under_review')
    with pytest.raises(HTTPException) as refused:
        run(policy.apply_credit(item.id, policy.ApplyCredit(credit_id=credit.id), db=db, user=user))
    assert refused.value.status_code == 403 and refused.value.detail == 'Verify your PAN to use your free connection.'
    assert credit.status == 'available' and item.credit_id is None
    db.commit.assert_not_awaited()


def test_verified_customer_reserves_the_credit(monkeypatch):
    user, item, credit, db = apply_setup(monkeypatch, 'verified')
    result = run(policy.apply_credit(item.id, policy.ApplyCredit(credit_id=credit.id), db=db, user=user))
    assert credit.status == 'reserved' and credit.reserved_selection_id == item.id and item.credit_id == credit.id
    assert result['credit_id'] == str(credit.id) and item.fee_snapshot['connection_fee_waived'] is True


def test_someone_elses_credit_is_not_found_before_the_verification_check(monkeypatch):
    user, item, _, db = apply_setup(monkeypatch, 'under_review')
    db.scalar = AsyncMock(return_value=credit_row(uuid.uuid4()))
    with pytest.raises(HTTPException) as refused:
        run(policy.apply_credit(item.id, policy.ApplyCredit(credit_id=uuid.uuid4()), db=db, user=user))
    assert refused.value.status_code == 404


@pytest.mark.parametrize('status', ['under_review', 'verified'])
def test_credit_listing_says_whether_credits_can_be_used(monkeypatch, status):
    kyc(monkeypatch, status)
    user = SimpleNamespace(id=uuid.uuid4())
    rows = [credit_row(user.id), credit_row(user.id, status='redeemed')]
    db = SimpleNamespace(scalars=AsyncMock(return_value=rows))
    listed = run(policy.credits(db=db, user=user))
    verified = status == 'verified'
    assert isinstance(listed, list) and [row['kind'] for row in listed] == ['welcome', 'welcome']
    assert [row['usable'] for row in listed] == [verified, False]
    assert all(row['can_use_credits'] is verified for row in listed)
    summary = run(policy.credits_summary(db=db, user=user))
    assert summary['can_use_credits'] is verified and summary['available_count'] == 1 and len(summary['credits']) == 2
    assert summary['verification_required_reason'] == (None if verified else 'Verify your PAN to use your free connection.')


def test_referral_counts_group_by_status(monkeypatch):
    monkeypatch.setattr(free_connections, 'rewards_this_month', AsyncMock(return_value=2))
    result = SimpleNamespace(all=lambda: [('pending', 3), ('rewarded', 4), ('limit_reached', 1)])
    db = SimpleNamespace(execute=AsyncMock(return_value=result))
    assert run(free_connections.referral_counts(db, uuid.uuid4(), datetime.now(UTC))) == {'pending': 3, 'rewarded': 4, 'limit_reached': 1, 'rewards_this_month': 2}


def test_referral_endpoint_gives_code_invite_link_and_counts(monkeypatch):
    monkeypatch.setattr(settings, 'ENABLE_PROMOTIONS', True)
    monkeypatch.setattr(settings, 'PUBLIC_FRONTEND_URL', 'https://www.transivox.in/')
    monkeypatch.setattr(referrals, 'referral_code_for', AsyncMock(return_value='AB12CD34'))
    monkeypatch.setattr(referrals, 'referral_counts', AsyncMock(return_value={'pending': 2, 'rewarded': 5, 'limit_reached': 1, 'rewards_this_month': 5}))
    monkeypatch.setattr(referrals, 'credit_use_status', AsyncMock(return_value={'can_use_credits': False, 'verification_required_reason': 'Verify your PAN to use your free connection.'}))
    response = Response()
    body = run(referrals.my_referral(response, db=SimpleNamespace(commit=AsyncMock()), user=SimpleNamespace(id=uuid.uuid4())))
    assert body['code'] == 'AB12CD34' and body['invite_path'] == '/?ref=AB12CD34' and body['link'] == 'https://www.transivox.in/?ref=AB12CD34'
    assert body['counts'] == {'pending': 2, 'rewarded': 5, 'limit_reached': 1}
    assert body['rewards_this_month'] == 5 and body['remaining_this_month'] == 0 and body['monthly_limit_reached'] is True
    assert body['can_use_credits'] is False and response.headers['Cache-Control'] == 'private, no-store'
    monkeypatch.setattr(settings, 'ENABLE_PROMOTIONS', False)
    assert run(referrals.my_referral(Response(), db=object(), user=object())) == {'enabled': False}


def failure_setup(monkeypatch, *, prior=None, revealed=True, payment_status='captured'):
    customer_id = uuid.uuid4()
    item = SimpleNamespace(id=uuid.uuid4(), customer_id=customer_id, status='paid', payment_status=payment_status,
                           contact_revealed_at=datetime.now(UTC) if revealed else None)
    monkeypatch.setattr(policy, 'selection_for', AsyncMock(return_value=(item, object())))
    db = SimpleNamespace(scalar=AsyncMock(return_value=prior), added=[], flush=AsyncMock(), commit=AsyncMock())
    db.add = db.added.append
    return item, db


def test_admin_provider_failure_credit_is_one_credit_for_the_customer(monkeypatch):
    item, db = failure_setup(monkeypatch)
    admin = SimpleNamespace(id=uuid.uuid4())
    from app.services.demand_schemas import ReasonInput
    view = run(policy.confirm_failure(item.id, ReasonInput(reason='Truck owner never arrived'), db=db, user=admin))
    [credit, audit] = db.added
    assert credit.customer_id == item.customer_id and credit.source_selection_id == item.id and credit.issued_by == admin.id
    assert item.status == 'provider_failed' and audit.action == 'connection.provider_failure_confirmed'
    assert view['source_selection_id'] == str(item.id)
    db.commit.assert_awaited_once()


def test_admin_provider_failure_credit_guards(monkeypatch):
    from app.services.demand_schemas import ReasonInput
    reason = ReasonInput(reason='Truck owner never arrived')
    prior = credit_row(uuid.uuid4())
    item, db = failure_setup(monkeypatch, prior=prior)
    assert run(policy.confirm_failure(item.id, reason, db=db, user=SimpleNamespace(id=uuid.uuid4())))['id'] == str(prior.id)
    assert db.added == []
    item, db = failure_setup(monkeypatch, revealed=False)
    with pytest.raises(HTTPException) as refused:
        run(policy.confirm_failure(item.id, reason, db=db, user=SimpleNamespace(id=uuid.uuid4())))
    assert refused.value.status_code == 409
    item, db = failure_setup(monkeypatch)
    with pytest.raises(HTTPException) as refused:
        run(policy.confirm_failure(item.id, reason, db=db, user=SimpleNamespace(id=item.customer_id)))
    assert refused.value.status_code == 403
