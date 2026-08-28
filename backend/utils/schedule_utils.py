"""
LabSecure AI v2 — Schedule Utilities
Helpers to find the active schedule for a room and check user authorization.
Uses the simulation clock for all time comparisons.
"""

import logging
from typing import Optional

from backend.db.repositories import ScheduleRepository
from backend.db.schemas import ScheduleModel
from backend.utils.sim_clock import sim_clock
from backend.utils.time_windows import (
    is_within_window,
    is_within_grace,
    effective_day_for_window,
)

logger = logging.getLogger(__name__)


def get_schedule_window_for_day(schedule: ScheduleModel, day: str) -> tuple[str, str]:
    """
    Return (start_time, end_time) for a specific weekday.
    Uses day_times[day] when present; otherwise falls back to global start/end.
    """
    day_l = (day or "").lower()
    day_times = getattr(schedule, "day_times", None) or {}
    window = day_times.get(day_l)
    if window is not None:
        start = window.start_time if hasattr(window, "start_time") else window.get("start_time")
        end = window.end_time if hasattr(window, "end_time") else window.get("end_time")
        if start and end:
            return start, end
    return schedule.start_time, schedule.end_time


def get_today_schedule_window(schedule: ScheduleModel) -> tuple[str, str]:
    """Return today's (start_time, end_time) for a schedule."""
    return get_schedule_window_for_day(schedule, sim_clock.today_day_name())


def get_active_schedule(room_id: str) -> Optional[ScheduleModel]:
    """
    Find the currently active schedule for a given room.
    A schedule is active if:
      - It is marked active
      - It has this room_id
      - Today's day is in its days list
      - Current time is between that day's start_time and end_time
    """
    now = sim_clock.now()
    today = sim_clock.today_day_name()

    schedules = ScheduleRepository.get_all(active_only=True)

    for schedule in schedules:
        if schedule.room_id != room_id:
            continue

        # A window that crosses midnight is still the previous day's entry
        # during the small hours, so resolve which day to test against.
        probe_day = effective_day_for_window(
            *get_schedule_window_for_day(schedule, today), now
        )
        if probe_day not in [d.lower() for d in schedule.days]:
            continue

        start_time, end_time = get_schedule_window_for_day(schedule, probe_day)
        if is_within_window(start_time, end_time, now):
            return schedule

    return None


def get_schedule_in_grace_period(room_id: str, grace_minutes: int = 30) -> Optional[ScheduleModel]:
    """
    Find a schedule that has ended but is still within the grace period.
    This is used to keep the door unlocked after the class ends.
    """
    now = sim_clock.now()
    today = sim_clock.today_day_name()

    schedules = ScheduleRepository.get_all(active_only=True)

    for schedule in schedules:
        if schedule.room_id != room_id:
            continue

        start_time, end_time = get_schedule_window_for_day(schedule, today)
        probe_day = effective_day_for_window(start_time, end_time, now)
        if probe_day not in [d.lower() for d in schedule.days]:
            continue

        start_time, end_time = get_schedule_window_for_day(schedule, probe_day)

        # Minute arithmetic that wraps at midnight. The previous version built
        # a string like "24:15" for a class ending at 23:45, which is not a
        # valid time and compared incorrectly.
        if is_within_grace(end_time, grace_minutes, now):
            return schedule

    return None


def is_user_authorized_to_unlock(user_id: str, user_role: str, schedule: ScheduleModel) -> bool:
    """
    Check if a user can UNLOCK the door for this schedule.

    Rules (evaluated in order):
      1. Admins and security can always unlock.
      2. If the schedule has a specific teacher_id, that teacher can unlock.
      3. Any permission entry with can_unlock=True that covers this user
         (by user_id or role) AND covers this schedule (empty schedule_ids
         means all schedules) grants unlock access.
      4. If no teacher_id is set, fall back to role-based check on schedule.roles.
    """
    # Rule 1 — always allow admins and security
    if user_role in ("admin", "security"):
        return True

    # Rule 2 — assigned teacher
    if schedule.teacher_id and user_id == schedule.teacher_id:
        return True

    # Rule 3 — check permissions table
    try:
        from backend.db.repositories import PermissionRepository
        perms = PermissionRepository.get_all()
        for perm in perms:
            if not perm.can_unlock:
                continue
            matches = (perm.user_id == user_id) or (
                perm.role and perm.role.lower() == user_role.lower()
            )
            if not matches:
                continue
            # Empty schedule_ids = applies to all schedules
            if not perm.schedule_ids or (schedule.id and schedule.id in perm.schedule_ids):
                return True
    except Exception as e:
        # A permissions lookup failure must not silently widen access; fall
        # through to the role check below rather than granting here.
        logger.warning(f"Permission lookup failed during unlock check: {e}")

    # Rule 4 — fall back to role-based
    if user_role in [r.lower() for r in schedule.roles]:
        if user_role in ("teacher", "employee"):
            return True

    return False


def get_attendance_status(user_id: Optional[str], user_role: Optional[str], schedule: ScheduleModel) -> str:
    """
    Determine attendance status for someone entering:
      - "present" — enrolled in this class (in user_overrides or role matches)
      - "not_enrolled" — recognized user but not in this class's roster
      - "unknown" — face not recognized at all
    """
    if user_id is None:
        return "unknown"

    if user_id in schedule.user_overrides:
        return "present"

    if user_role and user_role.lower() in [r.lower() for r in schedule.roles]:
        return "present"

    if schedule.teacher_id and user_id == schedule.teacher_id:
        return "present"

    return "not_enrolled"


def get_next_schedule_today(room_id: str) -> Optional[tuple[ScheduleModel, str]]:
    """
    The next schedule for this room later today, as (schedule, start_time).

    "No active schedule" on its own is a confusing thing to show at 10:38 when
    a class runs at 16:00 — it reads as if the schedule is missing rather than
    simply not started. Returns None when nothing further is scheduled today.
    """
    from backend.utils.time_windows import parse_hhmm

    now = sim_clock.now()
    today = sim_clock.today_day_name()
    now_minutes = now.hour * 60 + now.minute

    upcoming: list[tuple[int, ScheduleModel, str]] = []
    for schedule in ScheduleRepository.get_all(active_only=True):
        if schedule.room_id != room_id:
            continue
        if today not in [d.lower() for d in schedule.days]:
            continue

        start_time, _end = get_schedule_window_for_day(schedule, today)
        start_minutes = parse_hhmm(start_time)
        if start_minutes is None or start_minutes <= now_minutes:
            continue
        upcoming.append((start_minutes, schedule, start_time))

    if not upcoming:
        return None

    upcoming.sort(key=lambda item: item[0])
    _minutes, schedule, start_time = upcoming[0]
    return schedule, start_time
