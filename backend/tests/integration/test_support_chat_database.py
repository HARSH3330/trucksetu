"""Real migrated PostgreSQL: the support chat journey from first message to a closed conversation.

Fictional users only; the admin email alert is replaced with a recorder, so nothing is sent anywhere.
"""
import uuid
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select

from app.api import support as support_api
from app.core import database
from app.core.config import settings
from app.core.security import create_access_token
from app.main import app
from app.models import AuditLog, Notification, SupportMessage, SupportThread, User, UserRole
from _local_release_db import migrated_schema, run_local


def bearer(user_id):
    return {'Authorization': 'Bearer ' + create_access_token({'sub': str(user_id), 'sv': 0})}


async def new_user(factory, role, mobile=None):
    async with factory() as db:
        user = User(full_name=f'Fictional {role}', email=f'support-{uuid.uuid4().hex[:10]}@example.com', mobile=mobile,
                    password_hash='unused', email_verified=True, roles=[UserRole(role=role)])
        db.add(user)
        await db.commit()
        return user.id


class Clock:
    """Monday 7 Dec 2026, noon IST, moving forward one second per reading."""

    def __init__(self):
        self.value = datetime(2026, 12, 7, 12, tzinfo=ZoneInfo('Asia/Kolkata')).astimezone(UTC)

    def __call__(self):
        self.value += timedelta(seconds=1)
        return self.value


