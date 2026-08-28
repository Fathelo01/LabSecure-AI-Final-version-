"""
LabSecure AI v2 — Authentication API
Admin login, TOTP MFA, token management, and admin account operations.

Security design:
  • Access tokens  — 15 min expiry, returned in JSON body (used by both web and native)
  • Refresh tokens — 7 day expiry, set as httpOnly SameSite=Strict cookie for web clients
                     OR returned in JSON body for native/API clients (X-Client-Type: native)
  • MFA (TOTP)     — Optional per-account; login returns mfa_required=true on step 1,
                     then client posts the 6-digit code to /api/auth/mfa/validate
  • Rate limiting  — Redis-backed INCR/EXPIRE (falls back to in-memory if Redis unavailable)
"""

import os
import base64
import io
import json
import logging
import secrets
import time
import jwt

from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Cookie, HTTPException, Depends, Request, Response, Header
from fastapi.security import OAuth2PasswordBearer
from pydantic import BaseModel

from backend.db.schemas import AdminCreate, AdminModel

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/auth", tags=["Auth"])

# ── JWT Configuration ──────────────────────────────────────────
from backend.config import get_config

_sec_config = get_config("security")
JWT_SECRET = os.environ.get("LABSECURE_JWT_SECRET") or _sec_config.get(
    "jwt_secret", "DEV_SECRET_KEY_CHANGE_ME_IN_PROD"
)
JWT_ALGORITHM = _sec_config.get("jwt_algorithm", "HS256")
ACCESS_TOKEN_MINUTES = 15          # Short-lived access token
REFRESH_TOKEN_DAYS = 7             # Long-lived refresh token
REFRESH_COOKIE_NAME = "labsecure_refresh"

if JWT_SECRET == "DEV_SECRET_KEY_CHANGE_ME_IN_PROD":
    logger.warning(
        "⚠️ Using default insecure JWT_SECRET. Set LABSECURE_JWT_SECRET env var for production."
    )

# ── Rate Limiting (Redis-backed) ───────────────────────────────
_RATE_LIMIT_WINDOW = 60   # seconds
_MAX_FAILED_ATTEMPTS = 5

from backend.core.redis_client import get_redis


def _rl_key(ip: str, bucket: str = "login") -> str:
    return f"rl:{bucket}:{ip}"


def _check_rate_limit(ip: str, bucket: str = "login", max_attempts: int = _MAX_FAILED_ATTEMPTS):
    r = get_redis()
    key = _rl_key(ip, bucket)
    count_raw = r.get(key)
    count = int(count_raw) if count_raw else 0
    if count >= max_attempts:
        ttl = r.ttl(key)
        retry_after = max(1, ttl)
        raise HTTPException(
            status_code=429,
            detail=f"Too many failed attempts. Wait {retry_after}s.",
            headers={"Retry-After": str(retry_after)},
        )


def _record_failed(ip: str, bucket: str = "login"):
    r = get_redis()
    key = _rl_key(ip, bucket)
    count = r.incr(key)
    if count == 1:
        r.expire(key, _RATE_LIMIT_WINDOW)


def _clear_failed(ip: str, bucket: str = "login"):
    get_redis().delete(_rl_key(ip, bucket))


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


# ── Session Revocation ─────────────────────────────────────────
# Tokens are stateless JWTs, so "logging out" needs an explicit denylist.
# Two mechanisms, both Redis-backed:
#   • jti denylist  — revokes one specific refresh token (logout).
#   • account epoch — revokes every token issued before a point in time
#                     (password change, MFA disable, admin deletion).
# Entries expire on their own once the underlying token could no longer be
# valid, so the denylist stays bounded without a sweeper.

_REVOKED_TTL = REFRESH_TOKEN_DAYS * 86400


def _revoke_jti(jti: str):
    if jti:
        get_redis().set(f"revoked:jti:{jti}", "1", ex=_REVOKED_TTL)


def _is_jti_revoked(jti: Optional[str]) -> bool:
    if not jti:
        return False
    return get_redis().get(f"revoked:jti:{jti}") is not None


def _epoch_key(username: str) -> str:
    return f"auth:epoch:{username.strip().lower()}"


