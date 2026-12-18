"""Relations the measured device constants must keep."""

from bleak_retry_connector import BLEAK_TIMEOUT

from custom_components.delta_m_series.const import (
    ADVERT_GAP_MAX_SECONDS,
    ADVERT_WAIT_SECONDS,
    CLIENT_IDLE_DISCONNECT_SECONDS,
    CONNECT_ATTEMPTS,
    CONNECT_BUDGET_SECONDS,
    CONNECT_TIMEOUT_SECONDS,
    FIRMWARE_READ_ONCE,
    LIFETIME_RATE_MARGIN,
    LIFETIME_SLACK_WH,
    NAK_BACKOFF_COUNT,
    NIGHT_POLL_SECONDS,
    POLL_INTERVAL_SECONDS,
    POLL_KEYS,
    RATED_WATTS,
    READ_BUDGET_SECONDS,
    REQUEST_TIMEOUT_SECONDS,
    RESTART_RISE_HOURS,
    SLOW_POLL_SECONDS,
    UNTESTED_MODELS,
)
from custom_components.delta_m_series.protocol import READS


def test_connect_timeout_meets_ha_floor() -> None:
    """A timeout under 10 s breaks HA's Bluetooth guidance and fails slow proxy connects."""
    assert CONNECT_TIMEOUT_SECONDS >= 10


def test_durations_are_positive_ints() -> None:
    """A float, bool or zero here turns every timer built on it into a silent bug."""
    for value in (
        ADVERT_GAP_MAX_SECONDS,
        ADVERT_WAIT_SECONDS,
        CONNECT_TIMEOUT_SECONDS,
        POLL_INTERVAL_SECONDS,
        REQUEST_TIMEOUT_SECONDS,
        READ_BUDGET_SECONDS,
        CONNECT_ATTEMPTS,
        CONNECT_BUDGET_SECONDS,
        CLIENT_IDLE_DISCONNECT_SECONDS,
        SLOW_POLL_SECONDS,
        NAK_BACKOFF_COUNT,
        NIGHT_POLL_SECONDS,
    ):
        assert type(value) is int
        assert value > 0


def test_firmware_read_once_is_a_bool() -> None:
    """The firmware-read flag must be a real bool, not a truthy stand-in."""
    assert isinstance(FIRMWARE_READ_ONCE, bool)


def test_held_link_is_released_before_the_inverter_drops_it() -> None:
    """Idle at or below the poll would drop every held link; at or above the inverter limit it would be dropped for us."""
    inverter_idle_drop_seconds = 55  # measured: 55 s idle links survived every test, 60 s dropped every time
    assert POLL_INTERVAL_SECONDS < CLIENT_IDLE_DISCONNECT_SECONDS < inverter_idle_drop_seconds


def test_night_constants_keep_their_relations() -> None:
    """Idle release must fire between slow polls, and one stray NAK must never count as night."""
    assert CLIENT_IDLE_DISCONNECT_SECONDS < SLOW_POLL_SECONDS < NIGHT_POLL_SECONDS
    assert NAK_BACKOFF_COUNT >= 2


def test_connect_budget_covers_every_library_attempt() -> None:
    """A budget under the library's own attempts would cut off the retry it exists for."""
    assert CONNECT_BUDGET_SECONDS > CONNECT_ATTEMPTS * BLEAK_TIMEOUT
    assert BLEAK_TIMEOUT >= CONNECT_TIMEOUT_SECONDS


def test_read_budget_fits_between_one_request_and_the_next_poll() -> None:
    """A budget under one request would fail every slow reply; one past the poll interval would overlap the next poll."""
    assert REQUEST_TIMEOUT_SECONDS < READ_BUDGET_SECONDS < POLL_INTERVAL_SECONDS


def test_poll_keys_are_allowlisted_reads() -> None:
    """A poll key outside READS would fail every poll; the serial read belongs to connect, not the poll."""
    keys = set(POLL_KEYS)
    assert keys <= {read.key for read in READS}
    assert "serial_number" not in keys
    assert "ac_power" in keys


def test_advert_wait_is_longer_than_the_advert_gap_and_shorter_than_a_poll() -> None:
    """A wait under the gap would give up while the inverter is still advertising; past a poll it would overlap the next."""
    assert ADVERT_GAP_MAX_SECONDS < ADVERT_WAIT_SECONDS < POLL_INTERVAL_SECONDS


def test_lifetime_bound_constants() -> None:
    """A model missing from the table would crash setup; a margin at or under 1 would reject real production."""
    assert set(RATED_WATTS) == {"M4-TL-US", "M8-TL-US", *UNTESTED_MODELS}
    assert all(type(watts) is int and watts > 0 for watts in RATED_WATTS.values())
    assert LIFETIME_RATE_MARGIN > 1
    assert type(LIFETIME_SLACK_WH) is int
    assert LIFETIME_SLACK_WH > 0
    assert RESTART_RISE_HOURS == 720