def test_support_chat_journey_create_reply_unread_resolve_reopen_close(monkeypatch):
    clock = Clock()
    alerts = []

    async def record_alert(public_id, topic):
        alerts.append((public_id, topic))

    monkeypatch.setattr(settings, 'SUPPORT_CHAT_ENABLED', True)
    monkeypatch.setattr(support_api, '_now', clock)
    monkeypatch.setattr(support_api, 'send_admin_alert', record_alert)

    async def exercise():
        async with migrated_schema() as (_, factory):
            monkeypatch.setattr(database, 'get_session_factory', lambda: factory)
            customer = await new_user(factory, 'customer', '+919876543210')
            stranger = await new_user(factory, 'customer')
            admin = await new_user(factory, 'admin')
            owner = await new_user(factory, 'superadmin')
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://localhost') as c:
                created = await c.post('/api/v1/support/threads', headers=bearer(customer),
                                       json={'topic': 'payment', 'message': 'My refund has not arrived'})
                assert created.status_code == 201, created.text
                thread = created.json()['thread']
                assert thread['status'] == 'open' and thread['public_id'].startswith('SUP-') and thread['unread'] is False
                assert [m['sender_role'] for m in created.json()['messages']] == ['user']

                # Same topic, no booking, still active: appended to the same thread.
                again = await c.post('/api/v1/support/threads', headers=bearer(customer),
                                     json={'topic': 'payment', 'message': 'Order reference is on my booking page'})
                assert again.status_code == 200 and again.json()['thread']['id'] == thread['id']
                assert len(again.json()['messages']) == 2

                # Unknown booking and other people's threads look missing.
                missing = await c.post('/api/v1/support/threads', headers=bearer(customer),
                                       json={'topic': 'booking', 'booking_id': str(uuid.uuid4()), 'message': 'Where is my truck?'})
                assert missing.status_code == 404 and missing.json()['detail'] == 'Booking not found'
                assert (await c.get(f"/api/v1/support/threads/{thread['id']}/messages", headers=bearer(stranger))).status_code == 404
                assert (await c.post(f"/api/v1/support/threads/{thread['id']}/messages", headers=bearer(stranger),
                                     json={'body': 'hello'})).status_code == 404
                assert (await c.get('/api/v1/support/threads', headers=bearer(stranger))).json() == {'items': []}
                assert (await c.get('/api/v1/admin/support/threads', headers=bearer(customer))).status_code == 403

                # Admin inbox: unread, masked phone, no email.
                inbox = (await c.get('/api/v1/admin/support/threads', headers=bearer(admin))).json()
                assert inbox['total'] == 1 and inbox['page'] == 1 and inbox['page_size'] == 25
                [row] = inbox['items']
                assert row['public_id'] == thread['public_id'] and row['unread'] is True
                assert row['user']['masked_phone'] == '••••3210' and row['user']['roles'] == ['customer']
                assert row['last_message_preview'] == 'Order reference is on my booking page'
                assert '9876543210' not in str(inbox) and '@example.com' not in str(inbox)
                found = (await c.get('/api/v1/admin/support/threads', headers=bearer(admin), params={'q': thread['public_id'][-4:].lower()})).json()
                assert found['total'] == 1
                assert (await c.get('/api/v1/admin/support/threads', headers=bearer(admin), params={'status': 'resolved'})).json()['total'] == 0

                detail = (await c.get(f"/api/v1/admin/support/threads/{thread['id']}", headers=bearer(admin))).json()
                assert detail['booking'] is None and len(detail['items']) == 2 and detail['thread']['unread'] is False
                assert (await c.get('/api/v1/admin/support/threads', headers=bearer(admin), params={'unread_only': 'true'})).json()['total'] == 0

                replied = await c.post(f"/api/v1/admin/support/threads/{thread['id']}/messages", headers=bearer(admin),
                                       json={'body': 'We are checking with the bank'})
                assert replied.status_code == 201 and replied.json()['thread']['status'] == 'awaiting_user'
                assert replied.json()['message']['sender_role'] == 'admin'

                # The customer sees one unread thread until they open it.
                assert (await c.get('/api/v1/support/unread-count', headers=bearer(customer))).json() == {'unread_count': 1}
                listed = (await c.get('/api/v1/support/threads', headers=bearer(customer))).json()['items']
                assert listed[0]['unread'] is True and listed[0]['status'] == 'awaiting_user'
                opened = (await c.get(f"/api/v1/support/threads/{thread['id']}/messages", headers=bearer(customer))).json()
                assert [m['sender_role'] for m in opened['items']] == ['user', 'user', 'admin'] and opened['thread']['unread'] is False
                assert 'sender_id' not in str(opened)
                assert (await c.get('/api/v1/support/unread-count', headers=bearer(customer))).json() == {'unread_count': 0}
                newer = (await c.get(f"/api/v1/support/threads/{thread['id']}/messages", headers=bearer(customer),
                                     params={'after': opened['items'][1]['created_at']})).json()
                assert [m['body'] for m in newer['items']] == ['We are checking with the bank']

                # Resolve, then the customer reopens within 7 days.
                resolved = await c.post(f"/api/v1/admin/support/threads/{thread['id']}/status", headers=bearer(admin),
                                        json={'status': 'resolved'})
                assert resolved.status_code == 200 and resolved.json()['thread']['status'] == 'resolved'
                same = await c.post(f"/api/v1/admin/support/threads/{thread['id']}/status", headers=bearer(admin), json={'status': 'resolved'})
                assert same.status_code == 409
                reopened = await c.post(f"/api/v1/support/threads/{thread['id']}/messages", headers=bearer(customer),
                                        json={'body': 'Still not received'})
                assert reopened.status_code == 201 and reopened.json()['thread']['status'] == 'open'

                # Closed is final for the user; the admin cannot reply either.
                no_reason = await c.post(f"/api/v1/admin/support/threads/{thread['id']}/status", headers=bearer(admin), json={'status': 'closed'})
                assert no_reason.status_code == 422
                closed = await c.post(f"/api/v1/admin/support/threads/{thread['id']}/status", headers=bearer(owner),
                                      json={'status': 'closed', 'reason': 'Refund confirmed by bank'})
                assert closed.status_code == 200 and closed.json()['thread']['status'] == 'closed'
                blocked = await c.post(f"/api/v1/support/threads/{thread['id']}/messages", headers=bearer(customer), json={'body': 'Hello?'})
                assert blocked.status_code == 409 and blocked.json()['detail'] == 'This conversation is closed. Please start a new one.'
                assert (await c.post(f"/api/v1/admin/support/threads/{thread['id']}/messages", headers=bearer(admin),
                                     json={'body': 'Hi'})).status_code == 409
                fresh = await c.post('/api/v1/support/threads', headers=bearer(customer), json={'topic': 'payment', 'message': 'New issue'})
                assert fresh.status_code == 201 and fresh.json()['thread']['id'] != thread['id']

            async with factory() as db:
                thread_id = uuid.UUID(thread['id'])
                audits = list(await db.scalars(select(AuditLog).where(AuditLog.entity_id == thread_id).order_by(AuditLog.created_at)))
                actions = [a.action for a in audits]
                assert actions.count('support.thread_created') == 1 and 'support.thread_reopened' in actions
                assert actions.count('support.admin_replied') == 1 and actions.count('support.status_changed') == 2
                assert not any('bank' in str(a.before) + str(a.after) and a.action != 'support.status_changed' for a in audits)
                assert not any('refund has not' in str(a.before) + str(a.after) for a in audits)
                closing = [a for a in audits if a.action == 'support.status_changed' and a.after['status'] == 'closed']
                assert closing[0].after['reason'] == 'Refund confirmed by bank' and closing[0].before == {'status': 'open'}

                notes = list(await db.scalars(select(Notification).where(Notification.entity_id == thread_id)))
                to_admins = [n for n in notes if n.event_type == 'support.user_message']
                # Three user messages on this thread, each told to both active admins exactly once.
                assert len(to_admins) == 6 and {n.user_id for n in to_admins} == {admin, owner}
                assert all(n.dedupe_key == f'support.user_message:{n.dedupe_key.split(":")[1]}:{n.user_id}' for n in to_admins)
                assert all(n.data == {'link_view': 'admin-support', 'reference': thread['public_id']} for n in to_admins)
                [reply] = [n for n in notes if n.event_type == 'support.reply']
                assert reply.user_id == customer and reply.title == 'TransivoX Support replied' and reply.data['link_view'] == 'support'
                [resolved_note] = [n for n in notes if n.event_type == 'support.resolved']
                assert resolved_note.user_id == customer
                assert not any('bank' in n.title + n.body or 'refund has not' in n.body for n in notes)

                stored = await db.get(SupportThread, thread_id)
                assert stored.status == 'closed' and stored.priority == 'normal'
                bodies = list(await db.scalars(select(SupportMessage.body).where(SupportMessage.thread_id == thread_id)))
                assert len(bodies) == 4

            # Alerts: created, reply to awaiting_user (none: thread was open), reopened, and the fresh thread.
            assert [topic for _, topic in alerts] == ['payment', 'payment', 'payment']
            assert alerts[0][0] == thread['public_id'] and alerts[1][0] == thread['public_id']
    run_local(exercise())


