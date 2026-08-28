"""
Regression tests for the access-control hardening pass.

Defects covered:
  • the door-unlock path skipped emergency lockdown and liveness entirely
  • emergency lockdown failed OPEN when the state could not be read
  • schedules and permissions were not scoped to a room
  • expired guest passes stayed valid for the length of the local UTC offset
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from backend.core.access_control import AccessController
from backend.db.schemas import EventType
from backend.utils.sim_clock import sim_clock


@pytest.fixture
def controller():
    return AccessController()


def schedule(sid="sch_1", room_id="room_a", days=None, start="08:00", end="18:00",
             roles=None, overrides=None, teacher_id=None):
    return SimpleNamespace(
        id=sid, name=f"Schedule {sid}", room_id=room_id,
        days=days or ["monday", "tuesday", "wednesday", "thursday", "friday"],
        start_time=start, end_time=end, day_times=None,
        roles=roles if roles is not None else ["student"],
        user_overrides=overrides or [], teacher_id=teacher_id, active=True,
    )


def permission(user_id=None, role=None, outside=True, room_id=None):
    return SimpleNamespace(
        user_id=user_id, role=role, can_access_outside_schedule=outside,
        can_unlock=True, schedule_ids=[], room_id=room_id,
    )


def state(emergency=False):
    return SimpleNamespace(emergency_lock=emergency)


FRIDAY_NOON = datetime(2026, 8, 28, 12, 0, tzinfo=timezone.utc)


# ── Emergency lockdown ─────────────────────────────────────────

def test_emergency_lockdown_denies(controller):
    with patch("backend.core.access_control.SystemStateRepository.get", return_value=state(True)):
        d = controller.validate("u1", "student", is_live=True, room_id="room_a")
    assert d.granted is False
    assert d.code == "emergency_lockdown"


def test_emergency_check_fails_closed_when_unreadable(controller):
    """
    Regression: the lookup was wrapped in try/except that logged a warning and
    fell through to the grant path, so a database blip during a real emergency
    let people in.
    """
    with patch("backend.core.access_control.SystemStateRepository.get",
               side_effect=ConnectionError("datastore unreachable")):
        d = controller.validate("u1", "student", is_live=True, room_id="room_a")

    assert d.granted is False
    assert d.code == "emergency_unverifiable"


def test_unlock_respects_emergency_lockdown(controller):
    """Regression: knock_door never consulted the lockdown flag at all."""
    with patch("backend.core.access_control.SystemStateRepository.get", return_value=state(True)):
        d = controller.authorize_unlock(
            room_id="room_a", user_id="u1", role="admin", is_live=True,
        )
    assert d.granted is False
    assert d.code == "emergency_lockdown"


def test_unlock_fails_closed_when_emergency_unreadable(controller):
    with patch("backend.core.access_control.SystemStateRepository.get",
               side_effect=RuntimeError("boom")):
        d = controller.authorize_unlock(
            room_id="room_a", user_id="u1", role="admin", is_live=True,
        )
    assert d.granted is False
    assert d.code == "emergency_unverifiable"


# ── Liveness on the door path ──────────────────────────────────

def test_unlock_denies_spoofed_face(controller):
    """Regression: a failed liveness check did not stop the door opening."""
    controller.enforce_liveness = True
    with patch("backend.core.access_control.SystemStateRepository.get", return_value=state(False)), \
         patch("backend.utils.schedule_utils.get_active_schedule", return_value=schedule()):
        d = controller.authorize_unlock(
            room_id="room_a", user_id="u1", role="admin", is_live=False, liveness_score=0.1,
        )
    assert d.granted is False
    assert d.code == "liveness_failed"


def test_unlock_allows_spoof_when_enforcement_disabled(controller):
    """The escape hatch works, and is opt-in rather than the default."""
    controller.enforce_liveness = False
    with patch("backend.core.access_control.SystemStateRepository.get", return_value=state(False)), \
         patch("backend.utils.schedule_utils.get_active_schedule", return_value=schedule()), \
         patch("backend.utils.schedule_utils.is_user_authorized_to_unlock", return_value=True):
        d = controller.authorize_unlock(
            room_id="room_a", user_id="u1", role="admin", is_live=False,
        )
    assert d.granted is True


def test_liveness_enforcement_defaults_on():
    assert AccessController().enforce_liveness is True


# ── Room scoping ───────────────────────────────────────────────

def test_schedule_for_another_room_does_not_grant_access(controller):
    """Regression: every active schedule was considered, ignoring room_id."""
    other_room = schedule(sid="sch_b", room_id="room_b", roles=["student"])

    with patch("backend.core.access_control.SystemStateRepository.get", return_value=state(False)), \
         patch("backend.core.access_control.ScheduleRepository.get_all", return_value=[other_room]), \
         patch("backend.core.access_control.PermissionRepository.get_for_user", return_value=[]), \
         patch("backend.core.access_control.PermissionRepository.get_for_role", return_value=[]):
        d = controller.validate(
            "u1", "student", is_live=True, room_id="room_a", current_time=FRIDAY_NOON,
        )

    assert d.granted is False
    assert d.code == "outside_schedule"


def test_schedule_for_the_right_room_grants_access(controller):
    with patch("backend.core.access_control.SystemStateRepository.get", return_value=state(False)), \
         patch("backend.core.access_control.ScheduleRepository.get_all",
               return_value=[schedule(room_id="room_a", roles=["student"])]):
        d = controller.validate(
            "u1", "student", is_live=True, room_id="room_a", current_time=FRIDAY_NOON,
        )

    assert d.granted is True
    assert d.code == "in_schedule"
    assert d.room_id == "room_a"
    assert d.schedule_id == "sch_1"


def test_building_wide_schedule_applies_everywhere(controller):
    """A schedule with no room_id is intentionally building-wide."""
    with patch("backend.core.access_control.SystemStateRepository.get", return_value=state(False)), \
         patch("backend.core.access_control.ScheduleRepository.get_all",
               return_value=[schedule(room_id=None, roles=["student"])]):
        d = controller.validate(
            "u1", "student", is_live=True, room_id="room_z", current_time=FRIDAY_NOON,
        )
    assert d.granted is True


def test_permission_override_is_room_scoped(controller):
    """Regression: any out-of-hours override granted access in every room."""
    other_room_perm = permission(user_id="u1", outside=True, room_id="room_b")

    with patch("backend.core.access_control.SystemStateRepository.get", return_value=state(False)), \
         patch("backend.core.access_control.ScheduleRepository.get_all", return_value=[]), \
         patch("backend.core.access_control.PermissionRepository.get_for_user",
               return_value=[other_room_perm]), \
         patch("backend.core.access_control.PermissionRepository.get_for_role", return_value=[]):
        d = controller.validate(
            "u1", "student", is_live=True, room_id="room_a", current_time=FRIDAY_NOON,
        )

    assert d.granted is False


def test_permission_override_applies_in_its_own_room(controller):
    own_room_perm = permission(user_id="u1", outside=True, room_id="room_a")

    with patch("backend.core.access_control.SystemStateRepository.get", return_value=state(False)), \
         patch("backend.core.access_control.ScheduleRepository.get_all", return_value=[]), \
         patch("backend.core.access_control.PermissionRepository.get_for_user",
               return_value=[own_room_perm]), \
         patch("backend.core.access_control.PermissionRepository.get_for_role", return_value=[]):
        d = controller.validate(
            "u1", "student", is_live=True, room_id="room_a", current_time=FRIDAY_NOON,
        )

    assert d.granted is True
    assert d.code == "permission_override"


# ── Overnight schedules through the controller ─────────────────

def test_overnight_schedule_grants_access_after_midnight(controller):
    """A 22:00-02:00 lab must admit people at 00:30 on the following date."""
    night = schedule(room_id="room_a", days=["friday"], start="22:00", end="02:00",
                     roles=["student"])
    saturday_0030 = datetime(2026, 8, 29, 0, 30, tzinfo=timezone.utc)

    with patch("backend.core.access_control.SystemStateRepository.get", return_value=state(False)), \
         patch("backend.core.access_control.ScheduleRepository.get_all", return_value=[night]):
        d = controller.validate(
            "u1", "student", is_live=True, room_id="room_a", current_time=saturday_0030,
        )

    assert d.granted is True


# ── Guest expiry timezone correctness ──────────────────────────

def test_expired_guest_is_denied_not_given_the_utc_offset(controller):
    """
    Regression: naive local time was stamped as UTC, so an expired pass kept
    working for as long as the local offset (four hours in UTC-4).
    """
    now_utc = datetime.now(timezone.utc)
    expired = SimpleNamespace(
        id="g1", name="Visitor", revoked=False,
        valid_from=now_utc - timedelta(hours=8),
        # Expired an hour ago — well beyond the 5-minute grace, but inside the
        # window the old bug would have wrongly allowed.
        valid_until=now_utc - timedelta(hours=1),
    )

    with patch("backend.core.access_control.SystemStateRepository.get", return_value=state(False)), \
         patch("backend.core.access_control.GuestRepository.get_by_id", return_value=expired):
        d = controller.validate(
            "g1", "guest", is_live=True, is_guest=True,
            room_id="room_a", current_time=sim_clock.now(),
        )

    assert d.granted is False
    assert d.event_type == EventType.GUEST_EXPIRED


def test_valid_guest_is_admitted(controller):
    now_utc = datetime.now(timezone.utc)
    guest = SimpleNamespace(
        id="g1", name="Visitor", revoked=False,
        valid_from=now_utc - timedelta(hours=1),
        valid_until=now_utc + timedelta(hours=1),
    )

    with patch("backend.core.access_control.SystemStateRepository.get", return_value=state(False)), \
         patch("backend.core.access_control.GuestRepository.get_by_id", return_value=guest):
        d = controller.validate(
            "g1", "guest", is_live=True, is_guest=True,
            room_id="room_a", current_time=sim_clock.now(),
        )

    assert d.granted is True


def test_revoked_guest_is_denied(controller):
    now_utc = datetime.now(timezone.utc)
    guest = SimpleNamespace(
        id="g1", name="Visitor", revoked=True,
        valid_from=now_utc - timedelta(hours=1),
        valid_until=now_utc + timedelta(hours=1),
    )

    with patch("backend.core.access_control.SystemStateRepository.get", return_value=state(False)), \
         patch("backend.core.access_control.GuestRepository.get_by_id", return_value=guest):
        d = controller.validate(
            "g1", "guest", is_live=True, is_guest=True, room_id="room_a",
        )

    assert d.granted is False


def test_guest_lookup_failure_fails_closed_without_leaking_the_error(controller):
    with patch("backend.core.access_control.SystemStateRepository.get", return_value=state(False)), \
         patch("backend.core.access_control.GuestRepository.get_by_id",
               side_effect=RuntimeError("internal datastore detail")):
        d = controller.validate(
            "g1", "guest", is_live=True, is_guest=True, room_id="room_a",
        )

    assert d.granted is False
    assert "internal datastore detail" not in d.reason


# ── The clock ──────────────────────────────────────────────────

def test_sim_clock_is_timezone_aware():
    """A naive clock is what produced the guest-expiry skew."""
    assert sim_clock.now().tzinfo is not None
