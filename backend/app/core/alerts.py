"""Optional error alerts through Sentry.

Only an allowlist leaves the server: exception type, code location, route template, method, request ID, SQLSTATE,
environment and release. Exception text, request data, headers, local variables and user details are never sent.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from pathlib import Path
from typing import Any

import sentry_sdk

from app.core.config import settings

logger = logging.getLogger('transivox.alerts')
SENT_FIELDS = frozenset({'event_id', 'timestamp', 'level', 'platform', 'environment', 'release', 'exception', 'tags', 'sdk'})
REPEAT_SECONDS = 60
FLUSH_SECONDS = 2.0
_ROOT = Path(__file__).resolve().parents[2]
_started = False
_recent: dict[tuple[str, ...], float] = {}


def _allowlisted(event: Any, _hint: Any) -> Any:
    return {key: value for key, value in event.items() if key in SENT_FIELDS}


def start(**options: Any) -> bool:
    """Start alerts when SENTRY_DSN is set. A bad value is logged, never fatal."""
    global _started
    if not settings.SENTRY_DSN:
        return False
    try:
        sentry_sdk.init(
            dsn=settings.SENTRY_DSN, environment=settings.APP_ENV, release=settings.VERCEL_GIT_COMMIT_SHA or settings.BUILD_SHA,
            default_integrations=False, auto_enabling_integrations=False, auto_session_tracking=False, send_client_reports=False,
            max_breadcrumbs=0, server_name='', before_send=_allowlisted, **options)
        _started = True
    except Exception as exc:  # noqa: BLE001
        logger.error('Error alerts could not start: %s', type(exc).__name__)
        _started = False
    return _started


def _frames(exc: BaseException) -> list[dict[str, Any]]:
    frames = []
    trace = exc.__traceback__
    while trace is not None:
        code = trace.tb_frame.f_code
        path = Path(code.co_filename)
        ours = path.is_relative_to(_ROOT) and 'site-packages' not in path.parts
        name = path.relative_to(_ROOT).as_posix() if ours else '/'.join(path.parts[-3:])
        frames.append({'filename': name, 'function': code.co_name, 'lineno': trace.tb_lineno, 'in_app': ours})
        trace = trace.tb_next
    return frames[-50:]


async def report(exc: BaseException, *, request_id: str, method: str, route: str, sqlstate: str = '') -> None:
    """Send one alert per fault per minute from this process. Never raises."""
    if not _started:
        return
    try:
        frames = _frames(exc)
        place = f"{frames[-1]['filename']}:{frames[-1]['lineno']}" if frames else route
        now = time.monotonic()
        fault = (type(exc).__name__, place, route, sqlstate)
        if now - _recent.get(fault, float('-inf')) < REPEAT_SECONDS:
            return
        if len(_recent) > 500:
            _recent.clear()
        _recent[fault] = now
        sentry_sdk.capture_event({
            'level': 'error', 'platform': 'python',
            'exception': {'values': [{'type': type(exc).__name__, 'module': type(exc).__module__, 'stacktrace': {'frames': frames}}]},
            'tags': {'request_id': request_id, 'method': method, 'route': route,
                     **({'sqlstate': sqlstate} if re.fullmatch(r'[A-Z0-9]{5}', sqlstate) else {})},
        })
        # A serverless process may be frozen once it has replied, so send before replying.
        await asyncio.to_thread(sentry_sdk.flush, FLUSH_SECONDS)
    except Exception as problem:  # noqa: BLE001 - alerts must not change the API's behaviour
        logger.warning('Error alert not sent: %s', type(problem).__name__)
