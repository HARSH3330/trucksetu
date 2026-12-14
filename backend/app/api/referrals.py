"""Invite links for customers (owner decision 2026-11-22). Behind ENABLE_PROMOTIONS; rewards are free connections, never cash."""
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Response

from app.api.auth import require_roles
from app.core.config import settings
from app.core.database import get_db
from app.core.routing import AuthenticationFirstRoute
from app.services.free_connections import MONTHLY_REFERRAL_LIMIT, credit_use_status, referral_code_for, referral_counts

router = APIRouter(prefix='/api/v1', tags=['referrals'], route_class=AuthenticationFirstRoute)


@router.get('/referrals/mine')
async def my_referral(response: Response, db=Depends(get_db), user=Depends(require_roles('customer'))) -> dict[str, object]:
    response.headers['Cache-Control'] = 'private, no-store'
    if not settings.ENABLE_PROMOTIONS:
        return {'enabled': False}
    code = await referral_code_for(db, user)
    await db.commit()  # keep the code: the same code must be shown on every visit
    base = (settings.PUBLIC_FRONTEND_URL or 'https://www.transivox.in').rstrip('/')
    # The web app reads ?ref= on any page (src/lib/referral.ts) and sends it as referral_code at sign-up.
    path = f'/?ref={code}'
    counts = await referral_counts(db, user.id, datetime.now(UTC))
    return {'enabled': True, 'code': code, 'link': base + path, 'invite_path': path, 'monthly_limit': MONTHLY_REFERRAL_LIMIT,
            'rewards_this_month': counts['rewards_this_month'],
            'remaining_this_month': max(MONTHLY_REFERRAL_LIMIT - counts['rewards_this_month'], 0),
            'monthly_limit_reached': counts['rewards_this_month'] >= MONTHLY_REFERRAL_LIMIT,
            'counts': {'pending': counts['pending'], 'rewarded': counts['rewarded'], 'limit_reached': counts['limit_reached']},
            **await credit_use_status(db, user.id),
            'reward': 'You and the business you invite each get one free connection when they reveal the contact on their first paid booking.'}
