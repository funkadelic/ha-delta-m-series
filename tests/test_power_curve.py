"""The stored power curve: joining replies into samples and samples into hours."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.delta_m_series.client import DeltaClient
from custom_components.delta_m_series.power_curve import decode_curve, hourly_energy
from custom_components.delta_m_series.protocol import ProtocolError

from .captured import CAPTURED_CURVE_REQUESTS, CURVE_ECHOES, ack_frame
from .conftest import FakeInverter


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


async def test_curve_is_read_with_the_app_frames_in_order(fake_inverter: FakeInverter, link: DeltaClient) -> None:
    """The window must be set before the reads, and four replies carry its 193 samples."""
    samples = list(range(193))
    data = b"".join(watts.to_bytes(2, "big") for watts in samples)
    parts = {f"curve_{n + 1}": ack_frame(f"curve_{n + 1}", data[n * 126 : (n + 1) * 126]) for n in range(4)}
    fake_inverter.replies.update(CURVE_ECHOES | parts)
    await link.async_read([])  # the curve read never connects by itself
    answers = await link.async_read_curve()
    assert [write.hex(" ") for write in fake_inverter.connections[0][1:]] == list(CAPTURED_CURVE_REQUESTS.values())
    assert decode_curve([answers[key] for key in parts], answers["curve_count"]) == samples


@pytest.mark.parametrize("key", list(CURVE_ECHOES))
async def test_a_window_the_inverter_did_not_take_stops_the_read(
    fake_inverter: FakeInverter, link: DeltaClient, key: str
) -> None:
    """Samples from another window would be filed under the wrong hours."""
    fake_inverter.replies.update(CURVE_ECHOES | {key: ack_frame(key, b"\x00\x65")})
    await link.async_read([])  # the curve read never connects by itself
    with pytest.raises(ProtocolError, match=f"{key} answered 00 65"):
        await link.async_read_curve()
    assert fake_inverter.connections[0][-1].hex(" ") == CAPTURED_CURVE_REQUESTS[key]
    assert not fake_inverter.clients[0].is_connected


def test_a_negative_sample_is_no_power() -> None:
    """The live reading says ff ff (-1 W) at dusk; as 65535 W it would spoil the whole curve."""
    assert decode_curve([b"\x7f\xff\xff\xff\x80\x00"], 3) == [0x7FFF, 0, 0]
