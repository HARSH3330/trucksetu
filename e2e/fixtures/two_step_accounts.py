"""Create one fictional active account in the guarded local E2E database. Reads JSON on stdin; prints nothing private."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
from e2e_database import safe_database_url

raw = safe_database_url()  # Validate before importing application settings.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend/tests/integration'))
from _local_release_db import run_local
from app.core.security import get_password_hash
from app.models import User, UserRole
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


async def create() -> None:
    account = json.load(sys.stdin)
    if not account['email'].endswith('@example.com'):
        raise SystemExit('Only fictional example.com accounts are allowed')
    engine = create_async_engine(raw.replace('postgresql://', 'postgresql+psycopg://', 1))
    try:
        async with async_sessionmaker(engine)() as db:
            user = User(email=account['email'], full_name=account['name'], password_hash=get_password_hash(account['password']), email_verified=True)
            user.roles.append(UserRole(role=account['role']))
            db.add(user)
            await db.commit()
    finally:
        await engine.dispose()


run_local(create())
