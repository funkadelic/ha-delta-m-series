"""Decode the power curve stored in the inverter: one sample in watts every 5 minutes."""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Final

from .protocol import ProtocolError

SAMPLE_INTERVAL: Final = timedelta(minutes=5)


def decode_curve(replies: Iterable[bytes], count: int) -> list[int]:
    """Join the data of consecutive replies into count samples, oldest first."""
    data = b"".join(replies)
    if len(data) != 2 * count:
        raise ProtocolError(f"power curve has {len(data)} bytes, expected {2 * count}")
    return [int.from_bytes(data[start : start + 2], "big") for start in range(0, len(data), 2)]


def hourly_energy(samples: Sequence[int], end: datetime) -> dict[datetime, float]:
    """Wh per UTC hour, with the last sample taken at end (time zone aware).

    The inverter sends no times, so energy near an hour's edge can land in its neighbor.
    """
    hours: defaultdict[datetime, float] = defaultdict(float)
    middle = end.astimezone(UTC) - SAMPLE_INTERVAL * (len(samples) - 0.5)  # each sample covers the 5 minutes before it
    for watts in samples:
        hours[middle.replace(minute=0, second=0, microsecond=0)] += watts * (SAMPLE_INTERVAL / timedelta(hours=1))
        middle += SAMPLE_INTERVAL
    return dict(hours)
