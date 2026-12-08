"""Free connections: welcome credits, referral rewards and the rules shared with credit-waived (₹0) connections.

Owner decisions of 22 November 2026: one welcome credit when a customer's PAN is approved (one per account and per
phone number), credits expire after 90 days, both people get one credit when a referred customer reveals the contact
of their first connection paid with money, customers only may refer, and at most 5 rewards per referrer per month.
Switches: ENABLE_WELCOME_CREDIT (welcome) and ENABLE_PROMOTIONS (referrals); both off by default.
"""
import secrets
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.database import acquire_idempotency_lock
from app.models import AuditLog, ConnectionFeeCredit, Referral, ReferralCode, User

CREDIT_LIFETIME = timedelta(days=90)
MONTHLY_REFERRAL_LIMIT = 5
INDIA = ZoneInfo('Asia/Kolkata')
CODE_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'  # no 0/O or 1/I to misread


def settled(item) -> bool:
    """A connection the customer may use: paid with money (captured) or waived with a credit."""
    return item.status == 'paid' and item.payment_status in {'captured', 'waived'}


def mobile_variants(value: str | None) -> set[str]:
    if not value:
        return set()
    digits = value.lstrip('+')
    variants = {value, digits}
    if digits.startswith('91') and len(digits) == 12:
        variants |= {digits[2:], '+' + digits}
    if len(digits) == 10:
        variants |= {'91' + digits, '+91' + digits}
    return variants


def _audit(db, actor, action, entity_type, identity, details):
    db.add(AuditLog(actor_id=actor, action=action, entity_type=entity_type, entity_id=identity, after=details))


async def issue_welcome_credit(db, user: User | None, actor_id) -> ConnectionFeeCredit | None:
    """One welcome credit per account and per phone number; None when the customer already had one."""
    if user is None:
        return None
    await acquire_idempotency_lock(db, f'welcome-credit:{user.id}')
    for number in sorted(mobile_variants(user.mobile)):
        await acquire_idempotency_lock(db, f'welcome-credit-phone:{number}')
    if await db.scalar(select(ConnectionFeeCredit.id).where(ConnectionFeeCredit.customer_id == user.id, ConnectionFeeCredit.source_kind == 'welcome')):
        return None
    variants = mobile_variants(user.mobile)
    if variants:
        same_phone = select(User.id).where(User.id != user.id, User.mobile.in_(variants))
        if await db.scalar(select(ConnectionFeeCredit.id).where(ConnectionFeeCredit.source_kind == 'welcome', ConnectionFeeCredit.customer_id.in_(same_phone)).limit(1)):
            _audit(db, actor_id, 'credit.welcome_skipped_same_phone', 'user', user.id, {'reason': 'phone number already received a welcome credit'})
            return None
    expires = datetime.now(UTC) + CREDIT_LIFETIME
    credit = ConnectionFeeCredit(customer_id=user.id, source_kind='welcome', issued_by=actor_id, expires_at=expires,
                                 reason='Welcome: one free connection after PAN approval')
    db.add(credit)
    await db.flush()
    _audit(db, actor_id, 'credit.welcome_issued', 'connection_fee_credit', credit.id, {'customer_id': str(user.id), 'expires_at': expires.isoformat()})
    return credit


async def referral_code_for(db, user: User) -> str:
    await acquire_idempotency_lock(db, f'referral-code:{user.id}')
    existing = await db.get(ReferralCode, user.id)
    if existing:
        return existing.code
    for _ in range(10):
        code = ''.join(secrets.choice(CODE_ALPHABET) for _ in range(8))
        if not await db.scalar(select(ReferralCode.user_id).where(ReferralCode.code == code)):
            db.add(ReferralCode(user_id=user.id, code=code))
            await db.flush()
            return code
    raise RuntimeError('Could not create a unique referral code')


def month_start(now: datetime) -> datetime:
    local = now.astimezone(INDIA)
    return local.replace(day=1, hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)


async def rewards_this_month(db, referrer_id, now: datetime) -> int:
    return int(await db.scalar(select(func.count(Referral.id)).where(
        Referral.referrer_id == referrer_id, Referral.status == 'rewarded', Referral.rewarded_at >= month_start(now))) or 0)


async def record_referral(db, new_user: User, code: str | None) -> Referral | None:
    """Called at sign-up. Never blocks sign-up: an unknown, self or same-phone code is simply ignored."""
    if not settings.ENABLE_PROMOTIONS or not code:
        return None
    if 'customer' not in {role.role for role in new_user.roles}:
        return None
    normalized = code.strip().upper()[:16]
    owner = await db.scalar(select(ReferralCode).where(ReferralCode.code == normalized))
    if not owner or owner.user_id == new_user.id:
        return None
    referrer = await db.scalar(select(User).options(selectinload(User.roles)).where(User.id == owner.user_id))
    if not referrer or referrer.status != 'active' or 'customer' not in {role.role for role in referrer.roles}:
        return None
    if mobile_variants(referrer.mobile) & mobile_variants(new_user.mobile):
        _audit(db, new_user.id, 'referral.rejected_same_phone', 'user', new_user.id, {'referrer_id': str(referrer.id)})
        return None
    referral = Referral(referrer_id=referrer.id, referred_id=new_user.id, code=normalized, status='pending')
    db.add(referral)
    await db.flush()
    _audit(db, new_user.id, 'referral.recorded', 'referral', referral.id, {'referrer_id': str(referrer.id)})
    return referral


async def reward_referral(db, referred_id, now: datetime) -> Referral | None:
    """Both people get one credit when the referred customer reveals their first money-paid connection."""
    if not settings.ENABLE_PROMOTIONS:
        return None
    referral = await db.scalar(select(Referral).where(Referral.referred_id == referred_id, Referral.status == 'pending').with_for_update())
    if not referral:
        return None
    await acquire_idempotency_lock(db, f'referral-reward:{referral.referrer_id}')
    if await rewards_this_month(db, referral.referrer_id, now) >= MONTHLY_REFERRAL_LIMIT:
        referral.status = 'limit_reached'
        _audit(db, None, 'referral.limit_reached', 'referral', referral.id, {'referrer_id': str(referral.referrer_id), 'monthly_limit': MONTHLY_REFERRAL_LIMIT})
        return referral
    expires = now + CREDIT_LIFETIME
    for person in (referral.referrer_id, referral.referred_id):
        db.add(ConnectionFeeCredit(customer_id=person, source_kind='referral', source_referral_id=referral.id, issued_by=None,
                                   expires_at=expires, reason='Referral reward: one free connection'))
    referral.status, referral.rewarded_at = 'rewarded', now
    await db.flush()
    _audit(db, None, 'referral.rewarded', 'referral', referral.id, {'referrer_id': str(referral.referrer_id), 'referred_id': str(referred_id), 'expires_at': expires.isoformat()})
    return referral
