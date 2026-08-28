"""
LabSecure AI v2 — Pydantic Schema Models
Data models for all stored entities with validation and serialization.
"""

from datetime import datetime
from enum import Enum
from typing import Optional
from pydantic import BaseModel, Field, field_validator


# ── Enums ──────────────────────────────────────────────

class UserRole(str, Enum):
    STUDENT = "student"
    TEACHER = "teacher"
    EMPLOYEE = "employee"
    JANITOR = "janitor"
    SECURITY = "security"
    ADMIN = "admin"


def normalize_role(role: Optional[str | UserRole]) -> str:
    """Normalize a UserRole enum, string, or None into a clean lowercase string."""
    if role is None:
        return ""
    if hasattr(role, "value"):
        return str(role.value).lower().strip()
    return str(role).lower().strip()


class EventType(str, Enum):
    ACCESS_GRANTED = "access_granted"
    ACCESS_DENIED = "access_denied"
    UNKNOWN_FACE = "unknown_face"
    ROLE_CHANGE = "role_change"
    CAMERA_HEARTBEAT = "camera_heartbeat"
    EMERGENCY_LOCK = "emergency_lock"
    EMERGENCY_UNLOCK = "emergency_unlock"
    GUEST_REGISTERED = "guest_registered"
    GUEST_EXPIRED = "guest_expired"
    GUEST_REVOKED = "guest_revoked"
    ANOMALY_ALERT = "anomaly_alert"
    USER_CREATED = "user_created"
    USER_UPDATED = "user_updated"
    USER_DELETED = "user_deleted"
    CAMERA_ADDED = "camera_added"
    CAMERA_UPDATED = "camera_updated"
    CAMERA_DELETED = "camera_deleted"
    PERMISSION_GRANTED = "permission_granted"
    PERMISSION_UPDATED = "permission_updated"
    PERMISSION_REVOKED = "permission_revoked"
    SCHEDULE_CREATED = "schedule_created"
    SCHEDULE_UPDATED = "schedule_updated"
    SCHEDULE_DELETED = "schedule_deleted"
    ROOM_CREATED = "room_created"
    ROOM_UPDATED = "room_updated"
    ROOM_DELETED = "room_deleted"
    ADMIN_CREATED = "admin_created"
    ADMIN_DELETED = "admin_deleted"
    ADMIN_LOGIN = "admin_login"
    ADMIN_LOGIN_FAILED = "admin_login_failed"
    FACE_ENROLLED = "face_enrolled"
    GDPR_ERASURE = "gdpr_erasure"
    GDPR_EXPORT = "gdpr_export"
    BIOMETRIC_PURGED = "biometric_purged"
    CONSENT_RECORDED = "consent_recorded"
    DOOR_LOCKED = "door_locked"
    DOOR_UNLOCKED = "door_unlocked"
    SIM_CLOCK_SET = "sim_clock_set"
    SIM_CLOCK_RESET = "sim_clock_reset"


class EventSeverity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


# ── User ───────────────────────────────────────────────

class UserCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    student_id: str = Field(..., pattern=r"^\d{8}$")
    role: UserRole
    active: bool = True
    biometric_consent: bool = Field(False, description="Has user signed/agreed to the biometric disclosure?")
    consent_timestamp: Optional[datetime] = None
    consent_ip: Optional[str] = None
    consent_version: Optional[str] = Field(None, description="Version of the consent form signed, e.g. 'v1.2'")


class UserModel(BaseModel):
    id: Optional[str] = None
    name: str
    student_id: Optional[str] = None
    role: UserRole
    active: bool = True
    biometric_consent: bool = False
    consent_timestamp: Optional[datetime] = None
    consent_ip: Optional[str] = None
    consent_version: Optional[str] = None  # e.g. "v1.2" — version of privacy notice signed
    face_encoding_ref: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    @field_validator("role", mode="before")
    @classmethod
    def normalize_role(cls, v):
        if isinstance(v, str):
            return v.lower()
        return v

    model_config = {"extra": "ignore"}

    def to_document(self) -> dict:
        data = self.model_dump(exclude={"id"}, exclude_none=True)
        data["role"] = self.role.value
        if self.created_at:
            data["created_at"] = self.created_at
        if self.updated_at:
            data["updated_at"] = self.updated_at
        return data


class UserUpdate(BaseModel):
    name: Optional[str] = None
    student_id: Optional[str] = None
    role: Optional[UserRole] = None
    active: Optional[bool] = None
    biometric_consent: Optional[bool] = None
    consent_timestamp: Optional[datetime] = None


# ── Schedule ───────────────────────────────────────────

VALID_DAYS = {"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"}
TIME_PATTERN = r"^\d{2}:\d{2}$"


class DayTimeWindow(BaseModel):
    """Per-day class hours for a schedule."""
    start_time: str = Field(..., pattern=TIME_PATTERN)
    end_time: str = Field(..., pattern=TIME_PATTERN)


class ScheduleCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    days: list[str]
    start_time: str = Field(..., pattern=TIME_PATTERN)
    end_time: str = Field(..., pattern=TIME_PATTERN)
    # Optional per-day overrides: {"monday": {"start_time":"08:00","end_time":"10:00"}, ...}
    # When set for a day, that day's window is used instead of the global start/end.
    day_times: Optional[dict[str, DayTimeWindow]] = None
    roles: list[UserRole] = []
    user_overrides: list[str] = []
    room_id: Optional[str] = None
    teacher_id: Optional[str] = None   # The specific teacher who can unlock this door
    active: bool = True

    @field_validator("days")
    @classmethod
    def validate_days(cls, v):
        for day in v:
            if day.lower() not in VALID_DAYS:
                raise ValueError(f"Invalid day: {day}. Must be one of {VALID_DAYS}")
        return [d.lower() for d in v]

    @field_validator("day_times")
    @classmethod
    def validate_day_times(cls, v):
        if v is None:
            return v
        normalized: dict[str, DayTimeWindow] = {}
        for day, window in v.items():
            day_l = day.lower()
            if day_l not in VALID_DAYS:
                raise ValueError(f"Invalid day in day_times: {day}")
            if isinstance(window, DayTimeWindow):
                normalized[day_l] = window
            else:
                normalized[day_l] = DayTimeWindow.model_validate(window)
        return normalized


class ScheduleModel(BaseModel):
    id: Optional[str] = None
    name: str
    days: list[str]
    start_time: str
    end_time: str
    day_times: Optional[dict[str, DayTimeWindow]] = None
    roles: list[str] = []
    user_overrides: list[str] = []
    room_id: Optional[str] = None
    teacher_id: Optional[str] = None   # The specific teacher who can unlock this door
    active: bool = True

    model_config = {"extra": "ignore"}

    def to_document(self) -> dict:
        data = self.model_dump(exclude={"id"}, exclude_none=True)
        # Store day_times as plain dicts
        if data.get("day_times"):
            data["day_times"] = {
                day: (w if isinstance(w, dict) else w.model_dump() if hasattr(w, "model_dump") else w)
                for day, w in data["day_times"].items()
            }
        return data


class ScheduleUpdate(BaseModel):
    name: Optional[str] = None
    days: Optional[list[str]] = None
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    day_times: Optional[dict[str, DayTimeWindow]] = None
    roles: Optional[list[str]] = None
    user_overrides: Optional[list[str]] = None
    room_id: Optional[str] = None
    teacher_id: Optional[str] = None
    active: Optional[bool] = None

    @field_validator("day_times")
    @classmethod
    def validate_day_times(cls, v):
        if v is None:
            return v
        normalized: dict[str, DayTimeWindow] = {}
        for day, window in v.items():
            day_l = day.lower()
            if day_l not in VALID_DAYS:
                raise ValueError(f"Invalid day in day_times: {day}")
            if isinstance(window, DayTimeWindow):
                normalized[day_l] = window
            else:
                normalized[day_l] = DayTimeWindow.model_validate(window)
        return normalized


# ── Permission ─────────────────────────────────────────

class PermissionCreate(BaseModel):
    user_id: Optional[str] = None
    role: Optional[UserRole] = None
    # Which schedules this permission applies to.
    # Empty list = applies to ALL schedules/rooms.
    schedule_ids: list[str] = []
    # Can this subject unlock the door (turn the knob) for the covered schedules?
    can_unlock: bool = True
    # Can this subject enter outside their normal schedule window?
    can_access_outside_schedule: bool = False
    granted_by: str = "admin"


class PermissionModel(BaseModel):
    id: Optional[str] = None
    user_id: Optional[str] = None
    role: Optional[str] = None
    schedule_ids: list[str] = []
    can_unlock: bool = True
    can_access_outside_schedule: bool = False
    granted_by: str = ""
    created_at: Optional[datetime] = None

    model_config = {"extra": "ignore"}

    def to_document(self) -> dict:
        data = self.model_dump(exclude={"id"}, exclude_none=True)
        return data


class PermissionUpdate(BaseModel):
    schedule_ids: Optional[list[str]] = None
    can_unlock: Optional[bool] = None
    can_access_outside_schedule: Optional[bool] = None


# ── Guest ──────────────────────────────────────────────

class GuestCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    purpose: str = Field(..., min_length=1)
    sponsor_id: str
    valid_from: datetime
    valid_until: datetime
    biometric_consent: bool = Field(False, description="Has guest consented to biometric processing?")
    consent_timestamp: Optional[datetime] = None
    consent_ip: Optional[str] = None
    
    @field_validator("valid_until")
    @classmethod
    def validate_expiry(cls, v, info):
        if "valid_from" in info.data and v <= info.data["valid_from"]:
            raise ValueError("valid_until must be after valid_from")
        return v


class GuestModel(BaseModel):
    id: Optional[str] = None
    name: str
    purpose: str
    sponsor_id: str
    face_encoding_ref: Optional[str] = None
    valid_from: Optional[datetime] = None
    valid_until: Optional[datetime] = None
    revoked: bool = False
    biometric_consent: bool = False
    consent_timestamp: Optional[datetime] = None
    consent_ip: Optional[str] = None

    def to_document(self) -> dict:
        data = self.model_dump(exclude={"id"}, exclude_none=True)
        return data


