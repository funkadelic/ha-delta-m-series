"""Plausibility checks for the energy counters, so one bad reading never reaches Home Assistant."""

import logging
import math
from datetime import datetime

from .const import LIFETIME_RATE_MARGIN, LIFETIME_SLACK_WH, RESTART_CONFIRM_READS, RESTART_RISE_HOURS

_LOGGER = logging.getLogger(__name__)


class LifetimeGuard:
    """Accepts a lifetime reading the inverter could have produced since the last one, or a confirmed jump after a restart."""

    def __init__(self, rated_watts: int) -> None:
        self._rated_watts = rated_watts
        self._value: int | None = None
        self._at: datetime | None = None
        self._rejecting = False
        self._over: tuple[int, datetime] | None = None
        self._over_start = 0
        self._over_count = 0

    def seed(self, value: int) -> None:
        """Start from a stored value; no reading is accepted yet, so there is no time to count from."""
        self._value = value

    def check(self, value: int | None, now: datetime) -> int | None:
        """Return `value` if plausible, else the last accepted or stored one."""
        if value is None:
            return self._value
        # HA reads a total_increasing drop as a meter reset; one bad read would add the whole counter as new energy.
        low = self._value if self._value is not None else 1
        high = self._high(low, now)
        if low <= value <= high or self._confirmed(value, low, now):
            self._value, self._at, self._rejecting = value, now, False
            return value
        if not self._rejecting:
            _LOGGER.warning("Ignoring lifetime energy reading %s Wh, expected %s to %.0f Wh", value, low, high)
            self._rejecting = True
        return self._value

    def _high(self, low: int, now: datetime) -> float:
        if self._at is not None:
            return self._reachable(low, self._at, now)
        # Nothing accepted yet: a stored value gets the wide restart limit, a new entry has none.
        return low + self._rated_watts * RESTART_RISE_HOURS if self._value is not None else math.inf

    def _reachable(self, start: int, since: datetime, now: datetime) -> float:
        hours = max((now - since).total_seconds() / 3600, 0)
        return start + self._rated_watts * LIFETIME_RATE_MARGIN * hours + LIFETIME_SLACK_WH

    def _confirmed(self, value: int, low: int, now: datetime) -> bool:
        """Believe first readings above the limit once enough agree and the counter has moved; a stuck value never does."""
        if self._at is not None or value < low:
            self._over, self._over_count = None, 0
            return False
        agrees = self._over is not None and self._over[0] <= value <= self._reachable(*self._over, now)
        if not agrees:
            self._over_start, self._over_count = value, 0
        self._over, self._over_count = (value, now), self._over_count + 1
        if self._over_count < RESTART_CONFIRM_READS or value == self._over_start:
            return False
        _LOGGER.warning("Accepting lifetime energy reading %s Wh after %s readings that agree", value, self._over_count)
        return True


class TodayGuard:
    """Shows a drop in today's energy only once a second reading confirms it."""

    def __init__(self) -> None:
        self._value: int | None = None
        self._pending = False

    def seed(self, value: int) -> None:
        """Start from a stored value."""
        self._value = value

    def check(self, value: int | None) -> int | None:
        """Return `value`, or the last accepted one while a drop awaits confirmation."""
        if value is None:
            return self._value
        # Info level: the midnight reset triggers this every night.
        if self._value is not None and value < self._value and not self._pending:
            _LOGGER.info("Holding today's energy at %s Wh until a second reading confirms %s Wh", self._value, value)
            self._pending = True
            return self._value
        self._value, self._pending = value, False
        return value
