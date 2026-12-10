from __future__ import annotations

import hashlib
import hmac
from abc import ABC, abstractmethod
from decimal import Decimal

import httpx

from app.core.config import settings


class PaymentGateway(ABC):
    @abstractmethod
    async def create_order(self, amount: Decimal, currency: str, receipt: str) -> dict[str, str | int]: ...


class GatewayError(RuntimeError):
    """Razorpay refused or could not be reached. Carries only Razorpay's own non-secret error fields."""

    def __init__(self, message: str, *, status_code: int | None = None, code: str | None = None, description: str | None = None):
        super().__init__(message)
        self.status_code, self.code, self.description = status_code, code, description

    def details(self) -> dict[str, object]:
        return {'status_code': self.status_code, 'code': self.code, 'description': self.description}


def razorpay_key_mode(key_id: str | None = None) -> str:
    """'live', 'test', 'missing' or 'unrecognised' from the key ID prefix. Never returns the key itself."""
    key = (settings.RAZORPAY_KEY_ID if key_id is None else key_id).strip()
    if not key:
        return 'missing'
    if key.startswith('rzp_live_'):
        return 'live'
    if key.startswith('rzp_test_'):
        return 'test'
    return 'unrecognised'


def _clean(value: object, limit: int = 300) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.replace(settings.RAZORPAY_KEY_SECRET, '[secret]') if settings.RAZORPAY_KEY_SECRET else value
    return text[:limit]


def gateway_error_from_response(response: httpx.Response) -> GatewayError:
    code = description = None
    try:
        body = response.json()
        error = body.get('error') if isinstance(body, dict) else None
        if isinstance(error, dict):
            code, description = _clean(error.get('code'), 80), _clean(error.get('description'))
    except ValueError:
        pass
    return GatewayError(f'Razorpay answered HTTP {response.status_code}', status_code=response.status_code, code=code, description=description)


def verify_checkout_signature(order_id: str, payment_id: str, signature: str) -> bool:
    """Signature Razorpay Checkout hands the browser: HMAC-SHA256(order_id|payment_id) with the key secret."""
    if not settings.RAZORPAY_KEY_SECRET or not all(isinstance(v, str) and v for v in (order_id, payment_id, signature)):
        return False
    expected = hmac.new(settings.RAZORPAY_KEY_SECRET.encode(), f'{order_id}|{payment_id}'.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


class RazorpayGateway(PaymentGateway):
    async def _live(self, method: str, path: str, **kwargs) -> dict:
        if not settings.RAZORPAY_KEY_ID or not settings.RAZORPAY_KEY_SECRET:
            raise GatewayError("Razorpay credentials are not configured", code='CREDENTIALS_MISSING')
        try:
            async with httpx.AsyncClient(timeout=15, follow_redirects=False) as client:
                response = await client.request(method, "https://api.razorpay.com/v1" + path,
                                                auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET), **kwargs)
        except httpx.HTTPError as exc:
            raise GatewayError("Payment gateway is temporarily unavailable", code='NETWORK', description=type(exc).__name__) from exc
        if response.status_code >= 400:
            raise gateway_error_from_response(response)
        try:
            result = response.json()
        except ValueError as exc:
            raise GatewayError("Payment gateway returned an unreadable answer", status_code=response.status_code) from exc
        if not isinstance(result, dict):
            raise GatewayError("Payment gateway returned an unexpected answer", status_code=response.status_code)
        return result

    async def create_order(self, amount: Decimal, currency: str, receipt: str) -> dict[str, str | int]:
        return await self._live('POST', '/orders', json={"amount": int(amount * 100), "currency": currency, "receipt": receipt})

    async def orders_for_receipt(self, receipt: str) -> list[dict]:
        result = await self._live('GET', '/orders', params={'receipt': receipt, 'count': 10})
        items = result.get('items')
        return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []

    async def fetch_payment(self, payment_id: str) -> dict:
        SandboxRazorpayGateway._identifier(payment_id, 'pay_')
        return await self._live('GET', '/payments/' + payment_id)

    async def capture_payment(self, payment_id: str, amount: Decimal, currency: str) -> dict:
        SandboxRazorpayGateway._identifier(payment_id, 'pay_')
        return await self._live('POST', '/payments/' + payment_id + '/capture', json={'amount': int(amount * 100), 'currency': currency})

    async def health(self) -> dict[str, object]:
        """Read-only probe of the configured keys: lists at most one order."""
        await self._live('GET', '/orders', params={'count': 1})
        return {'orders_api': 'ok'}