def bump_account_epoch(username: str):
    """Invalidate every token already issued for this account."""
    get_redis().set(_epoch_key(username), str(int(time.time())), ex=_REVOKED_TTL)


def _account_epoch(username: str) -> int:
    raw = get_redis().get(_epoch_key(username))
    if not raw:
        return 0
    try:
        return int(raw)
    except (TypeError, ValueError):
        return 0


def _token_is_revoked(payload: dict) -> bool:
    """True if this token was individually revoked or predates an account-wide reset."""
    if _is_jti_revoked(payload.get("jti")):
        return True
    username = payload.get("sub") or ""
    epoch = _account_epoch(username)
    if not epoch:
        return False
    try:
        issued_at = int(payload.get("iat", 0))
    except (TypeError, ValueError):
        return True
    return issued_at < epoch


# ── Token Helpers ──────────────────────────────────────────────

def _create_token(data: dict, expires_delta: timedelta) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        **data,
        "exp": now + expires_delta,
        "iat": now,
        # Every token carries a unique id so it can be revoked individually.
        "jti": data.get("jti") or secrets.token_urlsafe(16),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def create_access_token(sub: str, role: str, user_id: Optional[str] = None) -> str:
    data = {"sub": sub, "role": role, "type": "access"}
    if user_id:
        data["user_id"] = user_id
    return _create_token(data, timedelta(minutes=ACCESS_TOKEN_MINUTES))


def create_refresh_token(sub: str) -> str:
    return _create_token({"sub": sub, "type": "refresh"}, timedelta(days=REFRESH_TOKEN_DAYS))


def decode_token(token: str, expected_type: str) -> dict:
    """
    Decode a JWT, enforcing both its declared type and its revocation status.

    Checking `type` is what stops a long-lived refresh token from being replayed
    anywhere an access token is expected.
    """
    payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    if payload.get("type") != expected_type:
        raise jwt.InvalidTokenError(
            f"Expected a {expected_type} token, got {payload.get('type')!r}"
        )
    if _token_is_revoked(payload):
        raise jwt.InvalidTokenError("Token has been revoked")
    return payload


# A `Secure` cookie is never sent back over plain HTTP, so hard-coding it on
# silently breaks session persistence in local development and on a plain-HTTP
# LAN appliance: the browser drops the refresh cookie and every reload lands on
# the login screen.
#
# Default behaviour follows the request scheme — Secure over HTTPS, not over
# HTTP. COOKIE_SECURE overrides it in either direction when set explicitly.
_COOKIE_SECURE_ENV = os.environ.get("COOKIE_SECURE")
COOKIE_SECURE_FORCED = (
    None if _COOKIE_SECURE_ENV is None
    else _COOKIE_SECURE_ENV.strip().lower() not in ("0", "false", "no")
)

if COOKIE_SECURE_FORCED is False:
    logger.warning(
        "⚠️ COOKIE_SECURE=false — refresh tokens may travel over plain HTTP. "
        "Only acceptable on a trusted isolated network; use HTTPS in production."
    )


def _request_is_secure(request: Optional[Request]) -> bool:
    """True if the client reached us over HTTPS, honouring a TLS-terminating proxy."""
    if request is None:
        return True  # Fail safe: mark the cookie Secure when we cannot tell.

    forwarded = request.headers.get("x-forwarded-proto", "")
    if forwarded:
        return forwarded.split(",")[0].strip().lower() == "https"
    return request.url.scheme == "https"


def _cookie_secure(request: Optional[Request]) -> bool:
    if COOKIE_SECURE_FORCED is not None:
        return COOKIE_SECURE_FORCED
    return _request_is_secure(request)


def _set_refresh_cookie(response: Response, token: str, request: Optional[Request] = None):
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=token,
        httponly=True,
        secure=_cookie_secure(request),
        samesite="strict",
        max_age=REFRESH_TOKEN_DAYS * 86400,
        path="/api/auth",
    )


def _clear_refresh_cookie(response: Response, request: Optional[Request] = None):
    response.delete_cookie(
        key=REFRESH_COOKIE_NAME,
        path="/api/auth",
        httponly=True,
        secure=_cookie_secure(request),
        samesite="strict",
    )


