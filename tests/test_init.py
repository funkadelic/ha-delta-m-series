"""Setup, polling and teardown of an M4 entry against a fake inverter."""

import logging
from datetime import timedelta
from unittest.mock import patch

import pytest
from bleak_retry_connector import BleakOutOfConnectionSlotsError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from custom_components.delta_m_series.client import BY_KEY
from custom_components.delta_m_series.const import DOMAIN

from .captured import SERIAL, ack_frame
from .conftest import ADDRESS, KEY, MODEL, FakeInverter, poll, setup_entry, state_of

DAY_STATES = [
    ("lifetime_energy", "26299280", "Wh"),
    ("today_energy", "1299", "Wh"),
    ("ac_power", "1003", "W"),
    ("ac_voltage", "244", "V"),
    ("ac_current", "4.4", "A"),
    ("ac_frequency", "60.04", "Hz"),
]


async def test_day_readings_reach_home_assistant(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """The six captured midday readings must show with Energy-dashboard metadata on one held link."""
    entry = await setup_entry(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.unique_id == SERIAL
    for key, value, unit in DAY_STATES:
        state = state_of(hass, key)
        assert (state.state, state.attributes["unit_of_measurement"]) == (value, unit)
    for key in ("lifetime_energy", "today_energy"):
        assert state_of(hass, key).attributes["device_class"] == "energy"
        assert state_of(hass, key).attributes["state_class"] == "total_increasing"
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, SERIAL), entry.entry_id)
    assert device is not None
    assert (device.serial_number, device.model) == (SERIAL, MODEL)
    assert entry.runtime_data.update_interval == timedelta(seconds=30)

    await poll(hass, freezer)
    await poll(hass, freezer)
    assert len(fake_inverter.connections) == 1
    writes = fake_inverter.connections[0]
    assert writes[0] == BY_KEY["serial_number"].request
    assert len(writes) == 1 + 3 * 6
    assert fake_inverter.connect_addresses == [ADDRESS]
    assert fake_inverter.max_attempts == [2]
    assert fake_inverter.retry_addresses == [ADDRESS]


@pytest.mark.parametrize("cause", ["unheard", "no_slot"])
async def test_unreachable_inverter_leaves_setup_retrying(hass: HomeAssistant, fake_inverter: FakeInverter, cause: str) -> None:
    """An inverter HA cannot connect to must retry setup, not load empty sensors or write anything."""
    if cause == "no_slot":
        fake_inverter.connect_error = BleakOutOfConnectionSlotsError("no slot")
    entry = await setup_entry(hass, advert=cause == "no_slot")
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert fake_inverter.connections == []
    assert hass.states.async_entity_ids("sensor") == []


async def test_serial_mismatch_publishes_nothing(
    hass: HomeAssistant, fake_inverter: FakeInverter, caplog: pytest.LogCaptureFixture
) -> None:
    """An address that now belongs to another inverter must not feed this entry's sensors."""
    entry = await setup_entry(hass, unique_id="OAG0000000000")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.LOADED
    for state in hass.states.async_all("sensor"):
        assert state.state == "unavailable"
    assert not fake_inverter.clients[0].is_connected
    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert any("expected serial OAG0000000000" in message for message in errors)


async def test_foreign_serial_is_not_adopted_by_a_key_only_entry(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """An address that resolves to another inverter must not bind this entry to its serial."""
    fake_inverter.replies["serial_number"] = ack_frame("serial_number", b"     OAG0000001111")
    entry = await setup_entry(hass)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert entry.unique_id == KEY
    assert hass.states.async_entity_ids("sensor") == []
    assert not fake_inverter.clients[0].is_connected


async def test_reload_keeps_the_serial_and_reconnects(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """A reload must pin the stored serial, open a fresh link and leave the unique_id alone."""
    entry = await setup_entry(hass)
    with patch.object(hass.config_entries, "async_update_entry") as update:
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
    update.assert_not_called()
    assert (entry.state, entry.unique_id) == (ConfigEntryState.LOADED, SERIAL)
    assert [c.is_connected for c in fake_inverter.clients] == [False, True]
    assert fake_inverter.connections[1][0] == BY_KEY["serial_number"].request


@pytest.mark.parametrize("how", ["unload", "stop"])
async def test_teardown_disconnects_the_inverter(hass: HomeAssistant, fake_inverter: FakeInverter, how: str) -> None:
    """A link left open would hold the inverter's single connection slot."""
    entry = await setup_entry(hass)
    if how == "unload":
        await hass.config_entries.async_unload(entry.entry_id)
    else:
        hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await hass.async_block_till_done()
    assert not fake_inverter.clients[0].is_connected
