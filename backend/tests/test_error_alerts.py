"""Error alerts say what broke and where, and never carry private data."""
import json

import pytest
import sentry_sdk
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app import main
from app.core import alerts
from app.core.config import settings
from app.core.middleware import OperationsMiddleware

PRIVATE = ['FICTIONAL-PASSWORD-1', 'person@example.com', '+919800000000', 'postgresql://user:pw@host/db', 'fictional-query', 'fictional-cookie', 'fictional-bearer']


@pytest.fixture
def sent(monkeypatch):
    events = []
    monkeypatch.setattr(settings, 'SENTRY_DSN', 'https://public@alerts.invalid/1')
    monkeypatch.setattr(alerts, '_recent', {})

    class Capture(sentry_sdk.Transport):
        def capture_envelope(self, envelope):
            events.append(envelope.serialize().decode())
    assert alerts.start(transport=Capture) is True
    yield events
    sentry_sdk.get_client().close()
    sentry_sdk.get_global_scope().set_client(None)
    monkeypatch.setattr(alerts, '_started', False)


def broken_app():
    app = FastAPI()
    app.add_middleware(OperationsMiddleware)

    @app.post('/things/{identity}')
    async def fail(identity: str):
        secret = PRIVATE[0]
        raise RuntimeError(f'{secret} {PRIVATE[1]} {PRIVATE[2]} {PRIVATE[3]}')
    return app


def call(app):
    with TestClient(app, base_url='http://localhost') as client:
        return client.post('/things/person@example.com?token=fictional-query', json={'password': PRIVATE[0]},
                           headers={'Authorization': 'Bearer fictional-bearer', 'Cookie': 'a=fictional-cookie'})


def test_crash_reports_type_place_and_request_id_only(sent):
    response = call(broken_app())
    assert response.status_code == 500 and len(sent) == 1
    for value in PRIVATE:
        assert value not in sent[0]
    event = json.loads(sent[0].splitlines()[2])
    assert event['exception']['values'][0]['type'] == 'RuntimeError'
    assert event['tags']['request_id'] == response.json()['request_id']
    assert event['tags']['route'] == '/things/{identity}'
    assert any(frame['function'] == 'fail' and frame['lineno'] for frame in event['exception']['values'][0]['stacktrace']['frames'])
    assert set(event) <= alerts.SENT_FIELDS and 'vars' not in sent[0]


def test_repeats_of_one_fault_send_one_alert(sent):
    app = broken_app()
    for _ in range(4):
        assert call(app).status_code == 500
    assert len(sent) == 1


@pytest.mark.asyncio
async def test_database_outage_is_reported_without_sql(sent):
    from types import SimpleNamespace
    request = SimpleNamespace(state=SimpleNamespace(request_id='r-1'), method='GET', scope={}, url=SimpleNamespace(path='/x'))
    failure = OperationalError('SELECT ' + PRIVATE[0], {'email': PRIVATE[1]}, Exception(PRIVATE[3]))
    response = await main.database_availability_error(request, failure)
    assert response.status_code == 503 and len(sent) == 1
    assert not any(value in sent[0] for value in PRIVATE) and 'OperationalError' in sent[0]


def test_a_broken_alert_service_does_not_change_the_response(sent, monkeypatch):
    def explode(*_, **__):
        raise RuntimeError('alert service down')
    monkeypatch.setattr(sentry_sdk, 'capture_event', explode)
    assert call(broken_app()).status_code == 500


@pytest.mark.parametrize('dsn', ['', 'not a dsn'])
def test_missing_or_invalid_setting_leaves_alerts_off(monkeypatch, dsn):
    monkeypatch.setattr(settings, 'SENTRY_DSN', dsn)
    monkeypatch.setattr(alerts, '_started', False)
    assert alerts.start() is False
    assert call(broken_app()).status_code == 500
