"""Relations the measured device constants must keep."""

from custom_components.delta_m_series.const import (
    ADVERT_GAP_MAX_SECONDS,
    CONNECT_TIMEOUT_SECONDS,
    FIRMWARE_READ_ONCE,
    IDLE_DISCONNECT_SECONDS,
)


def test_connect_timeout_meets_ha_floor() -> None:
    """A timeout under 10 s breaks HA's Bluetooth guidance and fails slow proxy connects."""
    assert CONNECT_TIMEOUT_SECONDS >= 10


def test_durations_are_positive_ints() -> None:
    """A float, bool or zero here turns every timer built on it into a silent bug."""
    for value in (ADVERT_GAP_MAX_SECONDS, IDLE_DISCONNECT_SECONDS, CONNECT_TIMEOUT_SECONDS):
        assert type(value) is int
        assert value > 0


def test_firmware_read_once_is_a_bool() -> None:
    """A truthy non-bool would make the per-connection firmware read branch ambiguous."""
    assert isinstance(FIRMWARE_READ_ONCE, bool)
