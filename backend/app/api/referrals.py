"""Invite links for customers (owner decision 2026-11-22). Behind ENABLE_PROMOTIONS; rewards are free connections, never cash."""
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Response

from app.api.auth import require_roles
from app.core.config import settings
from app.core.database import get_db
from app.core.routing import AuthenticationFirstRoute
from app.services.free_connections import MONTHLY_REFERRAL_LIMIT, referral_code_for, rewards_this_month

router = APIRouter(prefix='/api/v1', tags=['referrals'], route_class=AuthenticationFirstRoute)


@router.get('/referrals/mine')
async def my_referral(response: Response, db=Depends(get_db), user=Depends(require_roles('customer'))) -> dict[str, object]:
    response.headers['Cache-Control'] = 'private, no-store'
    if not settings.ENABLE_PROMOTIONS:
        return {'enabled': False}
    code = await referral_code_for(db, user)
    base = (settings.PUBLIC_FRONTEND_URL or 'https://www.transivox.in').rstrip('/')
    return {'enabled': True, 'code': code, 'link': f'{base}/?ref={code}', 'monthly_limit': MONTHLY_REFERRAL_LIMIT,
            'rewards_this_month': await rewards_this_month(db, user.id, datetime.now(UTC)),
            'reward': 'You and the business you invite each get one free connection when they reveal the contact on their first paid booking.'}
