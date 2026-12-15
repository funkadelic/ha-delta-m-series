"""The stored power curve: joining replies into samples and samples into hours."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.delta_m_series.power_curve import decode_curve, hourly_energy
from custom_components.delta_m_series.protocol import ProtocolError


def test_replies_join_into_samples_oldest_first() -> None:
    """The inverter sends at most 63 samples per reply, high byte first."""
    samples = [*range(1000, 1063), 7]
    data = b"".join(watts.to_bytes(2, "big") for watts in samples)
    assert decode_curve([data[:126], data[126:]], 64) == samples


@pytest.mark.parametrize("size", [0, 126, 127, 130])
def test_wrong_sample_count_is_an_error(size: int) -> None:
    """A lost or extra reply would shift every sample to the wrong time."""
    with pytest.raises(ProtocolError, match=f"{size} bytes, expected 128"):
        decode_curve([bytes(size)], 64)


def test_samples_add_up_to_the_hours_they_cover() -> None:
    """Twelve samples make an hour, and the one at 12:00 belongs to the hour before."""
    hours = hourly_energy([1200] * 12 + [600] * 6, datetime(2026, 12, 14, 12, 30, tzinfo=UTC))
    assert hours == {
        datetime(2026, 12, 14, 11, tzinfo=UTC): pytest.approx(1200),
        datetime(2026, 12, 14, 12, tzinfo=UTC): pytest.approx(300),
    }


def test_local_end_across_a_clock_change_gives_every_hour_once() -> None:
    """US clocks went back on 2026-11-01, so 04:00 is five hours after midnight."""
    end = datetime(2026, 11, 1, 4, tzinfo=ZoneInfo("America/Los_Angeles"))
    hours = hourly_energy([120] * 60, end)
    midnight = datetime(2026, 11, 1, 7, tzinfo=UTC)
    assert hours == {midnight + timedelta(hours=n): pytest.approx(120) for n in range(5)}


def test_no_samples_give_no_hours() -> None:
    assert hourly_energy([], datetime(2026, 12, 14, 12, tzinfo=UTC)) == {}
