from __future__ import annotations
import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from jwt import PyJWTError as JWTError
from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import acquire_idempotency_lock, get_db
from app.core.rate_limit import enforce_rate_limit, record_failure, refuse_after_failures
from app.core.security import create_access_token, create_mfa_challenge, create_refresh_token, generate_otp, get_password_hash, hash_otp, hash_token, token_hash_matches, verify_otp, verify_token
from app.models import AccountVerification, AuditLog, RefreshSession, TermsAcceptance, User, UserRole
from app.services import admin_mfa, login_guard
from app.services.msg91_widget import typed_mobile
from app.services.account_email import account_email_message
from app.services.communications import ChannelProvider
from app.services.dependencies import get_optional_account_email_delivery
from app.services.google_identity import verify_google_credential
from app.services.security_email import notify_admin

from app.core.routing import AuthenticationFirstRoute

router = APIRouter(route_class=AuthenticationFirstRoute, prefix="/api/v1/auth", tags=["authentication"])
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login")
PUBLIC_ROLES = {"customer", "provider", "fleet_owner", "driver"}
# Owner decision 2026-11-10: bids and driver assignments need a phone number, so ask for it up front.
PHONE_REQUIRED_ROLES = {"provider", "fleet_owner", "driver"}


def require_work_phone(role: str | None, mobile: str | None) -> None:
    if (role or "").lower() in PHONE_REQUIRED_ROLES and not mobile:
        raise ValueError("A phone number is required for truck owners, fleet owners and drivers")


class SignupInput(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)
    email: EmailStr
    mobile: str | None = None
    password: str = Field(min_length=10, max_length=72)
    role: str = "customer"
    privacy_notice_version: str | None = Field(default=None, min_length=1, max_length=80)
    terms_version: str | None = Field(default=None, min_length=1, max_length=80)
    # From an invite link (?ref=CODE); an unknown code never blocks sign-up.
    referral_code: str | None = Field(default=None, max_length=16, pattern=r"^[A-Za-z0-9]*$")

    @field_validator('mobile',mode='before')
    @classmethod
    def normalize_mobile(cls,value:object)->str|None:
        return typed_mobile(value)

    @field_validator("password")
    @classmethod
    def validate_password_strength(cls, value: str) -> str:
        if not any(c.islower() for c in value) or not any(c.isupper() for c in value) or not any(c.isdigit() for c in value):
            raise ValueError("Password must include uppercase, lowercase, and numeric characters")
        return value

    @model_validator(mode="after")
    def phone_for_work_roles(self) -> "SignupInput":
        require_work_phone(self.role, self.mobile)
        return self


class LoginInput(BaseModel):
    email: EmailStr
    password: str


class RefreshInput(BaseModel):
    refresh_token: str


class VerifyInput(BaseModel):
    email: EmailStr
    code: str = Field(pattern=r"^\d{6}$")


class BootstrapAdminInput(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)
    email: EmailStr
    password: str = Field(min_length=14, max_length=72)

    @field_validator("password")
    @classmethod
    def validate_password_strength(cls, value: str) -> str:
        if not any(c.islower() for c in value) or not any(c.isupper() for c in value) or not any(c.isdigit() for c in value) or not any(not c.isalnum() for c in value):
            raise ValueError("Admin password must include uppercase, lowercase, numeric, and special characters")
        return value


class RecoverAdminInput(BaseModel):
    email: EmailStr
    password: str = Field(min_length=14, max_length=72)
    # Only for a lost phone with no recovery codes left. A forgotten password alone keeps two-step login on.
    reset_mfa: bool = False

    @field_validator("password")
    @classmethod
    def validate_password_strength(cls, value: str) -> str:
        if not any(c.islower() for c in value) or not any(c.isupper() for c in value) or not any(c.isdigit() for c in value) or not any(not c.isalnum() for c in value):
            raise ValueError("Admin password must include uppercase, lowercase, numeric, and special characters")
        return value


def public_user(user: User) -> dict[str, object]:
    return {"id": str(user.id), "full_name": user.full_name, "email": user.email, "mobile": user.mobile, "mobile_verified":user.mobile_verified, "status": user.status, "email_verified": user.email_verified, "roles": [r.role for r in user.roles]}


