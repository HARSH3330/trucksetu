"""Isolated migrated PostgreSQL: welcome credits, credit-waived (₹0) connections and referral rewards.
Simulated signed captures only; no gateway money movement, no real messages."""
import uuid
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import select

from app.api.demands import get_connection_gateway
from app.core import database
from app.core.config import settings
from app.core.security import create_access_token
from app.main import app
from app.models import ConnectionFeeCredit, CustomerKYCApplication, Referral, User, UserRole
from app.services.dependencies import get_private_document_storage
from app.services.free_connections import issue_welcome_credit
from _local_release_db import migrated_schema, run_local
from test_connection_fee_policy_database import capture
from test_demand_marketplace_database import LocalGateway, actors_and_payload, configure, prepare_selection


def switches(monkeypatch, welcome=True, promotions=True):
    configure(monkeypatch)
    monkeypatch.setattr(settings, 'ENABLE_WELCOME_CREDIT', welcome)
    monkeypatch.setattr(settings, 'ENABLE_PROMOTIONS', promotions)


def bearer(user_id):
    return {'Authorization': 'Bearer ' + create_access_token({'sub': str(user_id), 'sv': 0})}


async def new_customer(factory, mobile=None, verified_mobile=False):
    async with factory() as db:
        user = User(full_name='Fictional new customer', email=f'new-{uuid.uuid4().hex[:10]}@example.com', password_hash='unused',
                    mobile=mobile, mobile_verified=verified_mobile, email_verified=True, roles=[UserRole(role='customer')])
        db.add(user); await db.flush()
        application = CustomerKYCApplication(user_id=user.id, status='under_review', policy_version='local-policy', required_documents=[])
        db.add(application); await db.commit()
        return user.id, application.id


async def credits_of(factory, user_id):
    async with factory() as db:
        return list(await db.scalars(select(ConnectionFeeCredit).where(ConnectionFeeCredit.customer_id == user_id).order_by(ConnectionFeeCredit.created_at)))


async def give_credit(factory, user_id, **changes):
    async with factory() as db:
        user = await db.get(User, user_id)
        credit = await issue_welcome_credit(db, user, None)
        assert credit is not None
        for key, value in changes.items():
            setattr(credit, key, value)
        await db.commit()
        return str(credit.id)


def test_welcome_credit_is_issued_once_per_account_and_phone_when_pan_is_approved(monkeypatch):
    switches(monkeypatch)

    async def exercise():
        async with migrated_schema() as (_, factory):
            monkeypatch.setattr(database, 'get_session_factory', lambda: factory)
            headers, _, _, _ = await actors_and_payload(factory)
            admin = headers[4]
            review = {'decision': 'verified', 'reason': 'Fictional PAN checked by the reviewer', 'document_decisions': {}}
            # No documents are accepted in these fictional reviews, so storage is never touched (no S3).
            app.dependency_overrides[get_private_document_storage] = lambda: object()
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://localhost') as c:
                first, first_app = await new_customer(factory, mobile='+919811100001')
                assert (await c.post(f'/api/v1/customer-kyc/admin/applications/{first_app}/review', headers=admin, json=review)).status_code == 200
                listed = (await c.get('/api/v1/connection-credits/mine', headers=bearer(first))).json()
                assert [item['kind'] for item in listed] == ['welcome'] and listed[0]['status'] == 'available'
                expires = datetime.fromisoformat(listed[0]['expires_at'])
                assert timedelta(days=89) < expires - datetime.now(UTC) <= timedelta(days=90)
                # Same phone number on a second account: no second welcome credit.
                second, second_app = await new_customer(factory, mobile='9811100001')
                assert (await c.post(f'/api/v1/customer-kyc/admin/applications/{second_app}/review', headers=admin, json=review)).status_code == 200
                assert await credits_of(factory, second) == []
                # Switched off: nothing is issued.
                monkeypatch.setattr(settings, 'ENABLE_WELCOME_CREDIT', False)
                third, third_app = await new_customer(factory, mobile='+919811100003')
                assert (await c.post(f'/api/v1/customer-kyc/admin/applications/{third_app}/review', headers=admin, json=review)).status_code == 200
                assert await credits_of(factory, third) == []
            app.dependency_overrides.pop(get_private_document_storage, None)
            async with factory() as db:
                again = await issue_welcome_credit(db, await db.get(User, first), None)
                assert again is None  # never a second welcome credit for the same account
    run_local(exercise())


