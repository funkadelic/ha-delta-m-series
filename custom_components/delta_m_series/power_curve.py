"""Decode the power curve stored in the inverter: one sample in watts every 5 minutes."""

from collections import defaultdict
from collections.abc import Iterable, Iterator, Sequence
from datetime import UTC, datetime, timedelta
from typing import Final

from .protocol import CURVE_READS, ProtocolError

CURVE_KEYS: Final = tuple(read.key for read in CURVE_READS)
CURVE_PARTS: Final = CURVE_KEYS[3:]  # the first three select the window
SAMPLE_INTERVAL: Final = timedelta(minutes=5)
CURVE_SAMPLES: Final = 193  # what the allowlisted window selects
CURVE_SPAN: Final = SAMPLE_INTERVAL * CURVE_SAMPLES
_HOUR: Final = timedelta(hours=1)


def decode_curve(replies: Iterable[bytes], count: int = CURVE_SAMPLES) -> list[int]:
    """Join the data of consecutive replies into count samples, oldest first."""
    data = b"".join(replies)
    if len(data) != 2 * count:
        raise ProtocolError(f"power curve has {len(data)} bytes, expected {2 * count}")
    samples = (int.from_bytes(data[start : start + 2], "big") for start in range(0, len(data), 2))
    return [0 if watts & 0x8000 else watts for watts in samples]  # signed, like the live AC power reading


def timed(samples: Sequence[int], end: datetime) -> Iterator[tuple[datetime, int]]:
    """Each sample with the start of the 5 minutes it stands for; the last one was taken at end.

    The inverter sends no times, so these can be off by about one sample.
    """
    start = end.astimezone(UTC) - SAMPLE_INTERVAL * len(samples)
    for number, watts in enumerate(samples):
        yield start + SAMPLE_INTERVAL * number, watts


def floor_hour(moment: datetime) -> datetime:
    return moment.astimezone(UTC).replace(minute=0, second=0, microsecond=0)


def hourly_energy(
    samples: Sequence[int], end: datetime, since: datetime | None = None, until: datetime | None = None
) -> dict[datetime, float]:
    """Wh per UTC hour, with the last sample taken at end (time zone aware), counting only since to until."""
    hours: defaultdict[datetime, float] = defaultdict(float)
    for start, watts in timed(samples, end):
        first = max(start, since or start)
        last = min(start + SAMPLE_INTERVAL, until or end)
        if last > first:
            hours[floor_hour(first + (last - first) / 2)] += watts * ((last - first) / _HOUR)
    return dict(hours)