# ── Dependency: get current admin from Bearer token ────────────

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login", auto_error=False)


async def get_current_admin(
    token: Optional[str] = Depends(oauth2_scheme),
):
    """Validate Bearer access token and return the AdminModel."""
    from backend.db.repositories import AdminRepository

    credentials_exception = HTTPException(
        status_code=401,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if not token:
        raise credentials_exception
    try:
        payload = decode_token(token, "access")
        username: str = payload.get("sub")
        if not username:
            raise credentials_exception
    except jwt.PyJWTError:
        raise credentials_exception

    admin = AdminRepository.get_by_username(username)
    if admin is None:
        raise credentials_exception
    return admin


# ── Pydantic models ────────────────────────────────────────────

class AdminLogin(BaseModel):
    username: str
    password: str
    totp_code: Optional[str] = None  # Optional: supplied by native clients in one shot


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int = ACCESS_TOKEN_MINUTES * 60
    role: str
    mfa_required: bool = False
    mfa_token: Optional[str] = None   # Short-lived token for the MFA step


class TokenData(BaseModel):
    username: Optional[str] = None


class MfaSetupResponse(BaseModel):
    secret: str
    qr_code_base64: str   # PNG QR code, base64-encoded, ready for <img src="data:image/png;base64,...">
    provisioning_uri: str


class MfaVerifyRequest(BaseModel):
    code: str             # 6-digit TOTP code


class MfaValidateRequest(BaseModel):
    mfa_token: str        # From step 1 login
    code: str             # 6-digit TOTP code


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str


class MeResponse(BaseModel):
    id: Optional[str] = None
    username: str
    role: str
    mfa_enabled: bool = False
    user_id: Optional[str] = None
    created_at: Optional[datetime] = None


# ── MFA helpers ────────────────────────────────────────────────

def _generate_totp_secret() -> str:
    import pyotp
    return pyotp.random_base32()


def _verify_totp(secret: str, code: str) -> bool:
    import pyotp
    totp = pyotp.TOTP(secret)
    return totp.verify(code, valid_window=1)


def _totp_qr_base64(username: str, secret: str) -> tuple[str, str]:
    """Return (provisioning_uri, base64_png)."""
    import pyotp
    import qrcode

    uri = pyotp.totp.TOTP(secret).provisioning_uri(
        name=username, issuer_name="LabSecure AI"
    )
    img = qrcode.make(uri)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode()
    return uri, b64


def _totp_aad(admin_id: Optional[str]) -> Optional[bytes]:
    """Bind a stored TOTP secret to the admin record that owns it."""
    from backend.core.encryption import record_aad
    return record_aad("admins", admin_id, "totp") if admin_id else None


def _encrypt_totp_secret(secret: str, admin_id: Optional[str] = None) -> str:
    """
    Encrypt a TOTP secret under the AES-256-GCM master key.

    `BiometricEncryptor.encrypt` returns a dict of base64 fields, so it is
    serialized to compact JSON for storage rather than treated as bytes.
    """
    from backend.core.encryption import BiometricEncryptor
    enc = BiometricEncryptor()
    payload = enc.encrypt(secret.encode(), aad=_totp_aad(admin_id))
    return json.dumps(payload, separators=(",", ":"))


def _decrypt_totp_secret(encrypted: str, admin_id: Optional[str] = None) -> str:
    from backend.core.encryption import BiometricEncryptor
    enc = BiometricEncryptor()
    try:
        payload = json.loads(encrypted)
    except (TypeError, ValueError) as e:
        raise ValueError(f"Stored TOTP secret is malformed: {e}")
    return enc.decrypt(payload, aad=_totp_aad(admin_id)).decode()


def _resolve_teacher_user_id(username: str) -> Optional[str]:
    from backend.db.repositories import UserRepository
    uname = username.strip().lower()
    for user in UserRepository.get_all():
        role = user.role.value if hasattr(user.role, "value") else str(user.role or "")
        if role.lower() != "teacher":
            continue
        if user.name and user.name.strip().lower() == uname:
            return user.id
    return None


# ── Endpoints ──────────────────────────────────────────────────

@router.post("/login", response_model=TokenResponse)
async def login(
    credentials: AdminLogin,
    request: Request,
    response: Response,
    x_client_type: Optional[str] = Header(default=None, alias="X-Client-Type"),
):
    """
    Step 1: Authenticate with username + password.
    - If MFA is not enabled: returns access + refresh tokens immediately.
    - If MFA is enabled: returns mfa_required=true + a short-lived mfa_token.
      Client must then POST /api/auth/mfa/validate with the TOTP code.
    - Native clients (X-Client-Type: native) receive refresh token in JSON body.
    - Web clients receive refresh token in httpOnly cookie.
    """
    from backend.db.repositories import AdminRepository, EventRepository
    from backend.db.schemas import EventCreate, EventType, EventSeverity

    client_ip = request.client.host if request.client else "unknown"
    _check_rate_limit(client_ip)

    try:
        admin = AdminRepository.get_by_username(credentials.username)
    except FileNotFoundError as e:
        raise HTTPException(status_code=503, detail=str(e))
    except (AttributeError, RuntimeError):
        raise HTTPException(
            status_code=503,
            detail="Datastore is unavailable. Check the server logs and restart.",
        )

    if not admin or not AdminRepository.verify_password(credentials.password, admin.password_hash):
        _record_failed(client_ip)
        EventRepository.create(EventCreate(
            type=EventType.ADMIN_LOGIN_FAILED,
            details={"username": credentials.username, "ip": client_ip},
            severity=EventSeverity.WARNING,
        ))
        raise HTTPException(status_code=401, detail="Incorrect username or password")

    _clear_failed(client_ip)

    # ── MFA check ─────────────────────────────────────────────
    mfa_enabled = getattr(admin, "mfa_enabled", False)
    totp_secret_enc = getattr(admin, "totp_secret_encrypted", None)

    # Fail closed: an account flagged for MFA whose secret is missing or
    # unreadable must not fall through to a full-privilege token.
    if mfa_enabled and not totp_secret_enc:
        logger.error(
            f"Account '{admin.username}' has mfa_enabled but no stored TOTP secret. "
            "Refusing login — an admin must reset MFA for this account."
        )
        raise HTTPException(
            status_code=503,
            detail="MFA is enabled for this account but not configured. Contact an administrator.",
        )

    if mfa_enabled and totp_secret_enc:
        # If native client supplied totp_code inline, validate it now
        if credentials.totp_code:
            try:
                secret = _decrypt_totp_secret(totp_secret_enc, admin.id)
            except ValueError as e:
                logger.error(f"Could not decrypt TOTP secret for '{admin.username}': {e}")
                raise HTTPException(status_code=503, detail="MFA configuration is unreadable.")
            if not _verify_totp(secret, credentials.totp_code):
                _record_failed(client_ip)
                raise HTTPException(status_code=401, detail="Invalid MFA code")
        else:
            # Step 1 complete — issue a short-lived MFA challenge token (3 min)
            mfa_token = _create_token(
                {"sub": admin.username, "type": "mfa_challenge"},
                timedelta(minutes=3),
            )
            return TokenResponse(
                access_token="",
                role=admin.role,
                mfa_required=True,
                mfa_token=mfa_token,
            )

    # ── Issue tokens ───────────────────────────────────────────
    user_id = _resolve_teacher_user_id(admin.username) if admin.role == "teacher" else None
    access_token = create_access_token(admin.username, admin.role, user_id)
    refresh_token = create_refresh_token(admin.username)

    EventRepository.create(EventCreate(
        type=EventType.ADMIN_LOGIN,
        details={"username": admin.username, "role": admin.role, "ip": client_ip},
        severity=EventSeverity.INFO,
    ))

    is_native = (x_client_type or "").lower() == "native"
    if not is_native:
        _set_refresh_cookie(response, refresh_token, request)
        return TokenResponse(access_token=access_token, role=admin.role)
    else:
        return TokenResponse(
            access_token=access_token,
            role=admin.role,
            mfa_token=refresh_token,   # Re-use field to carry refresh token for native clients
        )


@router.post("/mfa/validate", response_model=TokenResponse)
async def mfa_validate(
    body: MfaValidateRequest,
    request: Request,
    response: Response,
    x_client_type: Optional[str] = Header(default=None, alias="X-Client-Type"),
):
    """
    Step 2 of MFA login: validate the 6-digit TOTP code with the mfa_token from step 1.
    Issues full access + refresh tokens on success.
    """
    from backend.db.repositories import AdminRepository, EventRepository
    from backend.db.schemas import EventCreate, EventType, EventSeverity

    client_ip = request.client.host if request.client else "unknown"

    # Brute-forcing the 6-digit code is the obvious attack on this endpoint,
    # so it gets its own limiter bucket rather than sharing the login one.
    _check_rate_limit(client_ip, bucket="mfa")

    try:
        payload = decode_token(body.mfa_token, "mfa_challenge")
        username = payload.get("sub")
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="MFA token expired or invalid")

    admin = AdminRepository.get_by_username(username)
    if not admin:
        raise HTTPException(status_code=401, detail="Account not found")

    totp_secret_enc = getattr(admin, "totp_secret_encrypted", None)
    if not totp_secret_enc:
        raise HTTPException(status_code=400, detail="MFA not configured for this account")

    try:
        secret = _decrypt_totp_secret(totp_secret_enc, admin.id)
    except ValueError as e:
        logger.error(f"Could not decrypt TOTP secret for '{admin.username}': {e}")
        raise HTTPException(status_code=503, detail="MFA configuration is unreadable.")

    if not _verify_totp(secret, body.code):
        _record_failed(client_ip, bucket="mfa")
        raise HTTPException(status_code=401, detail="Invalid MFA code")

    # The challenge token is single-use: burn it so a replayed code cannot
    # mint a second session.
    _revoke_jti(payload.get("jti"))
    _clear_failed(client_ip, bucket="mfa")
    _clear_failed(client_ip)

    user_id = _resolve_teacher_user_id(admin.username) if admin.role == "teacher" else None
    access_token = create_access_token(admin.username, admin.role, user_id)
    refresh_token = create_refresh_token(admin.username)

    EventRepository.create(EventCreate(
        type=EventType.ADMIN_LOGIN,
        details={"username": admin.username, "role": admin.role, "ip": client_ip, "mfa": True},
        severity=EventSeverity.INFO,
    ))

    is_native = (x_client_type or "").lower() == "native"
    if not is_native:
        _set_refresh_cookie(response, refresh_token, request)
    return TokenResponse(
        access_token=access_token,
        role=admin.role,
        mfa_token=refresh_token if is_native else None,
    )