def test_admin_preview_shows_the_users_words_not_the_offline_notice(monkeypatch):
    clock = Clock()
    clock.value = datetime(2026, 12, 7, 22, tzinfo=ZoneInfo('Asia/Kolkata')).astimezone(UTC)  # Monday 10pm IST: offline

    async def no_alert(public_id, topic):
        return None

    monkeypatch.setattr(settings, 'SUPPORT_CHAT_ENABLED', True)
    monkeypatch.setattr(support_api, '_now', clock)
    monkeypatch.setattr(support_api, 'send_admin_alert', no_alert)

    async def exercise():
        async with migrated_schema() as (_, factory):
            monkeypatch.setattr(database, 'get_session_factory', lambda: factory)
            customer = await new_user(factory, 'customer')
            admin = await new_user(factory, 'admin')
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://localhost') as c:
                created = await c.post('/api/v1/support/threads', headers=bearer(customer),
                                       json={'topic': 'account', 'message': 'I cannot change my phone number'})
                assert created.status_code == 201, created.text
                assert [m['sender_role'] for m in created.json()['messages']] == ['user', 'system']
                [row] = (await c.get('/api/v1/admin/support/threads', headers=bearer(admin))).json()['items']
                assert row['last_message_preview'] == 'I cannot change my phone number'
                detail = (await c.get(f"/api/v1/admin/support/threads/{row['id']}", headers=bearer(admin))).json()
                assert detail['thread']['last_message_preview'] == 'I cannot change my phone number'

    run_local(exercise())
