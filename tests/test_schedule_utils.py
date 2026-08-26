"""
Unit tests for schedule time window parsing and evaluation.
"""

from backend.db.schemas import ScheduleModel, DayTimeWindow
from backend.utils.schedule_utils import (
    get_schedule_window_for_day,
    is_user_authorized_to_unlock,
    get_attendance_status,
)


def test_get_schedule_window_default():
    schedule = ScheduleModel(
        name="Telematics Class",
        days=["monday", "wednesday"],
        start_time="09:00",
        end_time="11:00",
    )
    start, end = get_schedule_window_for_day(schedule, "monday")
    assert start == "09:00"
    assert end == "11:00"


def test_get_schedule_window_per_day_override():
    schedule = ScheduleModel(
        name="Lab Open Hours",
        days=["monday", "friday"],
        start_time="08:00",
        end_time="12:00",
        day_times={
            "friday": DayTimeWindow(start_time="13:00", end_time="17:00")
        },
    )
    # Default on Monday
    start_mon, end_mon = get_schedule_window_for_day(schedule, "monday")
    assert start_mon == "08:00"
    assert end_mon == "12:00"

    # Override on Friday
    start_fri, end_fri = get_schedule_window_for_day(schedule, "friday")
    assert start_fri == "13:00"
    assert end_fri == "17:00"


def test_is_user_authorized_to_unlock():
    schedule = ScheduleModel(
        name="Network Lab",
        days=["tuesday"],
        start_time="10:00",
        end_time="12:00",
        teacher_id="teacher_007",
        roles=["student"],
    )

    assert is_user_authorized_to_unlock("admin_user", "admin", schedule) is True
    assert is_user_authorized_to_unlock("teacher_007", "teacher", schedule) is True
    assert is_user_authorized_to_unlock("student_01", "student", schedule) is False


def test_get_attendance_status():
    schedule = ScheduleModel(
        name="Telematics 101",
        days=["monday"],
        start_time="08:00",
        end_time="10:00",
        roles=["student"],
        user_overrides=["guest_student_42"],
    )

    assert get_attendance_status("student_1", "student", schedule) == "present"
    assert get_attendance_status("guest_student_42", "guest", schedule) == "present"
    assert get_attendance_status("intruder_id", "visitor", schedule) == "not_enrolled"
    assert get_attendance_status(None, None, schedule) == "unknown"
