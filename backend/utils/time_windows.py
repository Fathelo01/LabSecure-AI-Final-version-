"""
LabSecure AI v2 — Schedule Time Window Arithmetic

Schedules are authored as wall-clock "HH:MM" strings. Comparing those strings
directly works only for windows that stay inside one calendar day: the check
`"22:00" <= "23:30" <= "02:00"` is False, so a 22:00–02:00 evening lab window
never matches at any time of night.

This module does the arithmetic in minutes-since-midnight and treats a window
whose end is not after its start as crossing midnight, which is the only
reading that makes "22:00 to 02:00" mean what the person who typed it meant.
"""

import logging
from datetime import datetime, timedelta
from typing import Optional

logger = logging.getLogger(__name__)

MINUTES_PER_DAY = 24 * 60


def parse_hhmm(value: str) -> Optional[int]:
    """Convert 'HH:MM' to minutes since midnight, or None if unparseable."""
    if not value or not isinstance(value, str):
        return None
    parts = value.strip().split(":")
    if len(parts) != 2:
        return None
    try:
        hours, minutes = int(parts[0]), int(parts[1])
    except ValueError:
        return None
    if not (0 <= hours <= 23 and 0 <= minutes <= 59):
        return None
    return hours * 60 + minutes


def format_hhmm(minutes: int) -> str:
    """Convert minutes since midnight to 'HH:MM', wrapping past 24h."""
    minutes %= MINUTES_PER_DAY
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def crosses_midnight(start: str, end: str) -> bool:
    """True if the window wraps past midnight (end is at or before start)."""
    start_m, end_m = parse_hhmm(start), parse_hhmm(end)
    if start_m is None or end_m is None:
        return False
    return end_m <= start_m


def is_within_window(start: str, end: str, now: datetime) -> bool:
    """
    Is `now` inside the [start, end] wall-clock window?

    Windows are inclusive at both ends, matching the previous string-comparison
    behaviour for same-day windows. A window that wraps midnight matches when
    the time is at or after `start` OR at or before `end`.

    An unparseable window returns False — a schedule nobody can read must not
    silently authorize anyone.
    """
    start_m, end_m = parse_hhmm(start), parse_hhmm(end)
    if start_m is None or end_m is None:
        logger.warning(f"Unparseable schedule window {start!r}–{end!r}; treating as closed.")
        return False

    now_m = now.hour * 60 + now.minute

    if end_m > start_m:
        return start_m <= now_m <= end_m

    if end_m == start_m:
        # A zero-length window is a point in time, not a 24-hour pass.
        return now_m == start_m

    # Wraps midnight, e.g. 22:00–02:00.
    return now_m >= start_m or now_m <= end_m


def is_within_grace(end: str, grace_minutes: int, now: datetime) -> bool:
    """
    Is `now` after `end` but still inside the grace period that follows it?

    Done in minute arithmetic so a class ending at 23:45 with 30 minutes of
    grace correctly extends to 00:15 the next day. The previous implementation
    produced the string "24:15", which is not a valid time and compared wrong.
    """
    end_m = parse_hhmm(end)
    if end_m is None or grace_minutes <= 0:
        return False

    now_m = now.hour * 60 + now.minute
    # Distance forward from end to now, wrapping at midnight.
    elapsed = (now_m - end_m) % MINUTES_PER_DAY
    return 0 < elapsed <= grace_minutes


def window_duration_minutes(start: str, end: str) -> int:
    """Length of the window in minutes, accounting for a midnight crossing."""
    start_m, end_m = parse_hhmm(start), parse_hhmm(end)
    if start_m is None or end_m is None:
        return 0
    if end_m > start_m:
        return end_m - start_m
    if end_m == start_m:
        return 0
    return MINUTES_PER_DAY - start_m + end_m


def effective_day_for_window(start: str, end: str, now: datetime) -> str:
    """
    Which weekday's schedule entry does `now` belong to?

    For a window that crosses midnight, the small hours belong to the previous
    day's entry: at 01:00 on Tuesday, a "monday 22:00–02:00" schedule is still
    the one in effect. Returns a lowercase weekday name.
    """
    if not crosses_midnight(start, end):
        return now.strftime("%A").lower()

    end_m = parse_hhmm(end)
    now_m = now.hour * 60 + now.minute
    if end_m is not None and now_m <= end_m:
        return (now - timedelta(days=1)).strftime("%A").lower()
    return now.strftime("%A").lower()