@router.post("/refresh", response_model=TokenResponse)
async def refresh_token(
    response: Response,
    request: Request,
    labsecure_refresh: Optional[str] = Cookie(default=None),
    x_client_type: Optional[str] = Header(default=None, alias="X-Client-Type"),
    x_refresh_token: Optional[str] = Header(default=None, alias="X-Refresh-Token"),
):
    """
    Issue a new access token using the refresh token.
    Web: reads from httpOnly cookie.
    Native: reads from X-Refresh-Token header.
    """
    from backend.db.repositories import AdminRepository

    token = labsecure_refresh or x_refresh_token
    if not token:
        raise HTTPException(status_code=401, detail="No refresh token provided")

    try:
        payload = decode_token(token, "refresh")
        username = payload.get("sub")
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Refresh token expired or invalid")

    admin = AdminRepository.get_by_username(username)
    if not admin:
        raise HTTPException(status_code=401, detail="Account not found")

    user_id = _resolve_teacher_user_id(admin.username) if admin.role == "teacher" else None
    new_access = create_access_token(admin.username, admin.role, user_id)
    new_refresh = create_refresh_token(admin.username)

    # Rotate: the presented refresh token is spent. If it is ever replayed
    # (because it leaked), the replay is rejected instead of minting a session.
    _revoke_jti(payload.get("jti"))

    is_native = (x_client_type or "").lower() == "native"
    if not is_native:
        _set_refresh_cookie(response, new_refresh, request)
        return TokenResponse(access_token=new_access, role=admin.role)
    return TokenResponse(access_token=new_access, role=admin.role, mfa_token=new_refresh)