def verify_razorpay_signature(body: bytes, signature: str) -> bool:
    if (not settings.RAZORPAY_WEBHOOK_SECRET or not isinstance(signature,str)
        or len(signature)!=64 or any(char not in "0123456789abcdef" for char in signature)):
        return False
    expected = hmac.new(settings.RAZORPAY_WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def validate_captured_payment(entity: dict[str, object], expected_amount: Decimal, expected_currency: str) -> str | None:
    if entity.get("status") != "captured":
        return "payment_not_captured"
    if not isinstance(entity.get("id"), str) or not entity.get("id"):
        return "missing_payment_id"
    try:
        amount = int(entity.get("amount", -1))
    except (TypeError, ValueError):
        return "invalid_amount"
    if amount != int(expected_amount * 100):
        return "amount_mismatch"
    if entity.get("currency") != expected_currency:
        return "currency_mismatch"
    return None


class RefundGatewayError(RuntimeError):
    """Sanitized upstream failure. Never proves a POST did not reach Razorpay."""


def require_razorpay_sandbox() -> None:
    from urllib.parse import urlparse, unquote
    parsed = urlparse(settings.DATABASE_URL.replace('postgresql+psycopg://', 'postgresql://', 1))
    if not (
        settings.APP_ENV == 'test' and settings.ENABLE_RAZORPAY_SANDBOX
        and settings.RAZORPAY_KEY_ID.startswith('rzp_test_') and settings.RAZORPAY_KEY_SECRET
        and parsed.scheme == 'postgresql' and parsed.hostname == '127.0.0.1'
        and parsed.port == 55432 and parsed.username == 'transivox_e2e_user'
        and unquote(parsed.path) == '/transivox_e2e' and not parsed.query and not parsed.fragment
    ):
        raise RuntimeError('Sandbox requires explicit Test Mode credentials and the dedicated local database')


class SandboxRazorpayGateway(RazorpayGateway):
    """Real API adapter, intentionally unusable with live keys or production DB."""
    def __init__(self, client: httpx.AsyncClient | None = None):
        self.client = client

    async def _request(self, method, path, **kwargs):
        require_razorpay_sandbox()
        try:
            if self.client is None:
                async with httpx.AsyncClient(timeout=15, follow_redirects=False) as client:
                    response = await client.request(method, 'https://api.razorpay.com/v1' + path,
                        auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET), **kwargs)
            else:
                response = await self.client.request(method, 'https://api.razorpay.com/v1' + path,
                    auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET), **kwargs)
            response.raise_for_status()
            result = response.json()
            if not isinstance(result, dict):
                raise ValueError()
            return result
        except (httpx.HTTPError, ValueError) as exc:
            raise RefundGatewayError('Sandbox gateway response unavailable; reconcile before retry') from exc

    async def create_order(self, amount, currency, receipt):
        return await self._request('POST', '/orders', json={'amount':int(amount * 100),'currency':currency,'receipt':receipt})

    async def fetch_payment(self, payment_id):
        self._identifier(payment_id, 'pay_')
        return await self._request('GET', '/payments/' + payment_id)

    async def capture_payment(self, payment_id, amount, currency):
        self._identifier(payment_id, 'pay_')
        return await self._request('POST', '/payments/' + payment_id + '/capture', json={'amount': int(amount * 100), 'currency': currency})

    async def orders_for_receipt(self, receipt):
        result = await self._request('GET', '/orders', params={'receipt': receipt, 'count': 10})
        items = result.get('items')
        return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []

    async def list_refunds(self, payment_id):
        self._identifier(payment_id, 'pay_')
        return await self._request('GET', '/payments/' + payment_id + '/refunds', params={'count':100})

    async def fetch_refund(self, payment_id, refund_id):
        self._identifier(payment_id, 'pay_'); self._identifier(refund_id, 'rfnd_')
        return await self._request('GET', '/payments/' + payment_id + '/refunds/' + refund_id)

    async def create_refund(self, payment_id, payload, key):
        import re
        self._identifier(payment_id, 'pay_')
        if not re.fullmatch(r'[A-Za-z0-9_-]{10,100}',key):
            raise ValueError('Invalid refund idempotency key')
        return await self._request('POST', '/payments/' + payment_id + '/refund',
            json=payload, headers={'X-Refund-Idempotency':key})

    @staticmethod
    def _identifier(value, prefix):
        import re
        if not isinstance(value,str) or not re.fullmatch(prefix + r'[A-Za-z0-9_]{1,90}',value):
            raise ValueError('Invalid gateway identifier')
