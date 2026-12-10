"""Real PostgreSQL: marketplace notifications queue and send email copies (fake SMTP, fictional users)."""
import uuid
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import select

from app.core import database
from app.core.config import settings
from app.main import app
from app.models import Notification, NotificationDelivery, NotificationPreference, User
from app.services import notifications
from app.services.communications import SmtpEmailProvider
from app.services.notification_email import send_due_emails
from _local_release_db import migrated_schema, run_local
from test_demand_marketplace_database import actors_and_payload, configure


class Outbox:
    def __init__(self):
        self.sent, self.failures = [], 0

    def install(self, monkeypatch):
        outbox = self

        async def send(sender, recipient, message):
            if outbox.failures:
                outbox.failures -= 1
                raise RuntimeError('simulated SMTP outage')
            outbox.sent.append((recipient, sender.subject, message))
            return 'accepted'
        monkeypatch.setattr(SmtpEmailProvider, 'send', send)
        return self


def email_on(monkeypatch):
    configure(monkeypatch)
    monkeypatch.setattr(settings, 'SMTP_HOST', 'smtp.invalid')
    monkeypatch.setattr(settings, 'EMAIL_FROM', 'noreply@example.test')
    monkeypatch.setattr(settings, 'PUBLIC_FRONTEND_URL', 'https://app.example.test')
    monkeypatch.setattr(settings, 'NOTIFICATION_EMAILS_ENABLED', True)


async def deliveries(factory):
    async with factory() as db:
        rows = await db.execute(select(NotificationDelivery, Notification.event_type, Notification.user_id)
                                .join(Notification, Notification.id == NotificationDelivery.notification_id))
        return rows.all()


def test_new_bid_emails_the_verified_customer_once_and_picked_owner_without_verified_email_gets_none(monkeypatch):
    async def scenario():
        async with migrated_schema() as (_, factory):
            monkeypatch.setattr(database, 'get_session_factory', lambda: factory)
            email_on(monkeypatch)
            outbox = Outbox().install(monkeypatch)
            headers, payload, bid, _ = await actors_and_payload(factory)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://localhost') as client:
                demand = await client.post('/api/v1/demands', headers=headers[0], json=payload)
                assert demand.status_code == 201, demand.text
                offered = await client.post(f"/api/v1/demands/{demand.json()['id']}/bids", headers=headers[2], json=bid)
                assert offered.status_code == 201, offered.text
                rows = await deliveries(factory)
                assert [(row[1], row[0].status, row[0].attempts) for row in rows] == [('bid.received', 'sent', 1)]
                async with factory() as db:
                    customer = await db.get(User, rows[0][2])
                assert rows[0][0].recipient == customer.email
                [(recipient, subject, message)] = outbox.sent
                assert recipient == customer.email and subject.startswith('TransivoX: New bid of ₹750')
                assert 'https://app.example.test' in message and 'PRIVATE' not in message
                # Picking the bid notifies the truck owner in-app; their email is unverified, so no email is queued.
                pick = {'quote_id': offered.json()['id'], 'expected_quote_version': 1, 'expected_request_revision': 1,
                        'idempotency_key': 'select-' + uuid.uuid4().hex, 'accepted_fee_policy_version': 'local-fee-v1', 'accept_terms': True}
                chosen = await client.post(f"/api/v1/demands/{demand.json()['id']}/select", headers=headers[0], json=pick)
                assert chosen.status_code == 201, chosen.text
                async with factory() as db:
                    picked = await db.scalar(select(Notification).where(Notification.event_type == 'bid.selected'))
                assert picked is not None
                assert [row[1] for row in await deliveries(factory)] == ['bid.received']
                assert len(outbox.sent) == 1
    run_local(scenario())


def test_failed_send_is_retried_later_and_replayed_event_queues_no_second_email(monkeypatch):
    async def scenario():
        async with migrated_schema() as (_, factory):
            email_on(monkeypatch)
            outbox = Outbox().install(monkeypatch)
            outbox.failures = 1
            actors, *_ = await actors_and_payload(factory)
            async with factory() as db:
                owner = (await db.scalars(select(User).where(User.email_verified.is_(False)).limit(1))).first()
                owner.email_verified = True
                for _ in range(2):  # a replayed event uses the same dedupe key
                    await notifications.notify(db, user_id=owner.id, event=notifications.EventType.BID_NOT_SELECTED,
                                               entity_type='transport_request', entity_id=uuid.uuid4(),
                                               context={'route': 'Delhi to Noida'}, dedupe_key='lost:demo')
                await db.commit()
            assert await send_due_emails(factory) == {'sent': 0, 'retrying': 1, 'failed': 0}
            [row] = await deliveries(factory)
            assert (row[0].status, row[0].attempts, row[0].last_error) == ('queued', 1, 'RuntimeError')
            assert row[0].next_attempt_at > datetime.now(UTC)
            assert await send_due_emails(factory) == {'sent': 0, 'retrying': 0, 'failed': 0}  # not due yet
            async with factory() as db:
                item = await db.get(NotificationDelivery, row[0].id)
                item.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
                await db.commit()
            assert await send_due_emails(factory) == {'sent': 1, 'retrying': 0, 'failed': 0}
            [(recipient, subject, _)] = outbox.sent
            assert recipient == owner.email and subject == 'TransivoX: The customer picked another bid on Delhi to Noida'
    run_local(scenario())


def test_email_preference_off_and_non_email_events_queue_nothing(monkeypatch):
    async def scenario():
        async with migrated_schema() as (_, factory):
            email_on(monkeypatch)
            await actors_and_payload(factory)
            async with factory() as db:
                user = (await db.scalars(select(User).where(User.email_verified.is_(True)).limit(1))).first()
                db.add(NotificationPreference(user_id=user.id, email=False))
                await db.flush()
                await notifications.notify(db, user_id=user.id, event=notifications.EventType.BID_RECEIVED,
                                           entity_type=None, entity_id=None, context={}, dedupe_key='muted')
                await db.delete(await db.get(NotificationPreference, user.id))
                await db.flush()
                await notifications.notify(db, user_id=user.id, event=notifications.EventType.BID_REVISED,
                                           entity_type=None, entity_id=None, context={}, dedupe_key='not-an-email-event')
                await db.commit()
            assert await deliveries(factory) == []
    run_local(scenario())


def test_new_load_alerts_every_active_truck_owner_and_emails_those_with_verified_email(monkeypatch):
    async def scenario():
        async with migrated_schema() as (_, factory):
            monkeypatch.setattr(database, 'get_session_factory', lambda: factory)
            email_on(monkeypatch)
            outbox = Outbox().install(monkeypatch)
            headers, payload, _, _ = await actors_and_payload(factory)
            async with factory() as db:
                from app.models import UserRole
                owner_ids = set(await db.scalars(select(UserRole.user_id).where(UserRole.role.in_(['provider', 'fleet_owner']))))
                owners = [await db.get(User, identity) for identity in owner_ids]
                owners[0].email_verified = True
                for other in owners[1:]:
                    other.email_verified = False
                await db.commit()
                verified_email = owners[0].email
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://localhost') as client:
                demand = await client.post('/api/v1/demands', headers=headers[0], json=payload)
                assert demand.status_code == 201, demand.text
            async with factory() as db:
                alerted = set(await db.scalars(select(Notification.user_id).where(Notification.event_type == 'demand.posted')))
            assert alerted == owner_ids and owner_ids
            assert [recipient for recipient, _, _ in outbox.sent] == [verified_email]
            assert outbox.sent[0][1] == 'TransivoX: New load posted: Delhi → Noida'
    run_local(scenario())