@router.post("/logout")
async def logout(
    request: Request,
    response: Response,
    current_admin=Depends(get_current_admin),
    labsecure_refresh: Optional[str] = Cookie(default=None),
    x_refresh_token: Optional[str] = Header(default=None, alias="X-Refresh-Token"),
):
    """
    Log out: revoke the refresh token and clear the cookie.

    Clearing the cookie alone would leave the JWT valid for its full 7-day
    lifetime, so the token id goes on the denylist as well.
    """
    token = labsecure_refresh or x_refresh_token
    if token:
        try:
            payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
            _revoke_jti(payload.get("jti"))
        except jwt.PyJWTError:
            pass  # Already expired or malformed — nothing left to revoke.

    _clear_refresh_cookie(response, request)
    return {"status": "logged_out"}


@router.get("/me", response_model=MeResponse)
async def get_me(current_admin=Depends(get_current_admin)):
    """Return the currently authenticated account details."""
    user_id = None
    if current_admin.role == "teacher":
        user_id = _resolve_teacher_user_id(current_admin.username)
    return MeResponse(
        id=current_admin.id,
        username=current_admin.username,
        role=current_admin.role,
        mfa_enabled=getattr(current_admin, "mfa_enabled", False),
        user_id=user_id,
        created_at=current_admin.created_at,
    )