async def issue_session(user: User, request: Request, db: AsyncSession, family_id: str | None = None, mfa_verified_at: datetime | None = None) -> dict[str, object]:
    jti, family = str(uuid.uuid4()), family_id or str(uuid.uuid4())
    refresh = create_refresh_token(str(user.id), jti, family)
    db.add(RefreshSession(user_id=user.id, jti=jti, family_id=family, token_hash=hash_token(refresh), mfa_verified_at=mfa_verified_at, user_agent=request.headers.get("user-agent", "")[:300], ip_address=request.client.host if request.client else None, expires_at=datetime.now(UTC) + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)))
    roles = [r.role for r in user.roles]
    return {"access_token": create_access_token({"sub": str(user.id), "roles": roles, "sv":int(user.auth_version or 0), "mfa": mfa_verified_at is not None}), "refresh_token": refresh, "token_type": "bearer", "expires_in": settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60, "user": public_user(user)}


@router.post("/signup", status_code=status.HTTP_201_CREATED)
async def signup(payload: SignupInput, request: Request, db: AsyncSession = Depends(get_db), sender: Annotated[ChannelProvider | None, Depends(get_optional_account_email_delivery)] = None) -> dict[str, object]:
    await enforce_rate_limit(request, "signup", settings.SIGNUP_RATE_LIMIT, 3600, payload.email)
    role = payload.role.lower()
    if role not in PUBLIC_ROLES:
        raise HTTPException(400, "This role cannot be self-assigned")
    email = payload.email.lower()
    if await db.scalar(select(User.id).where(User.email == email)):
        raise HTTPException(409, "An account already exists for this email")
    user = User(full_name=payload.full_name.strip(), email=email, mobile=payload.mobile, password_hash=get_password_hash(payload.password))
    user.roles.append(UserRole(role=role)); db.add(user); await db.flush()
    from app.services.free_connections import issue_signup_welcome_credit, record_referral
    await record_referral(db, user, payload.referral_code)
    await issue_signup_welcome_credit(db, user)  # one free connection on first sign-up; usable once PAN is verified
    if payload.privacy_notice_version:
        db.add(AuditLog(actor_id=user.id, action="legal.privacy_acknowledged", entity_type="user", entity_id=user.id,
                        after={"version": payload.privacy_notice_version, "source": "registration"}))
    from app.api.terms import TERMS_HASH, TERMS_VERSION  # local import: terms depends on this module
    if payload.terms_version == TERMS_VERSION:
        # The signup tick is explicit acceptance of the Terms shown; an outdated version is simply asked again later.
        acceptance = TermsAcceptance(id=uuid.uuid4(), user_id=user.id, version=TERMS_VERSION, content_sha256=TERMS_HASH)
        db.add(acceptance)
        db.add(AuditLog(actor_id=user.id, action="legal.terms_accepted", entity_type="terms_acceptance", entity_id=acceptance.id,
                        after={"version": TERMS_VERSION, "content_sha256": TERMS_HASH, "source": "registration"}))
    code = generate_otp()
    db.add(AccountVerification(user_id=user.id, channel="email", code_hash=hash_otp(code), expires_at=datetime.now(UTC) + timedelta(minutes=settings.OTP_EXPIRE_MINUTES)))
    result = await issue_session(user, request, db)
    # Persist the account, token and session before attempting external delivery.
    await db.commit()
    acknowledged=False
    error='NotConfigured' if sender is None else 'NoAcknowledgement'
    if sender is not None:
        try:
            acknowledged=bool(await sender.send(user.email,account_email_message(user.email,'email',code)))
        except Exception as exc:
            # Record the exception class only; never provider text, message bodies or credentials.
            error=type(exc).__name__
    detail={'channel':'email','source':'registration'} if acknowledged else {'channel':'email','source':'registration','error':error}
    db.add(AuditLog(actor_id=user.id,action='auth.account_email_accepted' if acknowledged else 'auth.account_email_unacknowledged',entity_type='user',entity_id=user.id,after=detail))
    result["verification_required"] = True
    if settings.is_development:
        result["development_verification_code"] = code
    return result


