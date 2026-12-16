"""The ZigBee sensors: the inverter's link to its gateway."""

from bleak.exc import BleakError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant

from custom_components.delta_m_series.const import EXTRA_RETRY_SECONDS, ZIGBEE_KEYS, ZIGBEE_SECONDS

from .captured import CAPTURED_REQUESTS, ack_frame, nak_frame
from .conftest import FakeInverter, poll, setup_entry, state_of


def shown(hass: HomeAssistant) -> list[str]:
    return [state_of(hass, key).state for key in ZIGBEE_KEYS]


def reads(inverter: FakeInverter) -> int:
    """How many times the ZigBee status was requested, over all connections."""
    return sum(write.hex(" ") == CAPTURED_REQUESTS["zigbee_status"] for writes in inverter.connections for write in writes)


async def test_shows_what_the_app_shows(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    await setup_entry(hass)
    assert shown(hass) == ["connected", "-51", "1234"]
    assert state_of(hass, "zigbee_signal").attributes["unit_of_measurement"] == "dBm"


async def test_unknown_status_shows_its_number(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """Only one status was ever seen, so any other is not called disconnected; it shows within five minutes."""
    await setup_entry(hass)
    await poll(hass, freezer)
    assert reads(fake_inverter) == 1
    fake_inverter.replies["zigbee_status"] = ack_frame("zigbee_status", bytes(4))
    await poll(hass, freezer, seconds=ZIGBEE_SECONDS)
    assert shown(hass) == ["0x00", "-51", "1234"]


async def test_refused_value_is_unavailable(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    fake_inverter.replies["zigbee_signal"] = nak_frame("zigbee_signal")
    await setup_entry(hass)
    assert shown(hass) == ["connected", STATE_UNAVAILABLE, "1234"]


async def test_one_failed_read_keeps_the_values_and_retries_soon(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """A single dropped link must not blank the sensors for an hour."""
    await setup_entry(hass)
    fake_inverter.errors["zigbee_status"] = BleakError("boom")
    await poll(hass, freezer, seconds=ZIGBEE_SECONDS)
    assert shown(hass) == ["connected", "-51", "1234"]
    assert state_of(hass, "ac_power").state == "1003"

    del fake_inverter.errors["zigbee_status"]
    fake_inverter.replies["zigbee_status"] = ack_frame("zigbee_status", bytes(4))
    await poll(hass, freezer, seconds=ZIGBEE_SECONDS)
    assert shown(hass) == ["0x00", "-51", "1234"]


async def test_second_failure_in_a_row_clears_the_values(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    await setup_entry(hass)
    fake_inverter.errors["zigbee_status"] = BleakError("boom")
    await poll(hass, freezer, seconds=ZIGBEE_SECONDS)
    await poll(hass, freezer, seconds=ZIGBEE_SECONDS)
    assert shown(hass) == [STATE_UNAVAILABLE] * 3
    assert state_of(hass, "ac_power").state == "1003"


async def test_repeated_failure_stops_the_quick_retries(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """Each failed read drops the link, so an inverter that never answers is not asked every five minutes."""
    fake_inverter.errors["zigbee_status"] = BleakError("boom")
    await setup_entry(hass)
    await poll(hass, freezer, seconds=ZIGBEE_SECONDS)
    assert reads(fake_inverter) == 2
    await poll(hass, freezer, seconds=ZIGBEE_SECONDS)
    assert reads(fake_inverter) == 2


async def test_values_return_an_hour_after_repeated_failures(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    fake_inverter.errors["zigbee_status"] = BleakError("boom")
    await setup_entry(hass)
    await poll(hass, freezer, seconds=ZIGBEE_SECONDS)
    assert shown(hass) == [STATE_UNAVAILABLE] * 3
    del fake_inverter.errors["zigbee_status"]
    await poll(hass, freezer, seconds=EXTRA_RETRY_SECONDS)
    assert shown(hass) == ["connected", "-51", "1234"]
