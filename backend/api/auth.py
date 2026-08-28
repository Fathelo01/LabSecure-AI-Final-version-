"""
LabSecure AI v2 — Authentication API
Admin login, token validation, and admin account management.
"""

import os
import logging
import jwt
from datetime import datetime, timedelta
from typing import Optional
import time
from collections import defaultdict
from fastapi import APIRouter, HTTPException, Depends, Request
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from pydantic import BaseModel

# Rate limiter for login attempts: max 5 failed attempts per 60s per IP
# ⚠️  LIMITATION: This in-memory store is local to each process. It is NOT
# shared across uvicorn workers (--workers N) or container replicas. In a
# multi-worker/multi-replica deployment, consider replacing this with a
# Redis-backed limiter (e.g., slowapi + redis) for true cross-process limiting.
_failed_attempts: dict[str, list[float]] = defaultdict(list)
_RATE_LIMIT_WINDOW = 60.0  # seconds
_MAX_FAILED_ATTEMPTS = 5


def _check_rate_limit(ip: str):
    now = time.time()
    _failed_attempts[ip] = [t for t in _failed_attempts[ip] if now - t < _RATE_LIMIT_WINDOW]
    if len(_failed_attempts[ip]) >= _MAX_FAILED_ATTEMPTS:
        retry_after = int(_RATE_LIMIT_WINDOW - (now - _failed_attempts[ip][0]))
        raise HTTPException(
            status_code=429,
            detail=f"Too many failed login attempts. Please wait {max(1, retry_after)} seconds before trying again.",
            headers={"Retry-After": str(max(1, retry_after))},
        )


def _record_failed_attempt(ip: str):
    _failed_attempts[ip].append(time.time())


def _clear_failed_attempts(ip: str):
    if ip in _failed_attempts:
        del _failed_attempts[ip]


from backend.db.schemas import AdminCreate, AdminModel, EventCreate, EventType, EventSeverity
from backend.db.repositories import AdminRepository, EventRepository, UserRepository
from backend.config import get_config

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/auth", tags=["Auth"])

# JWT Configuration
_sec_config = get_config("security")
JWT_SECRET = os.environ.get("LABSECURE_JWT_SECRET") or _sec_config.get("jwt_secret", "DEV_SECRET_KEY_CHANGE_ME_IN_PROD")
JWT_ALGORITHM = _sec_config.get("jwt_algorithm", "HS256")
JWT_EXPIRATION_HOURS = int(_sec_config.get("jwt_expiration_hours", 24))

if JWT_SECRET == "DEV_SECRET_KEY_CHANGE_ME_IN_PROD":
    logger.warning("⚠️ Using default insecure JWT_SECRET. Set LABSECURE_JWT_SECRET environment variable for production.")

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login")

class Token(BaseModel):
    access_token: str
    token_type: str
    role: str

class AdminLogin(BaseModel):
    username: str
    password: str

class TokenData(BaseModel):
    username: Optional[str] = None


class MeResponse(BaseModel):
    id: Optional[str] = None
    username: str
    role: str
    user_id: Optional[str] = None
    created_at: Optional[datetime] = None


def _resolve_teacher_user_id(username: str) -> Optional[str]:
    """Map a teacher login username to the linked User record id."""
    uname = username.strip().lower()
    if not uname:
        return None
    for user in UserRepository.get_all():
        role = user.role.value if hasattr(user.role, "value") else str(user.role or "")
        if role.lower() != "teacher":
            continue
        if user.name and user.name.strip().lower() == uname:
            return user.id
    return None

def create_access_token(data: dict):
    to_encode = data.copy()
    from datetime import timezone
    expire = datetime.now(timezone.utc) + timedelta(hours=JWT_EXPIRATION_HOURS)
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, JWT_SECRET, algorithm=JWT_ALGORITHM)

async def get_current_admin(token: str = Depends(oauth2_scheme)) -> AdminModel:
    credentials_exception = HTTPException(
        status_code=401,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        username: str = payload.get("sub")
        if username is None:
            raise credentials_exception
        token_data = TokenData(username=username)
    except jwt.PyJWTError:
        raise credentials_exception

    admin = AdminRepository.get_by_username(token_data.username)
    if admin is None:
        raise credentials_exception
    return admin


# ── Endpoints ──────────────────────────────────────────

@router.post("/login", response_model=Token)
async def login(credentials: AdminLogin, request: Request):
    """Authenticate an admin and return a JWT token with brute-force rate limiting."""
    client_ip = request.client.host if request.client else "unknown"
    _check_rate_limit(client_ip)

    try:
        admin = AdminRepository.get_by_username(credentials.username)
    except FileNotFoundError as e:
        raise HTTPException(status_code=503, detail=str(e))
    except (AttributeError, RuntimeError):
        raise HTTPException(
            status_code=503,
            detail=(
                "Database not connected. Add firebase-service-account.json to the "
                "project root and restart the backend."
            ),
        )
    if not admin or not AdminRepository.verify_password(credentials.password, admin.password_hash):
        _record_failed_attempt(client_ip)
        EventRepository.create(EventCreate(
            type=EventType.ADMIN_LOGIN_FAILED,
            details={"username": credentials.username, "ip": client_ip},
            severity=EventSeverity.WARNING,
        ))
        raise HTTPException(status_code=401, detail="Incorrect username or password")

    _clear_failed_attempts(client_ip)
    access_token = create_access_token(data={"sub": admin.username, "role": admin.role})
    EventRepository.create(EventCreate(
        type=EventType.ADMIN_LOGIN,
        details={"username": admin.username, "role": admin.role, "ip": client_ip},
        severity=EventSeverity.INFO,
    ))
    return {"access_token": access_token, "token_type": "bearer", "role": admin.role}


@router.get("/me", response_model=MeResponse)
async def get_me(current_admin: AdminModel = Depends(get_current_admin)):
    """Return the currently authenticated account, with linked user id for teachers."""
    user_id = None
    if current_admin.role == "teacher":
        user_id = _resolve_teacher_user_id(current_admin.username)

    return MeResponse(
        id=current_admin.id,
        username=current_admin.username,
        role=current_admin.role,
        user_id=user_id,
        created_at=current_admin.created_at,
    )


@router.get("/admins", response_model=list[AdminModel])
async def list_admins(current_admin: AdminModel = Depends(get_current_admin)):
    """List all admin accounts (requires login)."""
    return AdminRepository.get_all()


@router.post("/admins", response_model=AdminModel, status_code=201)
async def create_admin(data: AdminCreate, current_admin: AdminModel = Depends(get_current_admin)):
    """Create a new admin account (requires admin role)."""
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
async def delete_admin(admin_id: str, current_admin: AdminModel = Depends(get_current_admin)):
    """Delete an admin account (requires admin role)."""
    if current_admin.role != "admin":
        raise HTTPException(status_code=403, detail="Superadmin privilege required to delete admin accounts.")

    if current_admin.id == admin_id:
        raise HTTPException(status_code=400, detail="Cannot delete your own account")
        
    admins_list = AdminRepository.get_all()
    admin_to_delete = next((a for a in admins_list if a.id == admin_id), None)
    if not admin_to_delete:
        raise HTTPException(status_code=404, detail="Admin not found")
        
    if not AdminRepository.delete(admin_id):
        raise HTTPException(status_code=404, detail="Admin not found")

    EventRepository.create(EventCreate(
        type=EventType.ADMIN_DELETED,
        details={"admin_id": admin_id, "username": admin_to_delete.username, "deleted_by": current_admin.username},
        severity=EventSeverity.WARNING,
    ))

    return {"status": "deleted", "admin_id": admin_id}