class GoogleSignInInput(BaseModel):
    credential: str = Field(min_length=20, max_length=4096)
    role: str | None = Field(default=None, max_length=30)
    privacy_notice_version: str | None = Field(default=None, min_length=1, max_length=80)
    mobile: str | None = None
    referral_code: str | None = Field(default=None, max_length=16, pattern=r"^[A-Za-z0-9]*$")

    @field_validator('mobile',mode='before')
    @classmethod
    def normalize_mobile(cls,value:object)->str|None:
        return typed_mobile(value)

    @model_validator(mode="after")
    def phone_for_work_roles(self) -> "GoogleSignInInput":
        require_work_phone(self.role, self.mobile)
        return self


@router.get("/google/config")
async def google_config() -> dict[str, object]:
    # The OAuth client ID is public by design; the client secret is never sent.
    return {"enabled": bool(settings.GOOGLE_CLIENT_ID), "client_id": settings.GOOGLE_CLIENT_ID or None}


async def google_sign_in(payload: GoogleSignInInput, request: Request, db: AsyncSession) -> dict[str, object]:
    """Sign in, link by Google-verified email, or create an account once a public role is chosen."""
    await enforce_rate_limit(request, "google-signin", settings.LOGIN_RATE_LIMIT, 900)
    identity = verify_google_credential(payload.credential)
    subject = hashlib.sha256(identity.subject.encode()).hexdigest()[:16]
    now = datetime.now(UTC)
    user = await db.scalar(select(User).where(User.email == identity.email).with_for_update())
    if user:
        if {role.role for role in user.roles} & {"admin", "superadmin"}:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Administrators sign in with their email and password")
        if user.status != "active" or (user.locked_until and user.locked_until > now):
            raise HTTPException(status.HTTP_423_LOCKED, "Account is temporarily unavailable")
        took_over_unverified = not user.email_verified
        if took_over_unverified:
            # Someone may have registered this address without proving it. Google proves the owner,
            # so the unproven password and every earlier session stop working.
            user.password_hash = get_password_hash(secrets.token_urlsafe(32))
            user.auth_version = int(user.auth_version or 0) + 1
            await db.execute(update(RefreshSession).where(RefreshSession.user_id == user.id, RefreshSession.revoked_at.is_(None)).values(revoked_at=now))
        user.email_verified = True
        user.last_login_at = now
        db.add(AuditLog(actor_id=user.id, action="auth.google_signin", entity_type="user", entity_id=user.id, after={"google_subject": subject, "unverified_account_secured": took_over_unverified}))
        return {"status": "signed_in", **await issue_session(user, request, db)}
    role = (payload.role or "").lower()
    if role not in PUBLIC_ROLES:
        return {"status": "role_required", "email": identity.email, "name": identity.name}
    if not payload.privacy_notice_version:
        raise HTTPException(422, "Agree to the Terms and read the Privacy notice to create your account")
    # A random unusable password: the person signs in with Google or sets one through account recovery.
    user = User(full_name=identity.name, email=identity.email, mobile=payload.mobile, password_hash=get_password_hash(secrets.token_urlsafe(32)), email_verified=True, last_login_at=now)
    user.roles.append(UserRole(role=role)); db.add(user)
    try:
        await db.flush()
    except IntegrityError as exc:
        # Another request created this account a moment ago.
        raise HTTPException(status.HTTP_409_CONFLICT, "This account was just created. Continue with Google again to sign in.") from exc
    db.add(AuditLog(actor_id=user.id, action="legal.privacy_acknowledged", entity_type="user", entity_id=user.id, after={"version": payload.privacy_notice_version, "source": "google_registration"}))
    db.add(AuditLog(actor_id=user.id, action="auth.google_signup", entity_type="user", entity_id=user.id, after={"google_subject": subject, "role": role}))
    from app.services.free_connections import issue_signup_welcome_credit, record_referral
    await record_referral(db, user, payload.referral_code)
    await issue_signup_welcome_credit(db, user)  # one free connection on first sign-up; usable once PAN is verified
    return {"status": "signed_in", **await issue_session(user, request, db)}