def test_credit_waived_connection_unlocks_contact_and_cancel_rules(monkeypatch):
    switches(monkeypatch)

    async def exercise():
        async with migrated_schema() as (_, factory):
            monkeypatch.setattr(database, 'get_session_factory', lambda: factory)
            headers, payload, bid, _ = await actors_and_payload(factory)
            customer_id = (await c_user(factory, headers[0]))
            app.dependency_overrides[get_connection_gateway] = LocalGateway
            try:
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://localhost') as c:
                    credit_id = await give_credit(factory, customer_id)

                    async def apply(selected):
                        applied = await c.post(f"/api/v1/demand-selections/{selected['id']}/apply-credit", headers=headers[0], json={'credit_id': credit_id})
                        assert applied.status_code == 200, applied.text

                    _, _, selected, order = await prepare_selection(c, headers, payload, bid, before_checkout=apply)
                    assert order == {'status': 'paid', 'waived': True, 'selection_id': selected['id']}
                    url = '/api/v1/demand-selections/' + selected['id']
                    state = (await c.get(url, headers=headers[0])).json()
                    assert state['status'] == 'paid' and state['payment_status'] == 'waived'
                    assert (await c.post(url + '/order', headers=headers[0])).json()['already_paid'] is True  # no second charge
                    assert (await c.get(url + '/contact', headers=headers[0])).json()['state'] == 'eligible'
                    [credit] = await credits_of(factory, customer_id)
                    assert credit.status == 'redeemed' and str(credit.redeemed_selection_id) == selected['id']
                    # Cancel before reveal: the credit comes back, nothing is refunded because nothing was paid.
                    cancelled = (await c.post(url + '/cancel', headers=headers[0], json={'reason': 'Customer cancelled before contact reveal'})).json()
                    assert cancelled['refund_status'] == 'credit_returned' and cancelled['refund_amount'] == '0.00'
                    [credit] = await credits_of(factory, customer_id)
                    assert credit.status == 'available' and credit.redeemed_selection_id is None and credit.reserved_selection_id is None
                    assert (await c.get(url + '/contact', headers=headers[0])).json()['state'] == 'locked'
            finally:
                app.dependency_overrides.pop(get_connection_gateway, None)
    run_local(exercise())


def test_credit_counts_as_used_after_reveal_and_expired_credits_are_refused(monkeypatch):
    switches(monkeypatch)

    async def exercise():
        async with migrated_schema() as (_, factory):
            monkeypatch.setattr(database, 'get_session_factory', lambda: factory)
            headers, payload, bid, _ = await actors_and_payload(factory)
            customer_id = await c_user(factory, headers[0])
            app.dependency_overrides[get_connection_gateway] = LocalGateway
            try:
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://localhost') as c:
                    expired = await give_credit(factory, customer_id, expires_at=datetime.now(UTC) - timedelta(minutes=1))

                    async def try_expired(selected):
                        refused = await c.post(f"/api/v1/demand-selections/{selected['id']}/apply-credit", headers=headers[0], json={'credit_id': expired})
                        assert refused.status_code == 409 and 'expired' in refused.json()['detail']

                    await prepare_selection(c, headers, payload, bid, before_checkout=try_expired)
            finally:
                app.dependency_overrides.pop(get_connection_gateway, None)
        async with migrated_schema() as (_, factory):
            monkeypatch.setattr(database, 'get_session_factory', lambda: factory)
            headers, payload, bid, _ = await actors_and_payload(factory)
            customer_id = await c_user(factory, headers[0])
            app.dependency_overrides[get_connection_gateway] = LocalGateway
            try:
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://localhost') as c:
                    credit_id = await give_credit(factory, customer_id)

                    async def apply(selected):
                        assert (await c.post(f"/api/v1/demand-selections/{selected['id']}/apply-credit", headers=headers[0], json={'credit_id': credit_id})).status_code == 200

                    _, _, selected, _ = await prepare_selection(c, headers, payload, bid, before_checkout=apply)
                    url = '/api/v1/demand-selections/' + selected['id']
                    assert (await c.post(url + '/reveal', headers=headers[0])).status_code == 200
                    after = (await c.post(url + '/cancel', headers=headers[0], json={'reason': 'Customer cancelled after reveal', 'confirm_after_reveal': True})).json()
                    assert after['refund_status'] == 'not_eligible_after_reveal'
                    [credit] = await credits_of(factory, customer_id)
                    assert credit.status == 'redeemed'
            finally:
                app.dependency_overrides.pop(get_connection_gateway, None)
    run_local(exercise())


