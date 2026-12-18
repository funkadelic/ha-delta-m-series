"""Remember the outages in which the inverter kept producing while nothing was read."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from homeassistant.util import dt as dt_util

from .const import GAP_MIN_SECONDS, GAP_MIN_WH, GAP_SETTLE_SECONDS
from .power_curve import CURVE_SPAN


@dataclass(frozen=True)
class Gap:
    """Two good readings of lifetime energy with an outage between them."""

    start: datetime
    end: datetime
    start_wh: int
    end_wh: int
    tries: int = 0  # failed fills so far

    @property
    def missed_wh(self) -> int:
        return self.end_wh - self.start_wh

    @property
    def span(self) -> str:
        """The start and end in local time, for log lines and the repair issue."""
        start, end = (dt_util.as_local(when).isoformat(sep=" ", timespec="seconds") for when in (self.start, self.end))
        return f"from {start} to {end}"


class GapTracker:
    """Turns lifetime readings into gaps, and holds each until it is filled."""

    def __init__(self) -> None:
        self.last: tuple[datetime, int] | None = None  # the newest accepted reading
        self._gaps: list[Gap] = []

    def note(self, value: int, now: datetime) -> None:
        """Take an accepted reading, or the one stored before a restart with the time it was read."""
        if self.last is not None:
            at, before = self.last
            if now - at > timedelta(seconds=GAP_MIN_SECONDS) and value - before >= GAP_MIN_WH:
                self._gaps.append(Gap(at, now, before, value))
        self.last = (now, value)

    def doubt(self) -> None:
        """A reading was rejected: the inverter did answer, so the time since the last one is no outage."""
        self.last = None

    def expired(self, now: datetime) -> list[Gap]:
        """Drop and return the gaps that the inverter's curve no longer covers."""
        gaps = [gap for gap in self._gaps if gap.start < now - CURVE_SPAN]
        self._gaps = [gap for gap in self._gaps if gap not in gaps]
        return gaps

    def settled(self, now: datetime) -> list[Gap]:
        """Gaps old enough that Home Assistant has written its own statistics for them."""
        return [gap for gap in self._gaps if now - gap.end >= timedelta(seconds=GAP_SETTLE_SECONDS)]

    @property
    def pending(self) -> tuple[Gap, ...]:
        return tuple(self._gaps)

    def filled(self, gaps: list[Gap], again: list[Gap]) -> None:
        """Drop the gaps a fill took, holding again those worth another try."""
        self._gaps = [gap for gap in self._gaps if gap not in gaps] + again

    def restore(self, gaps: list[Gap]) -> None:
        """Hold the gaps stored before a restart."""
        self._gaps += gaps
