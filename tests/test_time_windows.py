"""
Tests for schedule time-window arithmetic.

Windows were previously compared as "HH:MM" strings, which silently broke every
schedule that crosses midnight and produced invalid times like "24:15" when a
grace period pushed past the end of the day.
"""

from datetime import datetime

import pytest

from backend.utils.time_windows import (
    parse_hhmm,
    format_hhmm,
    crosses_midnight,
    is_within_window,
    is_within_grace,
    window_duration_minutes,
    effective_day_for_window,
)


def at(hour: int, minute: int = 0, day: int = 28) -> datetime:
    """2026-08-28 is a Friday."""
    return datetime(2026, 8, day, hour, minute)


# ── Parsing ────────────────────────────────────────────────────

@pytest.mark.parametrize("value,expected", [
    ("00:00", 0), ("09:30", 570), ("23:59", 1439), (" 08:00 ", 480),
])
def test_parse_valid(value, expected):
    assert parse_hhmm(value) == expected


@pytest.mark.parametrize("value", ["24:00", "12:60", "-1:00", "abc", "", "8", "08:00:00", None, 800])
def test_parse_invalid_returns_none(value):
    assert parse_hhmm(value) is None


def test_format_wraps_past_midnight():
    assert format_hhmm(1455) == "00:15"   # 24:15 -> 00:15
    assert format_hhmm(0) == "00:00"
    assert format_hhmm(1439) == "23:59"


# ── Same-day windows keep their old behaviour ──────────────────

@pytest.mark.parametrize("hour,minute,expected", [
    (7, 59, False), (8, 0, True), (9, 0, True), (10, 0, True), (10, 1, False),
])
def test_same_day_window(hour, minute, expected):
    assert is_within_window("08:00", "10:00", at(hour, minute)) is expected


# ── Overnight windows now work ─────────────────────────────────

@pytest.mark.parametrize("hour,minute,expected", [
    (21, 59, False), (22, 0, True), (23, 30, True),
    (0, 30, True), (2, 0, True), (2, 1, False), (12, 0, False),
])
def test_overnight_window(hour, minute, expected):
    """A 22:00-02:00 evening lab previously matched at no time at all."""
    assert is_within_window("22:00", "02:00", at(hour, minute)) is expected


def test_crosses_midnight_detection():
    assert crosses_midnight("22:00", "02:00") is True
    assert crosses_midnight("08:00", "10:00") is False


def test_zero_length_window_is_not_an_all_day_pass():
    assert is_within_window("09:00", "09:00", at(9, 0)) is True
    assert is_within_window("09:00", "09:00", at(15, 0)) is False


@pytest.mark.parametrize("start,end", [("25:00", "02:00"), ("", "10:00"), ("abc", "x"), (None, "10:00")])
def test_unparseable_window_fails_closed(start, end):
    """A schedule nobody can parse must not authorize anyone."""
    assert is_within_window(start, end, at(12, 0)) is False


def test_window_duration():
    assert window_duration_minutes("08:00", "10:00") == 120
    assert window_duration_minutes("22:00", "02:00") == 240
    assert window_duration_minutes("09:00", "09:00") == 0


# ── Grace periods ──────────────────────────────────────────────

@pytest.mark.parametrize("hour,minute,expected", [
    (23, 44, False), (23, 45, False), (23, 46, True),
    (0, 10, True), (0, 15, True), (0, 16, False),
])
def test_grace_wraps_past_midnight(hour, minute, expected):
    """Regression: 23:45 + 30min produced the invalid string '24:15'."""
    assert is_within_grace("23:45", 30, at(hour, minute)) is expected


def test_grace_same_day():
    assert is_within_grace("10:00", 30, at(10, 15)) is True
    assert is_within_grace("10:00", 30, at(10, 31)) is False
    assert is_within_grace("10:00", 30, at(9, 59)) is False


def test_zero_grace_never_matches():
    assert is_within_grace("10:00", 0, at(10, 0)) is False


# ── Effective day ──────────────────────────────────────────────

def test_effective_day_same_day_window():
    assert effective_day_for_window("08:00", "10:00", at(9, 0)) == "friday"


def test_effective_day_overnight_belongs_to_previous_day():
    """At 01:00 Saturday, a 'friday 22:00-02:00' schedule is still in effect."""
    assert effective_day_for_window("22:00", "02:00", at(23, 30)) == "friday"
    assert effective_day_for_window("22:00", "02:00", at(1, 0, day=29)) == "friday"
