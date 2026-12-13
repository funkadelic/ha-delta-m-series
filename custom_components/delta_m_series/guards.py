"""Plausibility checks for the energy counters, so one bad reading never reaches Home Assistant."""

import logging
import math
from datetime import datetime

from .const import LIFETIME_RATE_MARGIN, LIFETIME_SLACK_WH, RESTART_RISE_HOURS

_LOGGER = logging.getLogger(__name__)


class LifetimeGuard:
    """Accepts a lifetime reading only inside what the inverter could have produced since the last accepted one."""

    def __init__(self, rated_watts: int) -> None:
        self._rated_watts = rated_watts
        self._value: int | None = None
        self._at: datetime | None = None
        self._rejecting = False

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
        if low <= value <= high:
            self._value, self._at, self._rejecting = value, now, False
            return value
        if not self._rejecting:
            _LOGGER.warning("Ignoring lifetime energy reading %s Wh, expected %s to %.0f Wh", value, low, high)
            self._rejecting = True
        return self._value

    def _high(self, low: int, now: datetime) -> float:
        if self._at is not None:
            hours = max((now - self._at).total_seconds() / 3600, 0)
            return low + self._rated_watts * LIFETIME_RATE_MARGIN * hours + LIFETIME_SLACK_WH
        # Nothing accepted yet: a stored value gets the wide restart limit, a new entry has none.
        return low + self._rated_watts * RESTART_RISE_HOURS if self._value is not None else math.inf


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
