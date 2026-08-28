"""
LabSecure AI v2 — Access Control Engine
Validates access based on: Emergency State + Liveness + Schedule + Permissions + Guest Expiry.
"""

import logging
from datetime import datetime, timezone, timedelta
from typing import Optional

from backend.config import get_config
from backend.db.schemas import AccessDecision, EventType
from backend.db.repositories import (
    ScheduleRepository,
    PermissionRepository,
    GuestRepository,
    SystemStateRepository,
)
from backend.utils.sim_clock import sim_clock

logger = logging.getLogger(__name__)


class AccessController:
    """
    The single authority on whether someone may enter.

    Both callers go through this class: the vision pipeline (which records what
    was decided) and the door controller (which acts on it). They previously
    had separate implementations that applied different rules, so the audit
    trail did not describe what the doors actually did.

    Validation chain:
    1. Emergency lockdown → deny all (fails CLOSED if the state is unreadable)
    2. Liveness check → deny if spoofed
    3. Guest check → validate time window
    4. Schedule check → active schedule for this room, day, time, and role
    5. Permission overrides → scoped to the same room
    """

    def __init__(self):
        ac_config = get_config("access_control")
        self.guest_grace_period = timedelta(
            minutes=ac_config.get("guest_grace_period_minutes", 5)
        )
        # Whether a failed liveness check blocks a physical door, as opposed to
        # only being recorded. Defaults to enforcing: the product is sold as a
        # security control, so the safe default is to refuse. Operators running
        # cameras where the heuristic false-rejects can turn it off knowingly —
        # see the limitations in backend/vision/liveness.py.
        self.enforce_liveness = bool(ac_config.get("enforce_liveness_on_unlock", True))

    def validate(
        self,
        user_id: Optional[str],
        role: Optional[str],
        is_live: bool,
        liveness_score: float = 0.0,
        is_guest: bool = False,
        current_time: Optional[datetime] = None,
        room_id: Optional[str] = None,
    ) -> AccessDecision:
        """
        Evaluate access for a detected face.

        Args:
            user_id: Recognized user ID (None for unknown faces)
            role: User's role string
            is_live: Whether liveness check passed
            liveness_score: Confidence of liveness check
            is_guest: Whether this is a guest user
            current_time: Override for testing; defaults to the simulation clock
            room_id: Room being entered. Schedules and permissions are scoped to
                it. When None, only room-agnostic rules apply — pass it wherever
                the room is known, or room-level authorization is not enforced.

        Returns:
            AccessDecision with granted/denied status and reason
        """
        now = current_time or sim_clock.now()

        def deny(reason: str, code: str, event_type=EventType.ACCESS_DENIED, **kw) -> AccessDecision:
            return AccessDecision(
                granted=False, reason=reason, code=code, event_type=event_type,
                user_id=user_id, role=role, liveness_score=liveness_score,
                room_id=room_id, **kw,
            )

        # ── Step 1: Emergency Lockdown ─────────────────────
        # Fails CLOSED. If the lockdown flag cannot be read we must assume a
        # lockdown may be in force; granting access because the database blinked
        # would defeat the one control that exists for an active emergency.
        try:
            state = SystemStateRepository.get()
            emergency = bool(state.emergency_lock)
        except Exception as e:
            logger.error(f"Emergency state unreadable — denying access as a precaution: {e}")
            return deny(
                "Emergency lockdown state could not be verified — access denied",
                "emergency_unverifiable",
            )

        if emergency:
            return deny("Emergency lockdown is active — all access revoked", "emergency_lockdown")

        # ── Step 2: Unknown Face ───────────────────────────
        if user_id is None:
            return deny("Face not recognized", "unknown_face", event_type=EventType.UNKNOWN_FACE)

        # ── Step 3: Liveness Check ─────────────────────────
        if not is_live:
            return deny(
                "Liveness check failed — possible spoofing attempt", "liveness_failed"
            )

        # ── Step 4: Guest Expiry Check ─────────────────────
        if is_guest:
            return self._validate_guest(user_id, now, liveness_score, room_id)

        # ── Step 5: Schedule Check ─────────────────────────
        schedule = self._find_active_schedule(user_id, role, now, room_id)

        if schedule is not None:
            return AccessDecision(
                granted=True,
                reason="Access granted — within scheduled hours",
                code="in_schedule",
                event_type=EventType.ACCESS_GRANTED,
                user_id=user_id,
                role=role,
                liveness_score=liveness_score,
                room_id=room_id,
                schedule_id=schedule.id,
            )

        # ── Step 6: Permission Override ────────────────────
        if self._has_outside_schedule_permission(user_id, role, room_id):
            return AccessDecision(
                granted=True,
                reason="Access granted — outside schedule with permission override",
                code="permission_override",
                event_type=EventType.ACCESS_GRANTED,
                user_id=user_id,
                role=role,
                liveness_score=liveness_score,
                room_id=room_id,
            )

        # ── Denied: Outside schedule, no override ─────────
        return deny(
            "Access denied — outside scheduled hours and no permission override",
            "outside_schedule",
        )

    def authorize_unlock(
        self,
        room_id: str,
        user_id: Optional[str],
        role: Optional[str],
        is_live: bool,
        liveness_score: float = 0.0,
        user_name: Optional[str] = None,
        current_time: Optional[datetime] = None,
    ) -> AccessDecision:
        """
        Decide whether a door may actually be unlocked.

        This is the door-actuation entry point. It runs the same emergency,
        liveness and schedule checks as `validate()` — the unlock path used to
        skip emergency lockdown and liveness entirely — and then applies the
        additional question `validate` does not ask: whether this person has
        authority to *open* the door for the active schedule, not merely to be
        present during it.
        """
        from backend.utils.schedule_utils import (
            get_active_schedule,
            get_schedule_in_grace_period,
            is_user_authorized_to_unlock,
        )

        def deny(reason: str, code: str, event_type=EventType.ACCESS_DENIED, **kw) -> AccessDecision:
            return AccessDecision(
                granted=False, reason=reason, code=code, event_type=event_type,
                user_id=user_id, user_name=user_name, role=role,
                liveness_score=liveness_score, room_id=room_id, **kw,
            )

        # ── Emergency lockdown — fail closed ───────────────
        try:
            emergency = bool(SystemStateRepository.get().emergency_lock)
        except Exception as e:
            logger.error(f"Emergency state unreadable during unlock — refusing: {e}")
            return deny(
                "Emergency lockdown state could not be verified — door stays locked",
                "emergency_unverifiable",
            )

        if emergency:
            return deny(
                "Emergency lockdown is active — door stays locked", "emergency_lockdown"
            )

        # ── Active schedule for THIS room ──────────────────
        schedule = get_active_schedule(room_id) or get_schedule_in_grace_period(room_id)
        if schedule is None:
            return deny("No active schedule for this room right now", "no_schedule")

        # ── Recognized face ────────────────────────────────
        if user_id is None:
            return deny(
                "No recognised face at the door", "no_face", event_type=EventType.UNKNOWN_FACE,
                schedule_id=schedule.id,
            )

        # ── Liveness ───────────────────────────────────────
        if not is_live and self.enforce_liveness:
            return deny(
                "Liveness check failed — possible spoofing attempt",
                "liveness_failed",
                schedule_id=schedule.id,
            )
        if not is_live:
            # Enforcement disabled by configuration; make the risk visible in
            # the log rather than letting it pass silently.
            logger.warning(
                f"Liveness FAILED for {user_name or user_id} at room {room_id} but "
                "enforce_liveness_on_unlock is disabled — unlocking anyway."
            )

        # ── Authority to unlock ────────────────────────────
        if not is_user_authorized_to_unlock(user_id, role or "unknown", schedule):
            return deny(
                f"{user_name or user_id} is not authorised to unlock this door",
                "not_authorized",
                schedule_id=schedule.id,
            )

        return AccessDecision(
            granted=True,
            reason="Access granted — authorized to unlock during active schedule",
            code="authorized",
            event_type=EventType.ACCESS_GRANTED,
            user_id=user_id,
            user_name=user_name,
            role=role,
            liveness_score=liveness_score,
            room_id=room_id,
            schedule_id=schedule.id,
        )

    @staticmethod
    def _as_utc(value: datetime) -> datetime:
        """
        Normalise a datetime to UTC for comparison.

        A naive value is interpreted in the configured local zone, not stamped
        as UTC. Stamping local wall time as UTC was what gave expired guest
        passes an extra window equal to the local offset.
        """
        if value.tzinfo is None:
            return value.replace(tzinfo=sim_clock.tz).astimezone(timezone.utc)
        return value.astimezone(timezone.utc)

    def _validate_guest(
        self,
        guest_id: str,
        now: datetime,
        liveness_score: float,
        room_id: Optional[str] = None,
    ) -> AccessDecision:
        """Check guest access window."""
        try:
            guest = GuestRepository.get_by_id(guest_id)
            if guest is None:
                return AccessDecision(
                    granted=False,
                    reason="Guest record not found",
                    event_type=EventType.ACCESS_DENIED,
                    user_id=guest_id,
                    role="guest",
                    liveness_score=liveness_score,
                )

            if guest.revoked:
                return AccessDecision(
                    granted=False,
                    reason="Guest access has been revoked",
                    event_type=EventType.ACCESS_DENIED,
                    user_id=guest_id,
                    role="guest",
                    liveness_score=liveness_score,
                )

            if guest.valid_from and self._as_utc(now) < self._as_utc(guest.valid_from):
                return AccessDecision(
                    granted=False,
                    reason=f"Guest access not yet valid (starts {guest.valid_from})",
                    event_type=EventType.ACCESS_DENIED,
                    user_id=guest_id,
                    role="guest",
                    liveness_score=liveness_score,
                )

            if guest.valid_until:
                vu = guest.valid_until
                if isinstance(vu, str):
                    try:
                        vu = datetime.fromisoformat(vu.replace("Z", "+00:00"))
                    except Exception:
                        pass
                if isinstance(vu, datetime):
                    vu_utc = self._as_utc(vu)
                    now_utc = self._as_utc(now)
                    expiry_with_grace = vu_utc + self.guest_grace_period
                    if now_utc > expiry_with_grace:
                        return AccessDecision(
                            granted=False,
                            reason=f"Guest access expired at {guest.valid_until}",
                            event_type=EventType.GUEST_EXPIRED,
                            user_id=guest_id,
                            role="guest",
                            liveness_score=liveness_score,
                        )

            return AccessDecision(
                granted=True,
                reason="Guest access granted — within valid time window",
                event_type=EventType.ACCESS_GRANTED,
                user_id=guest_id,
                user_name=guest.name,
                role="guest",
                liveness_score=liveness_score,
            )
        except Exception as e:
            # Log the detail, but keep the internal error out of the audit
            # record and the UI. Fails closed.
            logger.error(f"Guest validation error for {guest_id}: {e}")
            return AccessDecision(
                granted=False,
                reason="Guest access could not be verified — access denied",
                code="guest_validation_error",
                event_type=EventType.ACCESS_DENIED,
                user_id=guest_id,
                role="guest",
                liveness_score=liveness_score,
                room_id=room_id,
            )

    def _find_active_schedule(
        self,
        user_id: str,
        role: Optional[str],
        now: datetime,
        room_id: Optional[str] = None,
    ):
        """
        Return the active schedule covering this user right now, or None.

        Scoped to `room_id` when one is given. Previously every active schedule
        was considered regardless of room, so a schedule for one room granted
        access at every other room in the building.
        """
        from backend.utils.schedule_utils import get_schedule_window_for_day
        from backend.utils.time_windows import is_within_window, effective_day_for_window

        try:
            schedules = ScheduleRepository.get_all(active_only=True)

            for schedule in schedules:
                # Room scoping. A schedule with no room_id is building-wide.
                if room_id is not None and schedule.room_id not in (None, room_id):
                    continue

                # For a window that crosses midnight, the small hours still
                # belong to the previous day's entry.
                probe_day = effective_day_for_window(
                    *get_schedule_window_for_day(schedule, now.strftime("%A").lower()), now
                )
                if probe_day not in [d.lower() for d in schedule.days]:
                    continue

                start_time, end_time = get_schedule_window_for_day(schedule, probe_day)
                if not is_within_window(start_time, end_time, now):
                    continue

                # Explicit per-user include
                if user_id in schedule.user_overrides:
                    return schedule

                # Role match
                if role and role in schedule.roles:
                    return schedule

                # No roles listed = applies to everyone
                if not schedule.roles:
                    return schedule

            return None
        except Exception as e:
            logger.error(f"Schedule check error: {e}")
            return None

    def _has_outside_schedule_permission(
        self, user_id: str, role: Optional[str], room_id: Optional[str] = None
    ) -> bool:
        """
        Check for an out-of-hours override covering this user and room.

        A permission carrying a `room_id` only applies to that room; one without
        is building-wide. The room was previously ignored, so any single
        out-of-hours override granted access everywhere.
        """
        def covers_room(perm) -> bool:
            perm_room = getattr(perm, "room_id", None)
            return perm_room is None or room_id is None or perm_room == room_id

        try:
            for perm in PermissionRepository.get_for_user(user_id):
                if perm.can_access_outside_schedule and covers_room(perm):
                    return True

            if role:
                for perm in PermissionRepository.get_for_role(role):
                    if perm.can_access_outside_schedule and covers_room(perm):
                        return True

            return False
        except Exception as e:
            logger.error(f"Permission check error: {e}")
            return False
