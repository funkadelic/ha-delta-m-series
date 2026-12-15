"""Firmware versions on the device page: read once per connection, filled in as the inverter wakes."""

import logging

import pytest
from bleak.exc import BleakError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry

from custom_components.delta_m_series.client import BY_KEY
from custom_components.delta_m_series.const import DOMAIN, FIRMWARE_KEYS
from custom_components.delta_m_series.firmware import firmware_line

from .captured import SERIAL, ack_frame
from .conftest import TITLE, FakeInverter, poll, setup_entry, state_of

FULL = "3.2.3 (power 1.6.3, safety 1.6.1)"
ANSWERS = {"firmware_system": "3.2.3", "firmware_power": "1.6.3", "firmware_safety": "1.6.1"}


def shown(hass: HomeAssistant, entry: MockConfigEntry) -> str | None:
    """The firmware line on the entry's device page."""
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, SERIAL), entry.entry_id)
    assert device is not None
    return device.sw_version


def asked(writes: list[bytes]) -> dict[str, int]:
    """How often each firmware version was requested on one connection."""
    return {key: writes.count(BY_KEY[key].request) for key in FIRMWARE_KEYS}


def messages(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [record.getMessage() for record in caplog.records if record.name.startswith("custom_components")]


async def test_new_entry_shows_all_versions_read_once(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory, caplog: pytest.LogCaptureFixture
) -> None:
    """A new entry shows all three versions at once and asks for each only once on its link."""
    caplog.set_level(logging.DEBUG, logger="custom_components.delta_m_series")
    entry = await setup_entry(hass)
    assert shown(hass, entry) == FULL
    await poll(hass, freezer)
    await poll(hass, freezer)
    assert asked(fake_inverter.connections[0]) == {key: 1 for key in FIRMWARE_KEYS}
    assert f"Firmware of {TITLE}: {ANSWERS}" in messages(caplog)


async def test_new_connection_shows_a_firmware_update(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """A firmware update shows after the next connection, without a reload."""
    entry = await setup_entry(hass)
    fake_inverter.replies["firmware_power"] = ack_frame("firmware_power", bytes((1, 7, 0)))
    fake_inverter.drop()
    await poll(hass, freezer)
    assert shown(hass, entry) == "3.2.3 (power 1.7.0, safety 1.6.1)"
    assert asked(fake_inverter.connections[1]) == {key: 1 for key in FIRMWARE_KEYS}


@pytest.mark.parametrize("error", [BleakError("boom"), TimeoutError("slow")])
async def test_failed_firmware_read_keeps_the_readings(
    hass: HomeAssistant,
    fake_inverter: FakeInverter,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    error: Exception,
) -> None:
    """A version that cannot be read never costs the poll its readings."""
    caplog.set_level(logging.DEBUG, logger="custom_components.delta_m_series")
    fake_inverter.errors["firmware_power"] = error
    entry = await setup_entry(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert state_of(hass, "ac_power").state == "1003"
    assert shown(hass, entry) is None
    assert entry.runtime_data.client.link_down
    assert f"Firmware read from {TITLE} failed: {error}" in messages(caplog)

    del fake_inverter.errors["firmware_power"]
    await poll(hass, freezer)
    assert state_of(hass, "ac_power").state == "1003"
    assert shown(hass, entry) == FULL


def test_line_is_complete_or_the_system_version() -> None:
    assert firmware_line("3.2.3", "1.6.3", "1.6.1") == FULL
    assert firmware_line("3.2.3", None, "1.6.1") == "3.2.3"
    assert firmware_line("3.2.3", "1.6.3", None) == "3.2.3"
    assert firmware_line(None, "1.6.3", "1.6.1") is None