@router.post("/bootstrap-admin", status_code=status.HTTP_201_CREATED)
async def bootstrap_admin(
    payload: BootstrapAdminInput,
    request: Request,
    bootstrap_token: Annotated[str | None, Header(alias="X-Bootstrap-Token")] = None,
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Create exactly one initial superadmin using a temporary deployment secret."""
    configured_token = settings.ADMIN_BOOTSTRAP_TOKEN
    if not configured_token:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Admin bootstrap is disabled")
    if not settings.admin_bootstrap_enabled:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Admin bootstrap token must contain at least 32 characters")
    if not bootstrap_token or not secrets.compare_digest(bootstrap_token, configured_token):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin bootstrap authorization failed")
    # Invalid token probes are already constrained by the global request limit.
    # Apply the strict one-time-operation limit only after authorization so an
    # attacker cannot lock the real administrator out of the bootstrap flow.
    await enforce_rate_limit(request, "authorized-bootstrap-admin", 5, 3600)

    # The transaction-level lock makes the check-and-create operation safe when
    # two serverless instances receive a bootstrap request simultaneously.
    await acquire_idempotency_lock(db, "transivox:first-superadmin")
    privileged_user_id = await db.scalar(
        select(UserRole.user_id).where(UserRole.role.in_({"admin", "superadmin"})).limit(1)
    )
    if privileged_user_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "The first administrator has already been created")

    email = payload.email.lower()
    if await db.scalar(select(User.id).where(User.email == email)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Use an email address that is not registered")

    user = User(
        full_name=payload.full_name.strip(),
        email=email,
        password_hash=get_password_hash(payload.password),
        email_verified=True,
    )
    user.roles.append(UserRole(role="superadmin"))
    db.add(user)
    await db.flush()
    db.add(AuditLog(
        action="auth.first_superadmin_created",
        entity_type="user",
        entity_id=user.id,
        after={"email": email, "role": "superadmin"},
        request_id=getattr(request.state, "request_id", None),
        ip_address=request.client.host if request.client else None,
    ))
    return {"created": True, "email": email, "role": "superadmin", "next_step": "Remove ADMIN_BOOTSTRAP_TOKEN and redeploy the API"}


@router.post("/recover-admin")
async def recover_admin(
    payload: RecoverAdminInput,
    request: Request,
    bootstrap_token: Annotated[str | None, Header(alias="X-Bootstrap-Token")] = None,
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Reset an existing privileged account while the temporary bootstrap secret is enabled."""
    configured_token = settings.ADMIN_BOOTSTRAP_TOKEN
    if not configured_token:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Admin recovery is disabled")
    if not settings.admin_bootstrap_enabled:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Admin bootstrap token must contain at least 32 characters")
    if not bootstrap_token or not secrets.compare_digest(bootstrap_token, configured_token):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin recovery authorization failed")

    email = payload.email.lower()
    await enforce_rate_limit(request, "authorized-recover-admin", 3, 3600, email)
    await acquire_idempotency_lock(db, f"transivox:admin-recovery:{email}")
    user = await db.scalar(
        select(User)
        .join(UserRole, UserRole.user_id == User.id)
        .where(User.email == email, UserRole.role.in_({"admin", "superadmin"}))
        .limit(1)
        .with_for_update(of=User)
    )
    if not user:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Administrator account not found")

    now = datetime.now(UTC)
    user.password_hash = get_password_hash(payload.password)
    user.auth_version=int(user.auth_version or 0)+1
    login_guard.clear_failures(user)
    mfa_reset = payload.reset_mfa and await admin_mfa.remove(db, user.id)
    await db.execute(
        update(RefreshSession)
        .where(RefreshSession.user_id == user.id, RefreshSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    db.add(AuditLog(
        action="auth.admin_password_recovered",
        entity_type="user",
        entity_id=user.id,
        after={"email": email, "sessions_revoked": True},
        request_id=getattr(request.state, "request_id", None),
        ip_address=request.client.host if request.client else None,
    ))
    if mfa_reset:
        db.add(AuditLog(action="auth.mfa_reset", entity_type="user", entity_id=user.id, after={"source": "recovery_token"},
                        request_id=getattr(request.state, "request_id", None), ip_address=request.client.host if request.client else None))
    await db.commit()
    notify_admin(user, "password_recovered_mfa_reset" if mfa_reset else "password_recovered")
    return {
        "recovered": True,
        "two_step_login_reset": mfa_reset,
        "email": email,
        "sessions_revoked": True,
        "next_step": "Sign in, then remove ADMIN_BOOTSTRAP_TOKEN and redeploy the API",
    }


@router.post("/login")
async def login(payload: LoginInput, request: Request, db: AsyncSession = Depends(get_db)) -> dict[str, object]:
    await enforce_rate_limit(request, "login", settings.LOGIN_RATE_LIMIT, 900, payload.email)
    await refuse_after_failures(request, "login-address", settings.LOGIN_ADDRESS_FAILURE_LIMIT, 900)
    user = await db.scalar(select(User).where(User.email == payload.email.lower()).with_for_update())
    now = datetime.now(UTC)
    second_step = bool(user and admin_mfa.is_privileged(user) and await admin_mfa.active(db, user.id))
    paused = bool(user and not second_step and user.locked_until and user.locked_until > now)
    # Always do the password work, and give one answer for a wrong password, an unknown email and a paused account.
    matches = login_guard.password_matches(user, payload.password)
    if user is None or paused or not matches:
        await record_failure(request, "login-address", 900)
        if user is not None and not paused:
            limit_reached = login_guard.register_failure(user, now, second_step=second_step)
            # Persist only the intended failure counter before get_db rolls back
            # the rejected request. The locked row serializes competing attempts.
            await db.commit()
            if limit_reached and admin_mfa.is_privileged(user):
                notify_admin(user, "failed_sign_ins")
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, login_guard.FAILED)
    if user.status != "active":
        raise HTTPException(status.HTTP_423_LOCKED, "Account is temporarily unavailable")
    login_guard.clear_failures(user)
    if second_step:
        return {"status": "mfa_required", "challenge": create_mfa_challenge(str(user.id), int(user.auth_version or 0))}
    user.last_login_at = now
    return await issue_session(user, request, db)


@router.post("/refresh")
async def refresh(payload: RefreshInput, request: Request, db: AsyncSession = Depends(get_db)) -> dict[str, object]:
    await enforce_rate_limit(request, "refresh", settings.REFRESH_RATE_LIMIT, 60)
    try: claims = verify_token(payload.refresh_token, "refresh")
    except JWTError as exc: raise HTTPException(401, "Invalid refresh token") from exc
    await acquire_idempotency_lock(db, f"refresh-family:{claims.get('family')}")
    # Lock the person before the session, the same order as every "end all sessions" action, so those
    # actions can neither miss a session created here nor deadlock with it.
    await db.execute(select(User.id).where(User.id == uuid.UUID(claims["sub"])).with_for_update())
    session = await db.scalar(select(RefreshSession).where(RefreshSession.jti == claims.get("jti")).with_for_update())
    now = datetime.now(UTC)
    claims_match = bool(session and claims.get("sub") == str(session.user_id) and claims.get("family") == session.family_id)
    if not session or session.revoked_at or session.expires_at <= now or not claims_match or not token_hash_matches(payload.refresh_token, session.token_hash):
        if session:
            await db.execute(update(RefreshSession).where(RefreshSession.family_id == session.family_id).values(revoked_at=now))
            db.add(AuditLog(actor_id=session.user_id,action='auth.refresh_family_revoked',entity_type='user',entity_id=session.user_id,after={'family_sessions_revoked':True}))
            await db.commit()
        raise HTTPException(401, "Your session has ended. Please sign in again.")
    user = await db.get(User, session.user_id)
    if not user or user.status != "active": raise HTTPException(401, "Account is unavailable")
    if session.mfa_verified_at is None and admin_mfa.is_privileged(user) and await admin_mfa.active(db, user.id):
        raise HTTPException(401, "Your session has ended. Please sign in again.")
    session.revoked_at = now
    result = await issue_session(user, request, db, session.family_id, session.mfa_verified_at)
    session.replaced_by_jti = verify_token(str(result["refresh_token"]), "refresh")["jti"]
    return result


@router.post("/verify-email")
async def verify_email(payload: VerifyInput, request: Request, db: AsyncSession = Depends(get_db)) -> dict[str, bool]:
    await enforce_rate_limit(request, "verify-email", settings.VERIFICATION_RATE_LIMIT, 600, payload.email)
    user = await db.scalar(select(User).where(User.email == payload.email.lower()))
    if not user: raise HTTPException(400, "That code is wrong or has expired. Request a new code and try again.")
    item = await db.scalar(select(AccountVerification).where(AccountVerification.user_id == user.id, AccountVerification.channel == "email", AccountVerification.used_at.is_(None)).order_by(AccountVerification.created_at.desc()).with_for_update())
    if not item or item.expires_at <= datetime.now(UTC) or item.attempts >= settings.OTP_MAX_ATTEMPTS: raise HTTPException(400, "That code is wrong or has expired. Request a new code and try again.")
    item.attempts += 1
    if not verify_otp(payload.code, item.code_hash):
        await db.commit()
        raise HTTPException(400, "That code is wrong or has expired. Request a new code and try again.")
    item.used_at = datetime.now(UTC); user.email_verified = True
    return {"verified": True}


async def current_user(request: Request, token: Annotated[str, Depends(oauth2_scheme)], db: AsyncSession = Depends(get_db)) -> User:
    try: claims = verify_token(token, "access"); user_id = uuid.UUID(claims["sub"])
    except (JWTError, KeyError, ValueError) as exc: raise HTTPException(401, "Invalid access token", headers={"WWW-Authenticate": "Bearer"}) from exc
    user = await db.get(User, user_id)
    if not user or user.status != "active": raise HTTPException(401, "Account is unavailable")
    if claims.get('sv',0) != int(getattr(user,'auth_version',0) or 0):
        raise HTTPException(401, 'Your session has ended. Please sign in again.')
    # Checked here, not only in require_roles: many endpoints test for the admin role themselves.
    if admin_mfa.needs_second_step(user, claims, request.scope["path"]):
        raise HTTPException(403, admin_mfa.SETUP_REQUIRED)
    return user


def require_roles(*allowed: str):
    async def dependency(user: Annotated[User, Depends(current_user)]) -> User:
        if not ({r.role for r in user.roles} & set(allowed)): raise HTTPException(403, "Your account does not have access to this.")
        return user
    return dependency


@router.get("/me")
async def me(user: Annotated[User, Depends(current_user)]) -> dict[str, object]: return public_user(user)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(payload: RefreshInput, db: AsyncSession = Depends(get_db)) -> None:
    try: claims = verify_token(payload.refresh_token, "refresh")
    except JWTError: return
    await acquire_idempotency_lock(db, f"refresh-family:{claims.get('family')}")
    session = await db.scalar(select(RefreshSession).where(RefreshSession.jti == claims.get("jti")).with_for_update())
    if session and claims.get("sub") == str(session.user_id) and claims.get("family") == session.family_id and token_hash_matches(payload.refresh_token, session.token_hash):
        # Revoke descendants too: a refresh may have rotated the submitted
        # credential immediately before logout acquired this row lock.
        await db.execute(update(RefreshSession).where(RefreshSession.user_id == session.user_id, RefreshSession.family_id == session.family_id, RefreshSession.revoked_at.is_(None)).values(revoked_at=datetime.now(UTC)))
        db.add(AuditLog(actor_id=session.user_id, action='auth.logout', entity_type='user', entity_id=session.user_id, after={'family_sessions_revoked':True}))
        await db.commit()


@router.post("/logout-all", status_code=status.HTTP_204_NO_CONTENT)
async def logout_all(user: Annotated[User, Depends(current_user)], db: AsyncSession = Depends(get_db)) -> None:
    record = await db.scalar(select(User).where(User.id == user.id).with_for_update().execution_options(populate_existing=True))
    if record is not None:
        await admin_mfa.end_sessions(db, record)
    # Commit before replying: never report sessions ended unless they were.
    await db.commit()
