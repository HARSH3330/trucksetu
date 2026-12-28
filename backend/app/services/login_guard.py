"""Password checks that give nothing away, and the pause after many failures on one account."""
from __future__ import annotations

from datetime import datetime, timedelta

from app.core.config import settings
from app.core.security import verify_password
from app.models import User

FAILED = ('Email or password is incorrect, or sign-in is paused after too many attempts. '
          'Wait 15 minutes or reset your password.')
WINDOW = timedelta(hours=1)
PAUSE = timedelta(minutes=15)
# A valid hash of a discarded random value, so an unknown email costs the same work as a known one.
_NOBODY = '$2b$12$x25QJtTycdFosMygWwTwMeUxoc6f6XeEb5c.kWfqVI0QSR5ibQ90a'


def password_matches(user: User | None, password: str) -> bool:
    matches = verify_password(password, user.password_hash if user else _NOBODY)
    return bool(user and matches)


def register_failure(user: User, now: datetime, *, second_step: bool) -> bool:
    """Count one wrong password. True at the moment the account reaches its limit.

    With two-step login on, a stranger guessing passwords must not be able to lock the administrator out,
    so the account is reported but not paused.
    """
    if user.login_failures_since is None or user.login_failures_since <= now - WINDOW:
        user.login_failures_since, user.failed_login_attempts = now, 0
    user.failed_login_attempts = (user.failed_login_attempts or 0) + 1
    if second_step:
        return user.failed_login_attempts == settings.LOGIN_ACCOUNT_FAILURE_LIMIT
    if user.failed_login_attempts < settings.LOGIN_ACCOUNT_FAILURE_LIMIT:
        return False
    user.failed_login_attempts, user.login_failures_since, user.locked_until = 0, None, now + PAUSE
    return True


def clear_failures(user: User) -> None:
    user.failed_login_attempts, user.login_failures_since, user.locked_until = 0, None, None
