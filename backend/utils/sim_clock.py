"""
LabSecure AI v2 — Simulation Clock
A global clock override for demo/testing. All schedule and door logic
calls sim_clock.now() instead of datetime.now() so the presenter can
set any day/time and walk through the full access-control flow live.
"""

import logging
import os
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from typing import Optional

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/sim-clock", tags=["Simulation Clock"])


def _load_timezone() -> ZoneInfo:
    """
    Resolve the deployment timezone from config, falling back to UTC.

    Schedules are authored in local wall-clock time but stored timestamps are
    in UTC. Anchoring the clock to a real zone is what lets the two
    be compared correctly.
    """
    from backend.config import get_config

    name = "UTC"
    try:
        name = get_config("timezone") or "UTC"
    except Exception as e:
        logger.warning(f"Could not read timezone from config ({e}); using UTC.")

    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as e:
        logger.error(
            "=" * 70 + "\n"
            f"  TIMEZONE {name!r} COULD NOT BE RESOLVED ({e}).\n"
            "  Falling back to UTC — every schedule will be evaluated at the\n"
            "  wrong hour if your deployment is not actually on UTC.\n\n"
            "  On Windows this means the `tzdata` package is missing:\n"
            "      pip install tzdata\n"
            + "=" * 70
        )
        return ZoneInfo("UTC")


class _SimClock:
    """Singleton simulation clock."""

    def __init__(self):
        self._override: Optional[datetime] = None
        self._day_override: Optional[str] = None  # e.g. "monday"
        self._tz: Optional[ZoneInfo] = None

    @property
    def tz(self) -> ZoneInfo:
        if self._tz is None:
            self._tz = _load_timezone()
        return self._tz

    def now(self) -> datetime:
        """
        Return the current time as a timezone-aware datetime in the configured
        zone.

        This is deliberately aware rather than naive. When it was naive, callers
        that needed UTC did `now.replace(tzinfo=utc)`, which relabels local wall
        time as UTC and skews every comparison against a stored UTC timestamp by
        the local offset — four hours of extra life on expired guest passes in
        UTC-4.
        """
        if self._override is not None:
            return self._override
        return datetime.now(self.tz)

    def today_day_name(self) -> str:
        """Return lowercase weekday name (e.g. 'monday')."""
        if self._day_override is not None:
            return self._day_override
        return self.now().strftime("%A").lower()

    def set(self, date_str: str, hour: int, minute: int):
        """
        Override the clock to a specific local date + time.

        The override is anchored to the configured zone, so the presenter sees
        the wall-clock hour they typed while stored UTC timestamps still compare
        correctly against it.
        """
        self._override = datetime.strptime(date_str, "%Y-%m-%d").replace(
            hour=hour, minute=minute, second=0, microsecond=0, tzinfo=self.tz,
        )
        self._day_override = self._override.strftime("%A").lower()
        logger.info(f"Simulation clock set to {date_str} {self._day_override} {hour:02d}:{minute:02d}")

    def reset(self):
        """Revert to real system time."""
        self._override = None
        self._day_override = None
        logger.info("Simulation clock reset to real time")

    @property
    def is_overridden(self) -> bool:
        return self._override is not None

    def to_dict(self) -> dict:
        now = self.now()
        return {
            "current_time": now.isoformat(),
            "date": now.strftime("%Y-%m-%d"),
            "day": self.today_day_name(),
            "hour": now.hour,
            "minute": now.minute,
            "is_simulated": self.is_overridden,
        }


# Global singleton
sim_clock = _SimClock()


# ── API Endpoints ─────────────────────────────────────

class SetClockRequest(BaseModel):
    date: str      # e.g. "2026-03-24"
    hour: int      # 0-23
    minute: int    # 0-59


async def _current_admin_dep(request: Request):
    """
    Authenticate the caller as an admin.

    `backend.api.auth` is imported lazily: it reaches the repository layer,
    which imports this module, so a module-level import would be circular.
    """
    from backend.api.auth import get_current_admin, oauth2_scheme

    token = await oauth2_scheme(request)
    return await get_current_admin(token)


def _require_simulation_enabled():
    """
    Guard for the clock-override endpoints.

    Moving the clock changes which schedules are active, and therefore which
    doors open — it is an authorization-affecting operation, not a UI toggle.
    It is refused outright unless simulation mode has been deliberately enabled,
    so a production deployment cannot have its effective time shifted by anyone
    who reaches the API.
    """
    if os.environ.get("ENABLE_SIM_CLOCK", "").lower() not in ("1", "true", "yes"):
        raise HTTPException(
            status_code=403,
            detail=(
                "Clock simulation is disabled. Set ENABLE_SIM_CLOCK=true to enable it "
                "in a demo or test environment — never in production."
            ),
        )


@router.get("/")
def get_clock(current_admin=Depends(_current_admin_dep)):
    """Get current simulation clock state (requires authentication)."""
    return sim_clock.to_dict()


@router.post("/set")
def set_clock(
    data: SetClockRequest,
    _guard=Depends(_require_simulation_enabled),
    current_admin=Depends(_current_admin_dep),
):
    """Override the simulation clock to a specific date + time (admin, sim mode only)."""
    sim_clock.set(data.date, data.hour, data.minute)
    try:
        from backend.db.repositories import EventRepository
        from backend.db.schemas import EventCreate, EventType, EventSeverity
        EventRepository.create(EventCreate(
            type=EventType.SIM_CLOCK_SET,
            details={"date": data.date, "hour": data.hour, "minute": data.minute},
            severity=EventSeverity.INFO,
        ))
    except Exception as e:
        logger.warning(f"Failed to log sim-clock set: {e}")
    return {"status": "set", **sim_clock.to_dict()}


@router.post("/reset")
def reset_clock(
    _guard=Depends(_require_simulation_enabled),
    current_admin=Depends(_current_admin_dep),
):
    """Reset simulation clock to real system time."""
    sim_clock.reset()
    try:
        from backend.db.repositories import EventRepository
        from backend.db.schemas import EventCreate, EventType, EventSeverity
        EventRepository.create(EventCreate(
            type=EventType.SIM_CLOCK_RESET,
            details={},
            severity=EventSeverity.INFO,
        ))
    except Exception as e:
        logger.warning(f"Failed to log sim-clock reset: {e}")
    return {"status": "reset", **sim_clock.to_dict()}
