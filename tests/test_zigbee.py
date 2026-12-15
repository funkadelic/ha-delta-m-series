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


async def test_failed_read_clears_the_state_and_waits_an_hour(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """A failed read drops the link, so it must not repeat every five minutes or cost the poll its readings."""
    await setup_entry(hass)
    fake_inverter.errors["zigbee_status"] = BleakError("boom")
    await poll(hass, freezer, seconds=ZIGBEE_SECONDS)
    assert shown(hass) == [STATE_UNAVAILABLE] * 3
    assert state_of(hass, "ac_power").state == "1003"
    links = len(fake_inverter.connections)

    del fake_inverter.errors["zigbee_status"]
    await poll(hass, freezer)
    await poll(hass, freezer)
    assert len(fake_inverter.connections) == links + 1
    assert shown(hass) == [STATE_UNAVAILABLE] * 3
    await poll(hass, freezer, seconds=EXTRA_RETRY_SECONDS)
    assert shown(hass) == ["connected", "-51", "1234"]