def test_referral_signup_reward_limit_and_free_connections_do_not_count(monkeypatch):
    switches(monkeypatch)

    async def exercise():
        async with migrated_schema() as (_, factory):
            monkeypatch.setattr(database, 'get_session_factory', lambda: factory)
            headers, payload, bid, _ = await actors_and_payload(factory)
            referred_id = await c_user(factory, headers[0])
            app.dependency_overrides[get_connection_gateway] = LocalGateway
            try:
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://localhost') as c:
                    referrer_id, _ = await new_customer(factory, mobile='+919822200001')
                    mine = (await c.get('/api/v1/referrals/mine', headers=bearer(referrer_id))).json()
                    assert mine['enabled'] is True and mine['monthly_limit'] == 5 and mine['rewards_this_month'] == 0
                    assert mine['link'].endswith('?ref=' + mine['code'])
                    assert (await c.get('/api/v1/referrals/mine', headers=headers[2])).status_code == 403  # customers only
                    # Sign-up with the code records a pending referral; the same phone as the referrer is refused.
                    signup = {'full_name': 'Fictional referred shipper', 'password': 'FictionalOnly123!', 'role': 'customer', 'referral_code': mine['code']}
                    ok = await c.post('/api/v1/auth/signup', json={**signup, 'email': f'ref-{uuid.uuid4().hex[:8]}@example.com'})
                    assert ok.status_code == 201, ok.text
                    same_phone = await c.post('/api/v1/auth/signup', json={**signup, 'email': f'ref-{uuid.uuid4().hex[:8]}@example.com', 'mobile': '9822200001'})
                    unknown = await c.post('/api/v1/auth/signup', json={**signup, 'email': f'ref-{uuid.uuid4().hex[:8]}@example.com', 'referral_code': 'NOSUCHCODE'})
                    assert same_phone.status_code == unknown.status_code == 201  # sign-up never fails because of a referral
                    async with factory() as db:
                        rows = list(await db.scalars(select(Referral).where(Referral.referrer_id == referrer_id)))
                        assert [row.status for row in rows] == ['pending']
                        # Point the referral at the prepared test customer so it can complete a paid connection.
                        db.add(Referral(referrer_id=referrer_id, referred_id=referred_id, code=mine['code'], status='pending')); await db.commit()
                    # A credit-waived first connection does not trigger the reward.
                    credit_id = await give_credit(factory, referred_id)

                    async def apply(selected):
                        assert (await c.post(f"/api/v1/demand-selections/{selected['id']}/apply-credit", headers=headers[0], json={'credit_id': credit_id})).status_code == 200

                    _, _, free, _ = await prepare_selection(c, headers, payload, bid, before_checkout=apply)
                    async with factory() as db:
                        assert (await db.scalar(select(Referral).where(Referral.referred_id == referred_id))).status == 'pending'
                    await c.post(f"/api/v1/demand-selections/{free['id']}/cancel", headers=headers[0], json={'reason': 'Free test connection cancelled'})
                    # A money-paid first connection rewards both people once the contact is revealed
                    # (before reveal the fee is still fully refundable, so paying and cancelling earns nothing).
                    moved = {**payload, 'pickup_address': 'PRIVATE pickup lane 99'}
                    _, _, paid, order = await prepare_selection(c, headers, moved, {**bid, 'expected_request_revision': 1})
                    assert (await capture(c, order, amount=order['amount'])).status_code == 200
                    async with factory() as db:
                        assert (await db.scalar(select(Referral).where(Referral.referred_id == referred_id))).status == 'pending'
                    assert (await c.post(f"/api/v1/demand-selections/{paid['id']}/reveal", headers=headers[0])).status_code == 200
                    assert (await c.post(f"/api/v1/demand-selections/{paid['id']}/reveal", headers=headers[0])).status_code == 200  # revisit: no second reward
                    async with factory() as db:
                        referral = await db.scalar(select(Referral).where(Referral.referred_id == referred_id))
                        assert referral.status == 'rewarded' and referral.rewarded_at is not None
                    kinds = lambda rows: sorted(row.source_kind for row in rows)
                    assert kinds(await credits_of(factory, referrer_id)) == ['referral']
                    assert kinds(await credits_of(factory, referred_id)) == ['referral', 'welcome']
                    assert (await c.get('/api/v1/referrals/mine', headers=bearer(referrer_id))).json()['rewards_this_month'] == 1
                    # Monthly limit: with 5 rewards already this month, the next referral earns nothing.
                    async with factory() as db:
                        referral = await db.scalar(select(Referral).where(Referral.referred_id == referred_id))
                        for _ in range(4):
                            extra, _ = await new_customer(factory)
                            db.add(Referral(referrer_id=referrer_id, referred_id=extra, code=mine['code'], status='rewarded', rewarded_at=datetime.now(UTC)))
                        late, _ = await new_customer(factory)
                        db.add(Referral(referrer_id=referrer_id, referred_id=late, code=mine['code'], status='pending'))
                        await db.commit()
                    from app.services.free_connections import reward_referral
                    async with factory() as db:
                        await reward_referral(db, late, datetime.now(UTC)); await db.commit()
                        assert (await db.scalar(select(Referral).where(Referral.referred_id == late))).status == 'limit_reached'
                    assert kinds(await credits_of(factory, referrer_id)) == ['referral']
            finally:
                app.dependency_overrides.pop(get_connection_gateway, None)
    run_local(exercise())


def test_referrals_are_hidden_when_promotions_are_off(monkeypatch):
    switches(monkeypatch, promotions=False)

    async def exercise():
        async with migrated_schema() as (_, factory):
            monkeypatch.setattr(database, 'get_session_factory', lambda: factory)
            await actors_and_payload(factory)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://localhost') as c:
                referrer_id, _ = await new_customer(factory)
                assert (await c.get('/api/v1/referrals/mine', headers=bearer(referrer_id))).json() == {'enabled': False}
    run_local(exercise())


async def c_user(factory, header):
    from app.core.security import verify_token
    return uuid.UUID(verify_token(header['Authorization'].split()[1])['sub'])
