"""Real PostgreSQL: marketplace notifications commit with their action, survive webhook replay once, and vanish with a
failed action. Fictional users and a simulated gateway only; nothing is sent anywhere."""
import uuid

import httpx
from sqlalchemy import func, select

from app.api.demands import get_connection_gateway
from app.core import database
from app.main import app
from app.models import Notification
from _local_release_db import migrated_schema, run_local
from test_demand_marketplace_database import LocalGateway, actors_and_payload, configure, event, prepare_selection


async def events_for(factory, event_type=None):
    async with factory() as db:
        query = select(Notification)
        if event_type:
            query = query.where(Notification.event_type == event_type)
        return list(await db.scalars(query))


def test_capture_replay_confirms_once_and_a_rejected_action_leaves_no_notification(monkeypatch):
    configure(monkeypatch)

    async def exercise():
        async with migrated_schema() as (_, factory):
            monkeypatch.setattr(database, 'get_session_factory', lambda: factory)
            headers, payload, bid, _ = await actors_and_payload(factory)
            app.dependency_overrides[get_connection_gateway] = LocalGateway
            try:
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://localhost') as client:
                    identity, _, selected, order = await prepare_selection(client, headers, payload, bid)
                    [received] = await events_for(factory, 'bid.received')
                    assert received.title.startswith('New bid of ₹750 on your load Delhi → Noida')
                    assert received.actor_id != received.user_id
                    [picked] = await events_for(factory, 'bid.selected')
                    assert picked.dedupe_key == f"bid.selected:{selected['id']}"

                    # The same signed capture delivered twice, and once more under a new event id.
                    event_id = 'local-event-' + uuid.uuid4().hex
                    assert (await event(client, order, 'valid', event_id)).status_code == 200
                    assert (await event(client, order, 'valid', event_id)).status_code == 200
                    assert (await event(client, order, 'valid')).status_code == 200
                    [confirmed] = await events_for(factory, 'connection.confirmed')
                    assert confirmed.user_id == picked.user_id and confirmed.dedupe_key == f"connection.confirmed:{selected['id']}"
                    assert 'pay_' not in confirmed.title + confirmed.body + str(confirmed.data)

                    # A rejected action (409: stale revision) stages nothing.
                    before = len(await events_for(factory))
                    stale = await client.post(f'/api/v1/demands/{identity}/bids', headers=headers[2], json={**bid, 'expected_request_revision': 99})
                    assert stale.status_code == 409
                    assert len(await events_for(factory)) == before
                    async with factory() as db:
                        assert await db.scalar(select(func.count(Notification.id)).where(Notification.dedupe_key.is_(None))) == 0
            finally:
                app.dependency_overrides.pop(get_connection_gateway, None)
    run_local(exercise())