# ── MFA Management ─────────────────────────────────────────────

@router.post("/mfa/setup", response_model=MfaSetupResponse)
async def mfa_setup(current_admin=Depends(get_current_admin)):
    """Generate a new TOTP secret and QR code. Does NOT enable MFA yet — call /mfa/enable."""
    secret = _generate_totp_secret()
    uri, qr_b64 = _totp_qr_base64(current_admin.username, secret)

    # Store unconfirmed secret in Redis (5-min TTL) so we can verify before enabling
    get_redis().set(f"mfa:pending:{current_admin.username}", secret.encode(), ex=300)

    return MfaSetupResponse(secret=secret, qr_code_base64=qr_b64, provisioning_uri=uri)


@router.post("/mfa/enable")
async def mfa_enable(body: MfaVerifyRequest, current_admin=Depends(get_current_admin)):
    """
    Verify the TOTP code from the authenticator app and permanently enable MFA.
    Must be called after /mfa/setup within 5 minutes.
    """
    from backend.db.datastore import get_datastore

    r = get_redis()
    pending_secret = r.get(f"mfa:pending:{current_admin.username}")
    if not pending_secret:
        raise HTTPException(status_code=400, detail="MFA setup session expired. Start over with /mfa/setup.")

    secret = pending_secret.decode() if isinstance(pending_secret, bytes) else pending_secret
    if not _verify_totp(secret, body.code):
        raise HTTPException(status_code=401, detail="Invalid TOTP code. Make sure your authenticator app time is synced.")

    # Encrypt and persist the TOTP secret
    encrypted = _encrypt_totp_secret(secret, current_admin.id)
    db = get_datastore()
    db.collection("admins").document(current_admin.id).update({
        "mfa_enabled": True,
        "totp_secret_encrypted": encrypted,
    })
    r.delete(f"mfa:pending:{current_admin.username}")

    # Invalidate admin cache
    from backend.db.cache import get_cache
    get_cache().invalidate_prefix("admins")

    return {"status": "mfa_enabled", "message": "MFA is now active for your account."}


@router.post("/mfa/disable")
async def mfa_disable(body: MfaVerifyRequest, current_admin=Depends(get_current_admin)):
    """Disable MFA (requires current TOTP code for confirmation)."""
    from backend.db.datastore import get_datastore

    totp_secret_enc = getattr(current_admin, "totp_secret_encrypted", None)
    if not getattr(current_admin, "mfa_enabled", False) or not totp_secret_enc:
        raise HTTPException(status_code=400, detail="MFA is not enabled on this account.")

    try:
        secret = _decrypt_totp_secret(totp_secret_enc, current_admin.id)
    except ValueError as e:
        logger.error(f"Could not decrypt TOTP secret for '{current_admin.username}': {e}")
        raise HTTPException(status_code=503, detail="MFA configuration is unreadable.")

    if not _verify_totp(secret, body.code):
        raise HTTPException(status_code=401, detail="Invalid TOTP code.")

    db = get_datastore()
    db.collection("admins").document(current_admin.id).update({
        "mfa_enabled": False,
        "totp_secret_encrypted": None,
    })
    from backend.db.cache import get_cache
    get_cache().invalidate_prefix("admins")

    # Dropping a second factor is a security downgrade — force every existing
    # session to re-authenticate under the weaker policy.
    bump_account_epoch(current_admin.username)

    return {"status": "mfa_disabled"}


