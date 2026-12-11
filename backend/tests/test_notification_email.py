from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app
from app.services import notification_email as mail


def test_retry_schedule_backs_off_then_gives_up():
    now = datetime(2026, 12, 10, tzinfo=UTC)
    assert [mail.retry_at(n, now) - now for n in range(1, 5)] == [
        timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=30), timedelta(hours=2)]
    assert mail.retry_at(mail.MAX_ATTEMPTS, now) is None


def test_email_is_off_without_smtp(monkeypatch):
    monkeypatch.setattr(settings, 'NOTIFICATION_EMAILS_ENABLED', True)
    monkeypatch.setattr(settings, 'SMTP_HOST', '')
    assert mail.email_enabled() is False


def test_email_text_links_to_app_only(monkeypatch):
    monkeypatch.setattr(settings, 'PUBLIC_FRONTEND_URL', 'https://app.example.test')
    text = mail.email_text('New bid', 'A truck owner has placed a bid.')
    assert text.startswith('A truck owner has placed a bid.') and 'https://app.example.test' in text


def test_sweep_endpoint_is_hidden_without_the_right_token(monkeypatch):
    monkeypatch.setattr('app.core.middleware._requests', __import__('collections').defaultdict(__import__('collections').deque))
    client = TestClient(app, base_url='http://localhost')
    path = '/api/v1/internal/notification-emails/send'
    monkeypatch.setattr(settings, 'NOTIFICATION_EMAIL_SWEEP_TOKEN', '')
    assert client.post(path, headers={'Authorization': 'Bearer anything'}).status_code == 404
    monkeypatch.setattr(settings, 'NOTIFICATION_EMAIL_SWEEP_TOKEN', 's' * 40)
    assert client.post(path, headers={'Authorization': 'Bearer wrong'}).status_code == 404
    assert client.post(path).status_code == 404
    accepted = client.post(path, headers={'Authorization': 'Bearer ' + 's' * 40})
    assert accepted.status_code == 200 and accepted.json() == {'sent': 0, 'retrying': 0, 'failed': 0}