# ── Event ──────────────────────────────────────────────

class EventCreate(BaseModel):
    type: EventType
    user_id: Optional[str] = None
    camera_id: str = ""
    details: dict = {}
    severity: EventSeverity = EventSeverity.INFO


class EventModel(BaseModel):
    id: Optional[str] = None
    type: str
    user_id: Optional[str] = None
    camera_id: str = ""
    details: dict = {}
    timestamp: Optional[datetime] = None
    # Real write time — keeps new access events at the top even when sim-clock
    # stamps use a demo hour/date.
    recorded_at: Optional[datetime] = None
    severity: str = "info"

    def to_document(self) -> dict:
        data = self.model_dump(exclude={"id"}, exclude_none=True)
        return data


# ── System State ───────────────────────────────────────

class SystemState(BaseModel):
    emergency_lock: bool = False
    emergency_activated_by: Optional[str] = None
    emergency_activated_at: Optional[datetime] = None


class EmergencyAction(BaseModel):
    activated_by: str = Field(..., min_length=1)


# ── Camera Health ──────────────────────────────────────

class CameraHealth(BaseModel):
    camera_id: str
    name: str
    type: str
    connected: bool = False
    fps: float = 0.0
    last_frame_time: Optional[datetime] = None
    ip_address: Optional[str] = None
    ping_ms: Optional[float] = None
    switch_port: Optional[int] = None


# ── Access Decision ────────────────────────────────────

class AccessDecision(BaseModel):
    granted: bool
    reason: str
    event_type: EventType
    user_id: Optional[str] = None
    user_name: Optional[str] = None
    role: Optional[str] = None
    liveness_score: float = 0.0
    confidence: float = 0.0
    # Which room the decision was made for, and which schedule authorized it.
    # Recorded so the audit trail states what was actually evaluated rather
    # than leaving the room implicit.
    room_id: Optional[str] = None
    schedule_id: Optional[str] = None
    # Short machine-readable code for dashboards and tests; `reason` stays
    # human-readable for the event log.
    code: Optional[str] = None


# ── Camera Config ──────────────────────────────────────

class CameraCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    type: str = Field(..., pattern=r"^(ip|webcam)$")
    enabled: bool = True
    ip: Optional[str] = None
    room_id: Optional[str] = None


class CameraModel(BaseModel):
    id: Optional[str] = None
    name: str
    type: str = "ip"
    enabled: bool = True
    ip: Optional[str] = None
    room_id: Optional[str] = None
    created_at: Optional[datetime] = None

    model_config = {"extra": "ignore"}


# ── NVR / DVR Schemas ───────────────────────────────────

class NvrProbeRequest(BaseModel):
    host: str = Field(..., description="NVR Host IP or domain")
    port: int = Field(554, ge=1, le=65535, description="RTSP port")
    username: Optional[str] = None
    password: Optional[str] = None
    brand: str = Field("generic", description="NVR brand preset (hikvision, dahua, uniview, reolink, axis, amcrest, hanwha, generic)")
    channels: int = Field(4, ge=1, le=64, description="Number of channels to scan")
    subtype: int = Field(0, ge=0, le=1, description="0 for mainstream (HD), 1 for substream (low-latency AI)")


class NvrChannelInfo(BaseModel):
    channel_number: int
    name: str
    rtsp_url: str
    display_url: str
    is_online: bool


class NvrProbeResponse(BaseModel):
    host: str
    brand: str
    total_scanned: int
    online_count: int
    channels: list[NvrChannelInfo]


class NvrChannelImport(BaseModel):
    channel_number: int
    name: str
    rtsp_url: str
    room_id: Optional[str] = None
    enabled: bool = True


class NvrImportRequest(BaseModel):
    channels: list[NvrChannelImport]


# ── Room ───────────────────────────────────────────────

class RoomCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    description: Optional[str] = None
    floor: Optional[str] = None


class RoomModel(BaseModel):
    id: Optional[str] = None
    name: str
    description: Optional[str] = None
    floor: Optional[str] = None
    created_at: Optional[datetime] = None

    model_config = {"extra": "ignore"}

    def to_document(self) -> dict:
        data = self.model_dump(exclude={"id"}, exclude_none=True)
        return data


class RoomUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    floor: Optional[str] = None


# ── Admin ─────────────────────────────────────────────

CURRENT_CONSENT_VERSION = "v1.0"  # Bump this whenever the privacy notice text changes


class AdminCreate(BaseModel):
    username: str = Field(..., min_length=3, max_length=50)
    password: str = Field(..., min_length=8, max_length=128)
    role: str = Field(default="admin")  # "admin" or "teacher"


class AdminModel(BaseModel):
    id: Optional[str] = None
    username: str
    password_hash: str
    role: str = "admin"  # "admin" or "teacher"
    mfa_enabled: bool = False
    totp_secret_encrypted: Optional[str] = None  # AES-256-GCM encrypted TOTP secret
    created_at: Optional[datetime] = None

    model_config = {"extra": "ignore"}

    def to_document(self) -> dict:
        data = self.model_dump(exclude={"id"}, exclude_none=True)
        return data