# ── Password Management ────────────────────────────────────────

@router.post("/admins/{admin_id}/change-password")
async def change_password(
    admin_id: str,
    body: ChangePasswordRequest,
    current_admin=Depends(get_current_admin),
):
    """
    Change an admin's password with current-password re-verification.
    Admins can only change their own password unless they are superadmin.
    """
    from backend.db.repositories import AdminRepository
    from backend.db.datastore import get_datastore

    if current_admin.role != "admin" and current_admin.id != admin_id:
        raise HTTPException(status_code=403, detail="You can only change your own password.")

    admins = AdminRepository.get_all()
    target = next((a for a in admins if a.id == admin_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="Admin not found.")

    # Require current password for self-changes (prevent session hijack escalation)
    if current_admin.id == admin_id:
        if not AdminRepository.verify_password(body.current_password, target.password_hash):
            raise HTTPException(status_code=401, detail="Current password is incorrect.")

    if len(body.new_password) < 8:
        raise HTTPException(status_code=422, detail="New password must be at least 8 characters.")

    new_hash = AdminRepository.hash_password(body.new_password)
    get_datastore().collection("admins").document(admin_id).update({"password_hash": new_hash})
    from backend.db.cache import get_cache
    get_cache().invalidate_prefix("admins")

    # A password change is normally a response to compromise, so every token
    # issued before now stops working — including any the attacker holds.
    bump_account_epoch(target.username)

    return {"status": "password_changed", "sessions_revoked": True}


# ── Admin CRUD ────────────────────────────────────────────────

@router.get("/admins", response_model=list)
async def list_admins(current_admin=Depends(get_current_admin)):
    from backend.db.repositories import AdminRepository
    return AdminRepository.get_all()


@router.post("/admins", status_code=201)
async def create_admin(
    data: AdminCreate,
    current_admin: AdminModel = Depends(get_current_admin),
):
    """Create a new admin account (requires admin role)."""
    from backend.db.repositories import AdminRepository, EventRepository
    from backend.db.schemas import EventCreate, EventType, EventSeverity

    if current_admin.role != "admin":
        raise HTTPException(status_code=403, detail="Superadmin privilege required to create admin accounts.")

    existing = AdminRepository.get_by_username(data.username)
    if existing:
        raise HTTPException(status_code=400, detail="Username already exists")

    admin = AdminRepository.create(data)
    EventRepository.create(EventCreate(
        type=EventType.ADMIN_CREATED,
        details={"username": data.username, "created_by": current_admin.username},
        severity=EventSeverity.INFO,
    ))
    return admin


@router.delete("/admins/{admin_id}")
async def delete_admin(admin_id: str, current_admin=Depends(get_current_admin)):
    from backend.db.repositories import AdminRepository, EventRepository
    from backend.db.schemas import EventCreate, EventType, EventSeverity

    if current_admin.role != "admin":
        raise HTTPException(status_code=403, detail="Superadmin privilege required to delete admin accounts.")
    if current_admin.id == admin_id:
        raise HTTPException(status_code=400, detail="Cannot delete your own account")

    admins_list = AdminRepository.get_all()
    target = next((a for a in admins_list if a.id == admin_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="Admin not found")

    if not AdminRepository.delete(admin_id):
        raise HTTPException(status_code=404, detail="Admin not found")

    # Kill any live session belonging to the deleted account immediately,
    # rather than letting its access token run out its remaining lifetime.
    bump_account_epoch(target.username)

    EventRepository.create(EventCreate(
        type=EventType.ADMIN_DELETED,
        details={"admin_id": admin_id, "username": target.username, "deleted_by": current_admin.username},
        severity=EventSeverity.WARNING,
    ))
    return {"status": "deleted", "admin_id": admin_id}
