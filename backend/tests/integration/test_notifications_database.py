"""Isolated migrated PostgreSQL: notification de-duplication, transactional rollback and per-user API isolation.
Fictional users only; no messages are sent anywhere."""
import uuid
from decimal import Decimal

import httpx
from sqlalchemy import func, select

from app.core import database
from app.core.security import create_access_token
from app.main import app
from app.models import Notification, User, UserRole
from app.services.notifications import EventType, notify
from _local_release_db import migrated_schema, run_local


def bearer(user_id):
    return {'Authorization': 'Bearer ' + create_access_token({'sub': str(user_id), 'sv': 0})}


async def new_user(factory, role='customer'):
    async with factory() as db:
        user = User(full_name='Fictional notification user', email=f'notify-{uuid.uuid4().hex[:10]}@example.com',
                    password_hash='unused', email_verified=True, roles=[UserRole(role=role)])
        db.add(user)
        await db.commit()
        return user.id


async def count_for(factory, user_id):
    async with factory() as db:
        return await db.scalar(select(func.count(Notification.id)).where(Notification.user_id == user_id))


async def stage(db, user_id, key, actor=None):
    await notify(db, user_id=user_id, event=EventType.BID_RECEIVED, entity_type='transport_request', entity_id=uuid.uuid4(),
                 context={'route': 'Delhi → Jaipur', 'amount': Decimal('18500')}, dedupe_key=key, actor_id=actor)


def test_on_conflict_dedupe_and_rollback_leave_exactly_the_committed_notifications():
    async def exercise():
        async with migrated_schema() as (_, factory):
            customer, provider = await new_user(factory), await new_user(factory, 'provider')
            key = f'bid.received:{uuid.uuid4()}:v1'
            async with factory() as db:
                await stage(db, customer, key, provider)
                await stage(db, customer, key, provider)  # same transaction, same key
                await db.commit()
            async with factory() as db:  # replay in a later transaction
                await stage(db, customer, key, provider)
                await db.commit()
            assert await count_for(factory, customer) == 1
            async with factory() as db:
                stored = await db.scalar(select(Notification).where(Notification.dedupe_key == key))
                assert stored.title == 'New bid of ₹18,500 on your load Delhi → Jaipur'
                assert stored.actor_id == provider and stored.data['link_view'] == 'requirements'
            # The business action fails after staging: nothing is left behind.
            async with factory() as db:
                await stage(db, customer, f'bid.received:{uuid.uuid4()}:v1', provider)
                await db.rollback()
            assert await count_for(factory, customer) == 1
            # The actor is never told about their own action.
            async with factory() as db:
                await stage(db, provider, f'bid.received:{uuid.uuid4()}:v1', provider)
                await db.commit()
            assert await count_for(factory, provider) == 0
    run_local(exercise())


def test_notification_api_is_isolated_per_user(monkeypatch):
    async def exercise():
        async with migrated_schema() as (_, factory):
            monkeypatch.setattr(database, 'get_session_factory', lambda: factory)
            first, second = await new_user(factory), await new_user(factory)
            async with factory() as db:
                for index in range(3):
                    await stage(db, first, f'bid.received:first:{index}')
                await stage(db, second, 'bid.received:second:0')
                await db.commit()
            async with factory() as db:
                second_item = await db.scalar(select(Notification.id).where(Notification.user_id == second))
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://localhost') as c:
                listed = (await c.get('/api/v1/notifications', headers=bearer(first))).json()
                assert listed['unread_count'] == 3 and len(listed['items']) == 3
                assert all(item['link_view'] == 'requirements' and item['entity_type'] == 'transport_request' for item in listed['items'])
                counted = (await c.get('/api/v1/notifications/unread-count', headers=bearer(first))).json()
                assert counted['unread_count'] == 3 and counted['latest_at']
                # Another user's notification looks missing.
                assert (await c.post(f'/api/v1/notifications/{second_item}/read', headers=bearer(first))).status_code == 404
                assert (await c.post('/api/v1/notifications/read-all', headers=bearer(first))).json() == {'updated': 3}
                assert (await c.post('/api/v1/notifications/read-all', headers=bearer(first))).json() == {'updated': 0}
                assert (await c.get('/api/v1/notifications/unread-count', headers=bearer(first))).json() == {'unread_count': 0, 'latest_at': None}
                assert (await c.get('/api/v1/notifications/unread-count', headers=bearer(second))).json()['unread_count'] == 1
    run_local(exercise())
